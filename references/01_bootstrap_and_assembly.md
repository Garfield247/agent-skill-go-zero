# 项目立项工程拓扑、配置基线与 ServiceContext 装配手册

## 1. Monorepo 标准拓扑与单向依赖禁环图

```text
project-root/
├── go.mod / Makefile / template/api/handler.tpl
├── cmd/{gen,apipost}/              # 原生 Go 研发工具 (DAO 生成器、文档同步器)
├── scripts/                        # 构建/打包/gen_model.sh (受 Makefile 与 AGENTS.md 纳管)
├── app/{service}/                  # 微服务目录 (kebab-case，如 api-server, im-server)
│   ├── {service_snake}.go          # 服务入口 (snake_case，如 api_server.go)
│   ├── {service_snake}.api         # 主入口契约 (如 api_server.api)
│   ├── etc/{service_snake}.yaml    # 默认配置 (如 api_server.yaml；多环境可拆 -dev/-prod.yaml)
│   ├── desc/**/*.api               # 模块化契约
│   └── internal/{config,handler,logic,middleware,svc,types}/
└── pkg/
    ├── enums/                      # 最底层领域枚举 (零业务依赖)
    ├── schema/                     # 跨服务/Hash/WS/MQ 载荷 (仅依 enums + stdlib + util)
    ├── errorx/ & xhttp/ & ctxdata/ # 统一错误码、信封脱敏、多源上下文萃取
    ├── util/redisx/                # Key 命名空间与强类型 HashStore
    ├── dao/ & query/               # 唯一 DB 持久化边界 (GORM Gen)
    └── client/inner/               # 内部 HTTP SDK 连接池门面
```
- **依赖方向红线**：`app/*/logic -> pkg/{dao,util/redisx,client,errorx,ctxdata} -> pkg/schema -> pkg/enums`；**严禁 `pkg/*` 反向 import `app/*`**，严禁同级业务相互循环依赖。

---

## 2. `etc/{service_snake}.yaml` 配置基线与 `conf.UseEnv()` 注入

1. **开启环境变量展开**：`main.go` 必须使用 `conf.MustLoad(*configFile, &c, conf.UseEnv())`，将数据库密码、Redis 密码与 JWT Secret 统一用 `${APP_DB_DSN}` 等占位符注入，**严禁将测试/线上真实凭据写进 YAML 提交 Git**；
2. **关键超时与本地调试开关**：
```yaml
Name: api-server
Host: 0.0.0.0
Port: 8888
Timeout: 10000 # go-zero 默认仅 3000ms，B 端列表/聚合导出接口立项建议调整至 10000ms+
DevServer:
  Enabled: true
  Host: 127.0.0.1 # 仅绑定本地/内网，暴露 6470 /debug/pprof 与 /healthz，禁露公网
  Port: 6470
Log:
  Mode: file
  Level: info     # 本地 dev 改 console + debug，并将 Stat: false 关闭每分钟统计刷屏
  Stat: true
DB:
  DSN: ${APP_DB_DSN}
```

---

## 3. `ServiceContext` 初始化与资源优雅释放

```go
type ServiceContext struct {
	Config    config.Config
	SQLDB     *sql.DB
	DAO       *dao.DAO
	RDB       *redis.Client
	HashStore *redisx.HashStore
	InnerCli  *inner.Client
}

func NewServiceContext(c config.Config) *ServiceContext {
	gdb := mustOpenGORM(c.DB.DSN) // 内部配置 SetMaxOpenConns / SetMaxIdleConns / SetConnMaxLifetime(time.Hour)
	sqlDB, err := gdb.DB()
	if err != nil { logx.Must(err) } // 启动期底座缺失必须 fail-fast 退出
	rdb := mustOpenRedis(c.Redis)
	redisx.SetGlobalPrefix(c.Redis.KeyPrefix)
	return &ServiceContext{
		Config: c, SQLDB: sqlDB, DAO: dao.New(gdb),
		RDB: rdb, HashStore: redisx.NewHashStore(rdb), InnerCli: inner.NewClient(c.Inner),
	}
}

// Close 在 main.go 的 defer 或 ShutdownListener 末尾按序释放连接池（先停流量与 Worker，再关 DB/Redis）
func (s *ServiceContext) Close() {
	if s.RDB != nil { _ = s.RDB.Close() }
	if s.SQLDB != nil { _ = s.SQLDB.Close() }
}
```

---

## 4. 网关中间件串联骨架（RequestID -> 鉴权 -> Context -> 审计）

1. **挂载顺序**：`RequestIDMiddleware`（优先读 `X-Request-Id`，缺失则生成 ULID 注入 `ctx` 与响应头）➔ `AuthMiddleware`（校验 JWT/Token 失败直接调 `xhttp.Result(..., errorx.CodeErrUnauthorized, ...)` 拦截；成功则将 `user_id`/`tenant_id` 以私有 `ctxKey` 写入 `ctx`）➔ `AuditMiddleware`（初始化错误收集槽供 `xhttp.Fail` 前置写审计原因）。
2. **注册方式**：全局公共中间件在 `main.go` 经 `server.Use(...)` 注册，路由鉴权中间件在 `.api` `@server(middleware: AuthMiddleware)` 声明并由 `ServiceContext` 挂载字段。
