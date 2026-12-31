---
name: go-zero-development
description: >-
  Go 与 go-zero 微服务开发规范。当项目含 go-zero 依赖或任务涉及 *.api/*.proto 契约、Makefile 生成、Handler/Logic/SvcCtx/DAO 开发时自动激活。
---

# Go 语言与 go-zero 微服务开发规范 (Go-Zero Development Skill)

本技能定义基于 **go-zero** 框架立项、开发、重构或审查微服务时的核心架构红线、契约生成门禁与渐进式手册索引。

---

## 1. 核心铁律与绝对红线 (Core Redlines)

1. 🚨 **四层单向依赖、协议解耦与唯一持久化边界**：
   - 严守 `Handler -> Logic -> ServiceContext -> DAO/Model` 单向依赖：Handler 仅做参数解析与 `xhttp.Ok/Fail` 响应；Logic 纯业务编排（**严禁注入 `*http.Request`、严禁跨 Logic 互调、严禁直持 `*gorm.DB` 或 `GenQuery`**，统一经 `svcCtx.DAO` 访问存储、经 `pkg/ctxdata` 多源萃取身份）。
2. 🚨 **立项 `./template` 自主托管、Makefile 门禁与生成代码只读**：
   - 立项必建 `./template/api/handler.tpl` 入库并在 `Makefile` 绑定 `-home ./template --style go_zero`；**严禁终端裸跑 `goctl`**（受 `check_go_zero_command.py` 刚性拦截），统一走 `make <target>`；自动生成的 Handler / Types / Routes / `*_gen.go` / `*.pb.go` **一律只读**。
3. 🚨 **双轨命名与防上帝文件三级梯度 (Naming & Anti-God-Files)**：
   - 服务与构建目录用 `kebab-case`（如 `api-server`），**Go 包名与 `.api` `@server(group)` 强制用 `snake_case`（严禁含 `-`）**；
   - 单 API 1:1 对应独立 `*_logic.go`；手写源码遵循：**≤ 500 行健康区** ➔ **> 1000 行按职责拆分** ➔ **> 1500 行强制熔断拆分**（生成代码与 `*_test.go` 豁免）。
4. 🚨 **包名防遮蔽与通信载荷领域聚合 (`pkg/schema`)**：
   - `goctl` 生成 DTO 位于 `internal/types`；跨服务/WS/MQ/Redis Hash 实体**严禁命名为 `pkg/types`**，统一归拢 **`pkg/schema/`**（仅依赖 `pkg/enums` 与标准库，同生命周期事件合并结构体 + `omitempty` 防碎片化）。
5. 🚨 **契约强类型、禁 Resp 套娃与全字段行尾注释铁律**：
   - `.api` **每一个具名字段行尾必须带 `// 中文含义` 注释**（枚举列全映射，时间/金额注格式量纲，受 `check_go_zero_api_comments.py` 拦截）；**严禁在 `*Resp` 手写 `Code/Msg/Data` 外层信封套娃**；严禁 `map[string]any` 或假 String JSON；64 位雪花 ID 出参标 `json:",string"`（混合输入用 `schema.FlexUint64`）。

---

## 2. 标准开发工作流 (Standard Workflow)

1. **定契约**：在 `desc/**/*.api` 定义路由 `@doc` 与纯净强类型结构体（逐字段配行尾注释，雪花 ID 加 `json:",string"`）；
2. **生代码**：运行 `make gen-api` / `make gen-dao`（或 `make gen-model`），执行 `git diff` 核对生成产物；
3. **写业务**：在 `pkg/dao` 封装数据读写（防 GORM `default:1` 零值篡改），在 `internal/logic/` 编排业务并通过 `errorx` 抛显式业务码；
4. **跑铁证**：运行 `go test -race -v ./...`（含 `sqlmock` / `miniredis` 证伪断言）获取 Exit Code = 0 铁证。

---

## 3. 渐进式专业参考手册 (Progressive Disclosure References)

根据当前子任务触及的模块，**按需查阅 `references/` 下对应的专项规约**，禁止一次性全量加载：

| 领域模块 | 参考子文档 | 核心涵盖规范 |
| :--- | :--- | :--- |
| **立项拓扑与底座装配** | [01_bootstrap_and_assembly.md](references/01_bootstrap_and_assembly.md) | • Monorepo 分包防环拓扑、`etc/{service_snake}.yaml` + `conf.UseEnv()`<br>• `ServiceContext` 初始化/优雅释放与网关中间件标准串联链 |
| **Makefile 编排与工具链** | [02_makefile_and_toolchain.md](references/02_makefile_and_toolchain.md) | • 契约生成、Swagger 导出与编译测试核心 Target 及多服务骨架<br>• `.PHONY` 声明、真 Tab、`$$` 转义与 `DB_DSN` 环境变量防泄密 |
| **错误信封与立项模板** | [03_errorx_xhttp_and_templates.md](references/03_errorx_xhttp_and_templates.md) | • `pkg/errorx` 自适应状态码 (`200`/`0`) 与 `xhttp.Fail` 白名单脱敏<br>• 审计前置留痕、`rest.Server` 800/401 回调与立项 `handler.tpl` |
| **领域枚举七件套体系** | [04_domain_enums_system.md](references/04_domain_enums_system.md) | • `tinyint unsigned` 零值安全法则（二元 `0/1`，多元 `1` 起 `0` 留空）<br>• JSON / MySQL / Redis Hash 三栖序列化与业务谓词封装 |
| **API 契约、Swagger 与 zrpc** | [05_api_and_routing.md](references/05_api_and_routing.md) | • 双轨命名、模块化 `.api`、禁套娃与 Swagger 直导规范 (`swtags`/Tag/注释)<br>• 禁裸 Map/多维切片、雪花 `json:",string"`、`httpx` 校验与 `zrpc` 透传 |
| **数据库与统一 DAO** | [06_database_and_gorm.md](references/06_database_and_gorm.md) | • `pkg/dao -> pkg/query` 唯一边界与 GORM `default:1` 零值保护<br>• 软删 `1062` 原子复活、按月分表 `1146` 自愈与强类型 JSON 列 |
| **Redis 与强类型 Hash** | [07_redis_and_locking.md](references/07_redis_and_locking.md) | • `redisx` 多环境/多租户具名 Key 构造与强制 TTL<br>• `HashStore` 读写三模态（防零值覆写/空键自愈）与 Lua 原子锁 |
| **异步 Worker 与网关** | [08_workers_and_gateway.md](references/08_workers_and_gateway.md) | • 双触发批量削峰刷盘、优雅排空与 Redis ZSet 零慢查巡检<br>• 单调递增 `SeqID` 冷启动自愈、3 步 ACK 与 `pkg/schema` 载荷聚合 |
| **Context、错误与并发** | [09_concurrency_and_errors.md](references/09_concurrency_and_errors.md) | • `pkg/ctxdata` 多源萃取、零 `_` 吞错与 `GoSafeCtx` (`WithoutCancel`)<br>• `mr.Finish`、`go test -race` 与 `pkg/client/inner` 连接池 SDK |
| **日志、脚本与优雅停机** | [10_logging_and_devops.md](references/10_logging_and_devops.md) | • 全链路 TraceID、5 大物理日志分流与敏感信息掩码<br>• `scripts/cmd/.scratch` 资产三分法、包级 `AGENTS.md` 与 K8s 退水 |
| **Debug、Fixture 与 DoD** | [11_troubleshooting_and_dod.md](references/11_troubleshooting_and_dod.md) | • `goctl`/3000ms 超时/SSE/`httpx` 高频坑速查与 `pprof` 定位<br>• `sqlmock`+`httptest` 单测 Fixture、防 N+1 与 7 项交付核验清单 |
