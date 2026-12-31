# Makefile 统一编排与常用命令封装参考手册

## 1. AI 调令与同步维护铁律

1. **先读后调，严禁猜名或裸跑 `goctl`**：修改 `.api`/`.proto`/DDL 后先看根目录或子服务 `Makefile`（或 `make help`）确认真实目标，统一通过 `make <target>` 触发。
2. **增改同频**：新增微服务模块、`scripts/*.sh` 或 `cmd/<tool>` 工具时，**必须同步注册进 `Makefile`**，并更新 `.PHONY` 与 `help` 说明。
3. **繁简分流**：单条命令直接内联在 `Makefile`；涉及多步文件重命名（如表前缀剥离）、远程部署或 `GOCACHE` 隔离的复杂脚本收口至 `scripts/` 或原生 Go `cmd/<tool>`，由 `Makefile` 统一转发。

---

## 2. 四组标准 Target 矩阵

| 分组 | 推荐 Target | 核心职责与强制约束 |
| :--- | :--- | :--- |
| **契约与持久化生成** | `gen-api` / `gen-rpc` / `gen-dao` / `gen-model` | `gen-api` 必带 `-home ./template --style go_zero`，多服务先 `[ -f ... ]` 判存在；`gen-dao` 调 `go run ./cmd/gen` |
| **契约格式化与文档** | `api-format` / `api-swagger` / `sync-doc` | `goctl api format` 统一契约风格；`goctl api plugin -p goctl-swagger` 导出后交 `cmd/` 同步工具并自动 `--clean` |
| **依赖、编译与测试** | `tidy` / `build-all` / `build-<svc>` / `test` / `clean` | 编译产物统一输出 `bin/`，默认注入 `-ldflags="-s -w"`；`test` 默认带 `-race` |
| **跨平台打包与容器** | `pack-linux` / `docker-build` / `docker-up` | `pack-linux` 转发 `scripts/pack_linux.sh`（隔离 `GOCACHE`）；`docker-build` 支持 `SERVICE=` 参数与按需 `go mod vendor` |

---

## 3. 立项通用 `Makefile` 参考骨架（多服务通用脱敏版）

```makefile
.PHONY: help tidy gen-api gen-rpc gen-dao gen-model api-format api-swagger build-all test clean pack-linux docker-build

GO        ?= go
GOFLAGS   ?= -trimpath -ldflags="-s -w"
SERVICES  ?= api-server im-server task-worker
SERVICE   ?= api-server
DB_DSN    ?= $(strip $(APP_DB_DSN)) # 严禁将测试/线上真实密码与公网 IP 写死进 Makefile，统一由环境变量注入

help:
	@echo "可用构建目标:"
	@echo "  make tidy           - 整理 Go 模块依赖"
	@echo "  make gen-api        - 基于 ./template 批量生成全部微服务 API 骨架"
	@echo "  make gen-rpc        - 基于 *.proto 生成 gRPC 服务骨架"
	@echo "  make gen-dao        - 生成 GORM Gen 强类型 DAO (需设置 APP_DB_DSN)"
	@echo "  make gen-model      - 生成指定表 Model (make gen-model TABLE=orders)"
	@echo "  make api-format     - 格式化全部 .api 契约文件"
	@echo "  make api-swagger    - 导出各微服务 Swagger JSON"
	@echo "  make build-all      - 编译全部服务至 bin/"
	@echo "  make test           - 运行竞态检测单元测试"
	@echo "  make pack-linux     - 交叉编译并打包 Linux (amd64) 运行包"
	@echo "  make docker-build   - 构建单服务镜像 (make docker-build SERVICE=api-server)"

tidy:
	@$(GO) mod tidy

gen-api:
	@for s in $(SERVICES); do \
		api_file=$$(find app/$$s -maxdepth 1 -name '*.api' | head -n 1); \
		if [ -n "$$api_file" ]; then \
			echo "--> 生成 $$s API ($$api_file)"; \
			goctl api go -api "$$api_file" -dir "app/$$s" -home ./template --style go_zero || exit 1; \
		fi; \
	done

gen-rpc:
	@for s in $(SERVICES); do \
		proto_file=$$(find app/$$s -maxdepth 1 -name '*.proto' | head -n 1); \
		if [ -n "$$proto_file" ]; then \
			echo "--> 生成 $$s RPC ($$proto_file)"; \
			goctl rpc protoc "$$proto_file" --go_out="app/$$s" --go-grpc_out="app/$$s" --zrpc_out="app/$$s" -home ./template --style go_zero || exit 1; \
		fi; \
	done

gen-dao:
	@test -n "$(DB_DSN)" || (echo "错误: 请先注入环境变量 APP_DB_DSN" && exit 1)
	@$(GO) run ./cmd/gen -dsn="$(DB_DSN)"

gen-model:
	@test -n "$(TABLE)" || (echo "用法: make gen-model TABLE=your_table" && exit 1)
	@bash scripts/gen_model.sh "$(TABLE)"

api-format:
	@for s in $(SERVICES); do [ -d "app/$$s" ] && goctl api format --dir "app/$$s"; done

api-swagger:
	@for s in $(SERVICES); do \
		api_file=$$(find app/$$s -maxdepth 1 -name '*.api' | head -n 1); \
		[ -n "$$api_file" ] && goctl api plugin -p goctl-swagger="swagger -filename $$s.swagger.json" -api "$$api_file" -dir "app/$$s"; \
	done

build-all: tidy
	@mkdir -p bin
	@for s in $(SERVICES); do \
		entry=$$(find app/$$s -maxdepth 1 -name '*.go' | head -n 1); \
		if [ -n "$$entry" ]; then echo "--> 编译 $$s"; $(GO) build $(GOFLAGS) -o "bin/$$s" "$$entry" || exit 1; fi; \
	done

test:
	@$(GO) test -race -v ./...

clean:
	@rm -rf bin/

pack-linux:
	@bash scripts/pack_linux.sh

docker-build:
	@$(GO) mod vendor
	@docker build -f deploy/docker/Dockerfile --build-arg SERVICE=$(SERVICE) -t myproject/$(SERVICE):latest .
```

---

## 4. 编写与维护防坑红线

1. **`.PHONY` 必写防目录冲突**：`test`、`build`、`clean` 若与仓库目录同名且未声明 `.PHONY`，`make test` 会直接跳过并提示 `is up to date`。
2. **凭据零硬编码**：`DB_DSN`、远程发布 Host/SSH Key 严禁明文写入 `Makefile`；统一读环境变量或被 `.gitignore` 排除的 `.env`（缺省即快速失败提示）。
3. **Recipe 语法与循环失败即停**：命令行必须用真实 `Tab`（禁空格）；`for` 循环内的 Shell 变量用 `$$var` 转义并配 `|| exit 1`，避免单个子服务生成或编译失败却继续往下跑。
