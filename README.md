# agent-skill-go-zero

> ⚡ Go 语言与 go-zero 高性能微服务架构工程规范与 Agent Skill。涵盖 Handler/Logic/Model 四层分层职责、统一标准响应与错误码体系、并发安全与 Panic 拦截、Redis 缓存与分环境命名空间等全套生产级最佳实践。

## 🌟 仓库与规范说明 (Repository Description)

本项目是专为 **AI Agent（如 Google Antigravity、Gemini Code Assist、Claude、Cursor）** 以及研发工程师结对打造的高性能微服务开发技能库。通过系统化、结构化的工程规则，规范代码生成边界，防范生产级隐患。

### 核心规范模块
1. **契约驱动、立项 Template 托管与双轨命名**：立项强制内置 `./template/api/handler.tpl` 并在 `Makefile` 绑定 `-home ./template --style go_zero`（严禁裸跑 `goctl` 或手改生成代码）；`.api` 出入参逐字段强制行尾中文/枚举/量纲注释且严禁 `*Resp` 信封套娃；服务目录 `kebab-case` 与 Go 包/`group` `snake_case` 双轨隔离。
2. **严格四层解耦与唯一 `pkg/dao` 持久化边界**：
   - `Handler -> Logic -> ServiceContext -> DAO/Model` 单向依赖；`Logic` 保持协议无关（严禁注入 `*http.Request`、严禁跨 `Logic` 互调、严禁直持 `*gorm.DB`）；
   - `pkg/dao` 统一收敛跨表事务闭包、乐观锁 `ErrStateConflict`、软删除 `1062` 原子复活、按月分表 `1146` 自愈及 **GORM 非零 `default:1` 零值写入反射 Map 防篡改防线**。
3. **统一响应信封与 `errors.As` 白名单脱敏 (`pkg/errorx` + `pkg/xhttp`)**：
   - 标准泛型信封：`BaseResponse[T]`（HTTP 200 + 自适应 `errorx.CodeSuccess` `200`/`0`，自动注入 `request_id`）；
   - 白名单脱敏：脱敏前先留存操作审计真实错误，仅显式 `*errorx.BusinessError` 透出业务文案，底层原生异常统一记堆栈日志并掩码输出；标配 `rest.Server` `800/401` 网关回调。
4. **多源 `ctxdata` 萃取、内部 SDK 连接池与并发安全**：`pkg/ctxdata` 兼容 `json.Number / string / uint64` 多源安全萃取；`pkg/client/inner` 共享调优连接池与强超时透传 `X-Request-Id`；后台协程统一 `threading.GoSafe` / `defer-recover` 保护。
5. **Redis 强类型 `HashStore`、领域枚举七件套与脚本三分法**：`redisx` 具名函数组装多租户/多环境 Key；`HashStore` 读写分离三模态防全量 `HSet` 零值覆写与 `HGetAll` 空键陷阱；`pkg/enums` 七件套打通 JSON/MySQL/Redis Hash 三栖序列化；`scripts/cmd/.scratch` 资产三分流治理。

## 📦 安装与多 Agent 使用指南 (Installation & Multi-Agent Usage)

本项目遵循开放 Agent 规范，支持在 **Gemini / Antigravity**、**Anthropic Claude**、**Cursor / Codex** 等各类主流 Agent 环境中一键安装与激活：

### 1. Google Antigravity / Gemini Code Assist
- **全局安装（推荐）**：
  ```bash
  git clone git@github.com:Garfield247/agent-skill-go-zero.git ~/.gemini/config/skills/go-zero-development
  ```
- **项目工作区局部引入**：
  ```bash
  mkdir -p .agents/skills
  git clone git@github.com:Garfield247/agent-skill-go-zero.git .agents/skills/go-zero-development
  ```

### 2. Anthropic Claude (Claude Code / Claude Projects)
- **Claude Code (CLI 终端智能体)**：
  克隆至 Claude 全局技能库：
  ```bash
  mkdir -p ~/.claude/skills
  git clone git@github.com:Garfield247/agent-skill-go-zero.git ~/.claude/skills/go-zero-development
  ```
  *或者在项目根目录的 `CLAUDE.md` 中追加引入：*
  ```markdown
  See detailed engineering specifications in: ~/.claude/skills/go-zero-development/SKILL.md
  ```
- **Claude Projects (Web / 桌面端)**：
  直接将仓库中的 `SKILL.md` 内容复制并粘贴至 Project 的 **Project Knowledge (项目知识库)** 或 **Custom Instructions (自定义指令)** 中。

### 3. Cursor / GitHub Copilot / OpenAI Codex
- **Cursor (现代 MDC 规则体系)**：
  在项目根目录创建或链接规则：
  ```bash
  mkdir -p .cursor/rules
  # 克隆或软链接为 Cursor 专有规则文件
  git clone git@github.com:Garfield247/agent-skill-go-zero.git .cursor/rules/go-zero-development
  ```
- **GitHub Copilot / Codex**：
  将本技能规范注入 Copilot 指令集：
  ```bash
  mkdir -p .github
  cat << 'EOF' >> .github/copilot-instructions.md
  # 引入本技能核心规则
  EOF
  cat path/to/SKILL.md >> .github/copilot-instructions.md
  ```

## 📄 开源协议 (License)
本项目采用 [MIT License](LICENSE) 授权。

## 🛡️ 配套自动化门禁 Hooks（可选增强，自包含零依赖）

本技能内置 5 个纯 Python 标准库（`>= 3.9`，无需 `pip`/`jq`）门禁脚本于 `scripts/`（及 `skills/go-zero-development/scripts/`），可在 **Google Antigravity** 中提供物理级拦截保护（非 Antigravity 环境可跳过，纯靠 `SKILL.md` 规范约束即可）：

| 脚本文件 | 触发时机 | 拦截保护职责 |
| :--- | :--- | :--- |
| `scripts/remind_go_zero_api.py` | `PreInvocation` | 编辑 `*.api` 后提醒同步执行 `Makefile` 代码生成 |
| `scripts/check_go_zero_command.py` | `PreToolUse` (`run_command`) | 拦截裸跑 `goctl`，自动定位项目 `Makefile` 可用目标 |
| `scripts/check_go_zero_api_comments.py` | `PreToolUse` (文件写入) | 强制 `.api` 出入参具名字段携带行尾中文/枚举/量纲注释 |
| `scripts/check_go_zero_generated.py` | `PreToolUse` (文件写入) | 禁止直接手改 `goctl` 自动生成的 `internal/types/`、`internal/handler/` |
| `scripts/check_go_swallow.py` | `PreToolUse` (文件写入) | 拦截 `.go` 中未显式豁免的空白标识符赋值（`_ :=`） |

将以下片段合并至 `~/.gemini/config/hooks.json` 即可启用（假设本仓克隆于 `~/.gemini/config/skills/go-zero-development`）：

```json
{
  "go-zero-workflow-guard": {
    "PreInvocation": [
      { "type": "command", "command": "./skills/go-zero-development/scripts/remind_go_zero_api.py", "timeout": 10 }
    ],
    "PreToolUse": [
      {
        "matcher": "write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content",
        "hooks": [
          { "type": "command", "command": "./skills/go-zero-development/scripts/check_go_zero_generated.py", "timeout": 10 },
          { "type": "command", "command": "./skills/go-zero-development/scripts/check_go_zero_api_comments.py", "timeout": 10 },
          { "type": "command", "command": "./skills/go-zero-development/scripts/check_go_swallow.py", "timeout": 10 }
        ]
      },
      {
        "matcher": "run_command",
        "hooks": [
          { "type": "command", "command": "./skills/go-zero-development/scripts/check_go_zero_command.py", "timeout": 10 }
        ]
      }
    ]
  }
}
```

> 若需全套全局规则、自动技能路由（`auto_route_skills.py`）与全量开箱 `hooks.json`，请直接使用 [Garfield247/gemini-config](https://github.com/Garfield247/gemini-config)。
