# 性能调优、高频踩坑速查、单测 Fixture 与交付 DoD

## 1. 并发竞态与慢调用诊断

- **动态竞态与协程转储**：涉及并发协程、共享 Map/Channel 改动必跑 `go test -race -v ./...`；内存或句柄爬升时抓内网 `pprof`：
  ```bash
  curl -s http://127.0.0.1:6470/debug/pprof/goroutine?debug=2 | grep -A 12 "goroutine"
  ```
  重点排查：无缓冲 Channel 无消费方挂死、`resp.Body.Close()` 遗漏、`context.WithTimeout` 漏 `defer cancel()`。
- **慢日志与锁超时**：基于 go-zero 慢阈值（SQL > 100ms `[SLOW-SQL]`、API/RPC > 500ms），按 `request_id` 串联 `slow.log` 与 `info.log` 后用 `EXPLAIN` 核验索引；热点击穿用 `SingleFlight`（或 `collection.NewCache`）；锁内耗时严控在 TTL 内并配看门狗或落库幂等。

---

## 2. `goctl` 与 go-zero 运行时高频踩坑速查

| 现象 / 报错 | 高频根因 | 立即解药 |
| :--- | :--- | :--- |
| 长接口报 `503` / `context deadline exceeded` | `RestConf.Timeout` 默认仅 `3000ms`（`zrpc` 默认 `2000ms`） | YAML 调大 `Timeout`，或单路由加 `rest.WithTimeout(...)` |
| SSE / 流式导出中途被掐断 | 被框架默认 HTTP 超时或 gzip 中间件拦截 | 路由注册选项显式传 `rest.WithTimeout(0)` 解除超时 |
| `httpx.Parse` 成功但字段为零值 | `json`/`form`/`path` tag 混用、字段小写未导出或缺 `optional` | GET 标 `form:"..."`，POST 标 `json:"..."`，路由参数标 `path:"..."` |
| `ctxdata.GetUserID` 静默返回空/`0` | 中间件挂载在 JWT 之前、裸 `string` key 冲突或新协程未传衍生 `ctx` | 统一封装私有 `ctxKey` + 多源 `switch` 断言；协程外提数据或用衍生 `ctx` |
| `goctl` 渲染报错 `can't evaluate field` | 本机升级 `goctl` 后 `./template` 模板变量签名变化 | 重新导出官方模板比对更新 `handler.tpl`，全团队锁定 `goctl` 小版本 |
| 局部调试日志被 `stat.log` 刷屏 | 默认每分钟输出 CPU/Mem/QPS 统计日志 | 本地 `etc/{service_snake}.yaml`（或 `-dev.yaml`）设 `Log.Stat: false`、`Log.Level: debug` |

---

## 3. Logic 与 Handler 单元测试最小 Fixture 骨架

```go
// 1. Logic 单测（配合 sqlmock / miniredis + go test -race）
func TestCreateOrderLogic(t *testing.T) {
	mr := miniredis.RunT(t)
	rdb := redis.NewClient(&redis.Options{Addr: mr.Addr()})
	db, mock, err := sqlmock.New(); require.NoError(t, err); defer db.Close()
	// 构造含 mock DAO 与 rdb 的 svcCtx，调用 logic.CreateOrder(&types.CreateOrderReq{...})
	// 关键路径必须含“改错实现必挂”的 SQL 绑定参数/状态机证伪断言
	_ = mock; _ = rdb
}

// 2. Handler + handler.tpl 信封与脱敏闭环测试
func TestCreateOrderHandler_MaskInternalErr(t *testing.T) {
	req := httptest.NewRequest(http.MethodPost, "/web-api/v1/order/create", strings.NewReader(`{}`))
	rec := httptest.NewRecorder()
	handler := CreateOrderHandler(newMockSvcCtxWithInternalDBErr())
	handler.ServeHTTP(rec, req)
	require.Equal(t, http.StatusOK, rec.Code) // 校验 200 外层信封 + "服务内部错误" 脱敏
}
```

---

## 4. 高并发查询与多租户安全红线

1. **大表禁深分页**：严禁大 `OFFSET`，强制主键/时间游标 `WHERE id < ? ORDER BY id DESC LIMIT ?`；
2. **禁热路径 `SELECT *` 与循环 N+1**：指定投影列，批量 ID 先 `slicex.Unique` 再 `mapx.KeyBy` 内存组装；
3. **多租户防越权**：`tenant_id` 强制源自鉴权后 `pkg/ctxdata`（严禁信前端传参），DAO 与 Redis Key 全带租户前缀。

---

## 5. 交付完成定义 (Definition of Done - 7 项核心核验清单)

- [ ] **契约与模板**：路由配 `@doc`、`.api` 出入参逐字段行尾注释、无 `*Resp` 套娃；经 `Makefile`（`-home ./template --style go_zero`）生成，未手改只读文件；
- [ ] **命名与分层**：服务目录 `kebab-case`，Go 包与 `group` 用 `snake_case`；`Logic` 不碰 `*http.Request`、不互调、单文件严控 `<= 1500` 行；
- [ ] **持久层边界**：`Logic` 仅调 `pkg/dao`（或 `Model`），非零 `default:` 写零值配显式 Map 与 `sqlmock` 参数 `0` 断言；
- [ ] **Redis 治理**：Key 全走 `pkg/util/redisx`（带租户+TTL），Hash 经 `HashStore` 三模态写入并具 `EnsureDefaults/IsValid`；
- [ ] **枚举与雪花**：`tinyint unsigned` + `pkg/enums` 七件套；64 位 ID 标 `json:",string"` 或 `schema.FlexUint64`；
- [ ] **脱敏与防吞**：`xhttp.Fail` 保持 `errors.As` 白名单；无 `_` 静默吞错（过 `check_go_swallow.py`），`ctxdata` 多源萃取；
- [ ] **并发与测试**：异步协程用 `threading.GoSafe` 或首行 `recover`，临时探针进 `.scratch/`，`go test -race ./...` 实跑 Exit Code = 0。
