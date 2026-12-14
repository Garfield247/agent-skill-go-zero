# 错误防吞、多源 Context 萃取、内部 SDK 与并发安全参考手册

## 1. 错误处理与零空白标识符红线 (Zero Blank Identifier)

> 🚨 **核心红线**：生产代码（受 `check_go_swallow.sh` 钩子刚性拦截）**严禁使用 `_` 静默丢弃 `error` 或具有业务语义的返回值**；业务与 Logic 层**严禁主动调用 `panic()`**。

- **解析与核心写操作 (`json.Unmarshal` / `time.Parse` / DB / Redis)**：失败必须立即阻断并使用 `fmt.Errorf("...: %w", err)` 携带业务上下文向上冒泡（或触发事务回滚），严禁放任零值流入深层逻辑；
- **旁路异步动作（审计落库、非关键广播）**：允许不阻断主链路，但必须显式通过 `logx.WithContext(ctx).Errorf("[Module] action failed: id=%v, err=%v", id, err)` 留痕。

---

## 2. 多源兼容 Context 强类型萃取规范 (`pkg/ctxdata/`)

- **严禁断流与裸类型断言**：链路中严禁用 `context.Background()` 截断上游 `ctx`；**严禁手写 `ctx.Value(key).(int64)` 单一类型裸断言**——因为 go-zero 原生 JWT 中间件默认将 JSON 数字注入为 `json.Number`，网关 Header 注入为 `string`，而单元测试常直接塞入 `uint64` / `int64`，单一断言必引发静默拿 `0` 或 Panic！
- **多源安全双出口萃取标杆**：对 `nil ctx` 安全兜底，同时兼容 `string / json.Number / uint64 / int64`：
```go
package ctxdata

type ctxKey string
const CtxKeyUserID ctxKey = "x_user_id"

func GetUserID(ctx context.Context) string {
	if ctx == nil { return "" }
	switch v := ctx.Value(CtxKeyUserID).(type) {
	case string:      return v
	case json.Number: return v.String()
	case uint64:      return strconv.FormatUint(v, 10)
	case int64:       return strconv.FormatInt(v, 10)
	default:          return ""
	}
}

func GetUserIDUint64(ctx context.Context) uint64 {
	id, err := strconv.ParseUint(GetUserID(ctx), 10, 64)
	if err != nil { return 0 }
	return id
}
```
- **网关头防伪**：公网网关鉴权后注入内部身份头（如 `X-User-Id`、`X-Tenant-Id`）时，必须先剥离客户端伪造的同名请求头并附加内部网关签名，下游 `inner-api` 拦截器强制验签。

---

## 3. 轻量 HTTP `Inner-API` 微服务内部 SDK 门面 (`pkg/client/inner/`)

在采用 HTTP `inner-api` 通信的微服务集群中，**严禁在业务 Logic 内随手实例化 `&http.Client{}` 或 `http.Get` 裸调内部地址**（防无超时雪崩与 `TIME_WAIT` 连接耗尽），统一收敛至 `pkg/client/inner/` 门面：
1. **连接池复用与强超时兜底**：`ServiceContext` 启动期初始化单例 Client，显式配置 `http.Transport{MaxIdleConns: 100, MaxIdleConnsPerHost: 20, IdleConnTimeout: 90 * time.Second}`，且 `Timeout` 默认强制 `<= 5s`；
2. **全链路 `X-Request-Id` 自动透传**：底层执行器使用 `http.NewRequestWithContext(ctx, ...)`，自动调用 `ctxdata.GetRequestID(ctx)` 注入 `X-Request-Id` 请求头，并确保 `defer resp.Body.Close()` 在读取完毕后执行；
3. **统一信封解包**：自动校验 HTTP 200 并反序列化 `BaseResponse[T]`，当上游 `code != errorx.CodeSuccess` 时封装为携带上游错误码的强类型 `InnerAPIError` 返回。

---

## 4. 并发协同与 Goroutine Panic 安全红线

1. **优先复用框架并发原语**：
   - **异步单协程**：优先使用 go-zero 内置 `threading.GoSafe(func() { ... })`（自带 `recover` 堆栈日志）；若需绑定请求链路 `ctx` 日志，统一封装 `GoSafeCtx(ctx, fn)`；
   - **多路并发扇出聚合**：优先使用 go-zero `mr.Finish(fn1, fn2, ...)`（任一分支返回 `error` 自动取消其余分支并安全拦截 Panic）。
2. **自定义后台长驻协程铁律**：首行必须挂载 `defer-recover` 并打印 `debug.Stack()`；循环内起协程消费元素时显式将循环项作为函数参数传入（兼容 Go 1.22 以下闭包变量共享陷阱）。
3. **竞态检测门禁**：凡涉及共享内存、Map、Channel 或原子计数器的改动，必须运行 `go test -race ./...` 通过。
