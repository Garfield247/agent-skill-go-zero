---
name: go-zero-development
description: >-
  Go 与 go-zero 高性能微服务开发规范技能。当项目含 go-zero 依赖或任务涉及 *.api/*.proto 契约、goctl/Makefile 生成、Handler/Logic/SvcCtx/Model 开发时自动激活。
  涵盖 goctl 契约生成边界与 Makefile 强制门禁、API 强类型与全字段行内注释、
  Handler / Logic / ServiceContext / Model 四层分层职责、
  GORM / MySQL 数据库与按月分表自愈、Redis 缓存与 Lua 分布式锁、
  Goroutine Panic 拦截并发安全、异步批处理 Worker 与长连接网关、
  全链路日志追踪、K8s 优雅停机及上帝文件拆分红线。
---

# Go 语言与 go-zero 微服务开发规范 (Go-Zero Development Skill)

本技能定义基于 **go-zero** 框架开发、重构或审查微服务时的核心架构准则、契约生成门禁与渐进式手册索引。

---

## 1. 核心铁律与绝对红线 (Core Redlines)

1. 🚨 **四层单向依赖与既有代码优先**：
   - 严格遵循 `Handler -> Logic -> ServiceContext -> Model` 单向依赖：Handler 只做反序列化与统一响应（禁含业务逻辑/直连 DB）；Logic 编排核心业务（禁定义包级全局可变状态，统一经 `l.svcCtx` 获取单例依赖）；ServiceContext 仅在启动期初始化一次连接池；Model 负责持久化与防注入。
2. 🚨 **Makefile 契约生成强制门禁与生成代码只读 (Makefile Gate)**：
   - **严禁在终端直接执行裸 `goctl` 命令**（防手敲参数不一致产生破坏性覆盖）；
   - 先探测仓库根目录 `Makefile`（立项强制内置 `./template/api/handler.tpl` 并在 `Makefile` 绑定 `-home ./template --style go_zero`），强制通过 `make <target>`（如 `make gen-api`）生成；仅当无 Makefile 时才允许汇报完整参数后降级调用 `goctl`；
   - 自动生成的 Handler / Types / Routes / `*_gen.go` / `*.pb.go` **一律视为只读（Read-Only）**，严禁手动篡改。
3. 🚨 **防上帝文件三级规模梯度 (Anti-God-Files)**：
   - 手写 `logic.go` / `model.go` 遵循：**尽量 500 行内**（健康区） ➔ **超 1000 行酌情拆分**（剥离子流程/状态机至 Helper 或子服务） ➔ **超 1500 行强制拆分**（绝对熔断红线）；自动生成文件与 `*_test.go` 豁免；单 API 接口 1:1 对应独立 Logic 文件。
4. 🚨 **包名遮蔽防范与公共契约归拢 (`pkg/schema`)**：
   - `goctl` 生成的 DTO 专属收敛于 `internal/types`；跨模块通用契约（分页 `PageReq`/`PageResult[T]`、通用值对象）**严禁命名为 `pkg/types`**（防别名遮蔽），统一收敛至 **`pkg/schema/`**（协议流收敛至 `pkg/protocol/`）。
5. 🚨 **契约强类型与全字段行内注释铁律 (Strong-Typed & Full-Inline-Comment)**：
   - `.api` 出入参结构体**每一个具名字段行尾必须携带 `// 中文含义` 行内注释**（状态/枚举必列全取值映射，时间/金额注明格式或量纲），所有路由必配 `@doc`；
   - **严禁使用 `map[string]any` 或用 `string` 伪装 JSON**；多态子字段采用可选嵌套结构体或 `json.RawMessage` 二次强类型反序列化；MySQL JSON 列强制通过具名结构体 `Scanner/Valuer` 或 `datatypes.JSONType[T]` 映射（禁 `fmt.Sprintf` 拼 JSON）。

---

## 2. 标准开发工作流 (Standard Workflow)

1. **改契约**：在 `.api` 或 `.proto` 定义强类型路由与出入参（64 位雪花 ID 加 `json:",string"`，`.api` 逐字段强制行尾 `// 中文与枚举注释`）；
2. **生代码**：运行 `make <target>` 更新 Handler、Types 与路由绑定，执行 `git diff` 确认生成无误；
3. **写业务**：在 `internal/logic/` 填充业务逻辑，落实错误 `%w` 包装、零吞异常与并发 `threading.GoSafe` 保护；
4. **跑检验**：执行 `go test -v ./internal/logic/...` 获取 Exit Code = 0 铁证。

---

## 3. 渐进式专业参考手册 (Progressive Disclosure References)

根据具体涉及的业务场景，**按需查阅 `references/` 目录下的专门规约**，禁止一次性全量加载：

| 领域模块 | 参考子文档 | 核心涵盖规范 |
| :--- | :--- | :--- |
| **API 与契约设计** | [01_api_and_routing.md](references/01_api_and_routing.md) | • 路由版本、自适应响应信封与禁 `.api` Resp 套娃红线<br>• 禁裸 Map 与假 String JSON、全字段强制行尾注释与 `json:",string"` |
| **数据库与持久化** | [02_database_and_gorm.md](references/02_database_and_gorm.md) | • GORM 零值陷阱、事务闭包与 JSON 列 Scanner/Valuer 强类型<br>• 按月分表冷启动自愈、软删除唯一键冲突原子复活 |
| **高并发缓存与分布式锁** | [03_redis_and_locking.md](references/03_redis_and_locking.md) | • 环境感知 Key 命名空间 (`redisx`)、多租户隔离与强 TTL<br>• Hash 强类型结构体门面 (`HashStore`/防零值覆写) 与 Lua 锁 |
| **异步 Worker 与长连接网关** | [04_workers_and_gateway.md](references/04_workers_and_gateway.md) | • 批量异步削峰双触发刷盘与 Redis ZSet 定时巡检<br>• 单调递增 SeqID 发号器与客户端 3 步 ACK 闭环 |
| **并发安全与错误处理** | [05_concurrency_and_errors.md](references/05_concurrency_and_errors.md) | • 防吞异常 5 大场景、`pkg/ctxdata` 强类型萃取<br>• Goroutine Panic 安全拦截与循环变量捕获 |
| **日志排障与 DevOps 交付** | [06_logging_and_devops.md](references/06_logging_and_devops.md) | • 全链路 TraceID 透传与 5 大物理日志分流<br>• 多阶段瘦身 Dockerfile 与 K8s 容器优雅停机 |
| **调优武器库与交付基准** | [07_troubleshooting_and_dod.md](references/07_troubleshooting_and_dod.md) | • Data Race、协程泄漏、慢查与死锁诊断<br>• AI 常见避坑清单与交付完成定义 (DoD) |
| **领域枚举与零值安全** | [08_domain_enums_system.md](references/08_domain_enums_system.md) | • 存储数值/内存强类型/外层语义 string 三层映射<br>• JSON/SQL/Redis Hash 三栖序列化与零值安全七件套 |
| **错误封装与立项模板** | [09_errorx_xhttp_and_templates.md](references/09_errorx_xhttp_and_templates.md) | • `pkg/errorx` + `pkg/xhttp` 白名单脱敏与自适应成功码 (`200`/`0`)<br>• 立项 `./template/api/handler.tpl` 自主托管与协议解耦 |
