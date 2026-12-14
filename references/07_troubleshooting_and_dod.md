# 性能调优、排障武器库与交付完成基准 (DoD) 参考手册

## 1. 生产排障与并发性能诊断武器库

### 1.1 并发竞态与 Goroutine 泄漏定位
- **动态竞态门禁**：凡涉及并发协程、共享 Map/Slice 或通道改动，强制运行 `go test -race -v ./...`；
- **Goroutine 泄漏转储**：内存缓慢爬升或连接句柄不释放时，通过内网 `pprof` 抓取协程阻塞栈：
  ```bash
  curl -s http://127.0.0.1:6060/debug/pprof/goroutine?debug=2 | grep -A 12 "goroutine"
  ```
  重点排查：无缓冲 Channel 缺少消费方永久挂死、`http.Response.Body` 未 `Close`、`context.WithCancel/Timeout` 遗漏 `defer cancel()`。

### 1.2 慢调用、连接池与分布式锁诊断
- **全链路慢日志溯源**：依托 go-zero 内置慢阈值告警（DB > 100ms `[SLOW-SQL]`、API/RPC > 500ms），通过 `request_id` 串联 `slow.log` 与 `info.log`，对慢 SQL 执行 `EXPLAIN` 核验最左前缀与覆盖索引；
- **热点防击穿与锁超时**：高频读热点失效使用 SingleFlight（或 `collection.NewCache`）合并回源；持有分布式锁的临界区耗时必须严控在锁 TTL 以内（长耗时任务配看门狗续期并做落库幂等校验）。

---

## 2. 高并发查询与多租户安全红线

1. **大表禁深分页 (Keyset Pagination)**：百万级表严禁大 `OFFSET`，强制改用主键/时间游标推进：`WHERE id < ? ORDER BY id DESC LIMIT ?`；
2. **禁热路径无脑 `SELECT *` 与循环 N+1**：列表与批处理必须指定投影列；关联信息先用 `slicex.Unique` 去重 ID 批量查回再用 `mapx.KeyBy` 内存组装，严禁在 `for` 循环内逐条查库或调 RPC；
3. **多租户物理防越权**：租户 ID（`company_id` / `tenant_id`）必须从鉴权后的 `pkg/ctxdata` 提取（**严禁信任前端 Body/Query 传入的租户 ID**），所有 DAO 读写条件与 Redis Key 必须显式携带租户隔离维度。

---

## 3. 交付完成定义 (Definition of Done - 10 项必检清单)

每次完成 go-zero 功能开发或重构交付前，逐项核验闭环：

- [ ] **契约与模板门禁**：路由配齐 `@doc`，`.api` 出入参**逐字段带行尾中文/枚举/量纲注释**，未在 `*Resp` 手写 `Code/Msg/Data` 套娃；经 `Makefile`（`-home ./template --style go_zero`）生成，未手改只读生成文件；
- [ ] **命名与分层纯净**：服务目录 `kebab-case`，Go 包与 `@server(group)` 强制 `snake_case`（无 `-`）；`Logic` 未注入 `*http.Request`、未跨 `Logic` 互调，单手写文件受控（严禁超 1500 行熔断线）；
- [ ] **唯一持久化边界**：`Logic` 仅通过 `pkg/dao`（或 `Model`）访问数据库，未向业务层暴露 `*gorm.DB`/`GenQuery`，无 `Updates(map[string]any)`；含非零 `default:` 列写零值已用显式字段 Map 并附 `sqlmock` 参数 `0` 断言；
- [ ] **Redis 强类型治理**：Key 全部经 `pkg/util/redisx` 具名函数生成（带多租户维度与显式 TTL），Hash 存取经 `HashStore` 三模态隔离（无半残结构体全量 `HSet` 零值冲毁风险，空 Hash 具备 `EnsureDefaults/IsValid` 自愈）；
- [ ] **领域枚举与雪花精度**：状态/类型列使用 `tinyint unsigned`（二元 `0/1`，多元从 `1` 起 `0` 为 `Unknown`）并绑定 `pkg/enums` 七件套；64 位雪花 ID 出参标 `json:",string"`（多态混合输入用 `schema.FlexUint64`）；
- [ ] **响应脱敏与错误防吞**：`xhttp.Fail` 保持 `errors.As` 白名单放行（原生错误记日志并掩码）；无 `_` 静默吞错（通过 `check_go_swallow.sh`），`ctxdata` 采用多源安全萃取；
- [ ] **并发与脚本洁净**：后台协程使用 `threading.GoSafe` 或首行 `defer-recover`，临时探针脚本归入 `.scratch/` 未污染 `scripts/`，且 `go test -race ./...` 真实执行通过（Exit Code = 0）。
