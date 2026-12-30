# 日志分流、工程脚本三分法、K8s 优雅停机与防上帝文件参考手册

## 1. 全链路 TraceID 与 5 大物理日志文件分流

1. **全链路 `request_id` 透传**：请求进入网关时提取或生成全局唯一 `request_id`（ULID/UUID），经 `ctx`、`X-Request-Id` 与异步消息载荷贯穿 HTTP、RPC、WebSocket 与 Worker，所有 `logx.WithContext(ctx)` 日志自动附带该标识。
2. **5 大物理日志文件分流标准**（严禁全混入单一文件）：

| 日志文件名 | 级别 | 核心覆盖场景 | 排障与监控用途 |
| :--- | :---: | :--- | :--- |
| **`access.log`** | `INFO` | HTTP 请求与响应摘要（URL、Method、耗时、业务 Code、IP） | 网关流量审计与接口时延分布 |
| **`info.log`** | `INFO` | 核心业务状态流转、状态机跃迁、关键外部通知 | 业务主链路回溯定位 |
| **`error.log`** | `ERROR` | 未捕获底层异常（`xhttp.Fail` 掩码前写入）、Panic 堆栈 | 线上实时告警触发与根因排查 |
| **`slow.log`** | `WARN` | 慢调用告警（如 SQL > 200ms、HTTP/RPC > 500ms） | 性能瓶颈定位与索引调优 |
| **`stat.log`** | `INFO` | 周期性系统水位（QPS、长连接在线数、内存与协程水位） | 容量规划与泄漏趋势观测 |

3. **敏感字段动态脱敏红线**：严禁在任何日志中明文打印密码（Password）、Token/JWT、SecretKey、身份证号、银行卡号及未打码手机号（手机号中间 4 位强制掩码）。

---

## 2. 工程脚本三分法（`scripts/` vs `cmd/` vs `.scratch/`）与包级 `AGENTS.md`

为防止 `scripts/` 沦为一次性脏脚本与异构语言依赖垃圾场，严格实行**资产三分流与就近门卫机制**：

| 资产目录 | 准入边界与语言约束 | 强制治理门禁 |
| :--- | :--- | :--- |
| **`scripts/`** | 仅限长期维护的构建、交叉打包、远程部署、Model 逆向（如 `gen_model.sh`）与基准 `sql/` | 必须直接受根目录 `Makefile` 目标纳管；新增/下线脚本必须同频更新 `scripts/AGENTS.md` 白名单（`Sync-On-Add`） |
| **`cmd/<tool>/`** | 复杂研发工程工具（如 `cmd/gen` GORM Gen 生成器、`cmd/apipost` Swagger 契约文档自动同步器） | 统一采用**原生 Go 实现**，保持仓库零 Python/Node 外围运行时污染，由 `Makefile` 统一调度 |
| **`.scratch/`** | 一次性数据订正脚本、临时 `curl`/WS 联调探针、压测流量脚本、排障草稿 | 强制受 `.gitignore` 排除，阅后即焚，**严禁提交进 Git 仓库或混入 `scripts/`** |

- **核心底座包级 `AGENTS.md` 门卫**：除仓库根目录 `AGENTS.md` 外，在易被误改的核心公共底座目录（如 `pkg/util/redisx/`、`pkg/schema/`、`pkg/enums/`、`scripts/`）放置 `≤ 80` 行的局部禁区契约 `AGENTS.md`，利用 Agent 目录层级就近加载机制在动刀前精准阻断违规。

---

## 3. 容器化多阶段构建与 K8s 优雅停机 (Graceful Shutdown)

- **多阶段瘦身与时区基线**（完整容器安全规范联动 `docker-mastery`）：编译阶段启用 `CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w"`；运行镜像采用 `alpine` 或 `distroless` 非 root 用户，显式内置 `tzdata` 锁定 `TZ=Asia/Shanghai` 防容器 UTC 跨日错账。
- **宿主机交叉编译缓存隔离红线**（详规联动 `golang-base` `06_build_and_cross_compile.md`）：`scripts/pack_linux.sh` 等离线交叉编译脚本**严禁直接写入宿主机默认 `GOCACHE`**，必须显式隔离至 `/tmp/go-build-<project>-linux-amd64` 并附带过期清理与容量上限（如 `3 GiB`），且禁止在日常构建注入秒级动态时间戳破坏缓存命中。
- **平滑退水四步顺序**：Pod 滚动发布或缩容收到 `SIGTERM` 时，通过 `proc.AddShutdownListener` 按序收尾，杜绝在途事务腰斩与长连接雪崩：
```go
proc.AddShutdownListener(func() {
	logx.Info("[Shutdown] signal received, draining in-flight tasks...")
	// 1. 停止接收新流量 / 从注册中心或网关摘流
	// 2. 等待在途 HTTP/RPC 请求处理完毕（超时上限 15s）
	// 3. 关闭异步 Worker 输入 Channel 并排空残余批次刷入 DB
	// 4. 安全关闭 MQ 消费者、Redis 客户端与数据库连接池
	logx.Info("[Shutdown] graceful exit completed.")
})
```

---

## 4. 上帝文件三级规模梯度与职责拆分红线 (Anti-God-Files)

- **三级规模梯度**（机器生成的 `types.go` / `*_gen.go` / `*.pb.go` 与单元测试 `*_test.go` 豁免）：
  1. **健康区（尽量 ≤ 500 行）**：单 API 接口 1:1 对应独立 `*_logic.go` 文件，保持高内聚单一职责；
  2. **预警区（> 1000 行酌情拆分）**：审视多职责混杂，将子流程、状态机跃迁或复杂组装剥离至同包私有 Helper 或 `pkg/domain` 子服务；
  3. **熔断区（> 1500 行强制拆分）**：绝对禁止继续往单文件堆砌代码，必须按业务职责拆解（按职责边界拆，严禁仅按行数硬拆无意义透传空壳小函数）。
