# Context 链路、错误防吞、并发安全与内部 HTTP SDK 手册

## 1. 上下文不丢链与多源安全萃取 (`pkg/ctxdata/`)

- **禁断链与裸断言**：严禁在主链路写 `context.Background()` 截断 `request_id`/租户上下文；**严禁手写 `ctx.Value(key).(int64)` 单一类型裸断言**（go-zero JWT 注入 `json.Number`，网关 Header 注入 `string`，单测常传 `uint64`/`int64`，裸断言必拿 `0` 或 Panic）。
- **网关防伪**：公网网关鉴权后注入内部身份头（如 `X-User-Id`、`X-Tenant-Id`）前必须剥离客户端伪造的同名头并附加内部签名，下游 `inner-api` 验签。
- **多源双出口萃取标杆**（私有 `ctxKey` + `nil ctx` 兜底）：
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

---

## 2. 错误防吞与旁路异常留痕 (`check_go_swallow.py`)

> 🚨 **核心红线**：生产代码（受 `check_go_swallow.py` 刚性拦截）**严禁使用 `_` 静默丢弃 `error` 或具有业务语义的返回值**；业务与 `Logic` 层**严禁主动调用 `panic()`**。

- **主链路强阻断**：`json.Unmarshal`、`time.Parse`、DB/Redis 读写失败立即阻断，用 `fmt.Errorf("...: %w", err)` 携带上下文冒泡或回滚事务，严禁放任零值流入深层逻辑。
- **旁路异步允许降级但必留痕**：审计写库、非关键通知失败可不阻断主链路，但必须通过 `logx.WithContext(ctx).Errorf("[Module] action failed: id=%v, err=%v", id, err)` 记录关联 `request_id` 的完整日志。

---

## 3. 并发协同、`GoSafeCtx` 防级联取消与 Panic 安全

1. **优先使用框架并发原语**：
   - **单路异步**：优先用 `threading.GoSafe(func() { ... })`（自带 `recover`）；若需保留请求 `request_id`/租户日志又不能随 HTTP 请求结束被取消，必须用 **`context.WithoutCancel(ctx)`** 派生不取消上下文（封装为 `GoSafeCtx(ctx, fn)`），避免后台异步写入偶发 `context canceled`。
   - **多路扇出聚合**：优先用 go-zero `mr.Finish(fn1, fn2, ...)`（任一分支报错自动取消其余分支并拦截 Panic）。
2. **自定义后台长驻协程与竞态门禁**：首行必须挂 `defer-recover` 打印 `debug.Stack()`；循环内启协程消费元素需显式传参防闭包变量共享（兼容 Go 1.22 以下）；涉及共享 Map/Slice/Channel 改动必跑 `go test -race ./...`。

---

## 4. 轻量 HTTP `Inner-API` 内部 SDK 门面 (`pkg/client/inner/`)

服务间走 HTTP `inner-api` 通信时，**严禁在 `Logic` 内裸建 `&http.Client{}` 或调用 `http.Get`**（防无超时雪崩与 `TIME_WAIT` 耗尽），统一收敛至 `pkg/client/inner/` 单例门面：
1. **连接池复用与强超时**：在 `ServiceContext` 初始化单例 Client，显式配置 `http.Transport{MaxIdleConns: 100, MaxIdleConnsPerHost: 20, IdleConnTimeout: 90 * time.Second}`，请求 `Timeout <= 5s`；
2. **链路透传与安全释放**：经 `http.NewRequestWithContext(ctx, ...)` 自动注入 `ctxdata.GetRequestID(ctx)` 到 `X-Request-Id`，读取后执行 `defer resp.Body.Close()`；
3. **统一信封解包**：校验 HTTP 200 并反序列化 `BaseResponse[T]`，上游 `code != errorx.CodeSuccess` 时封装为携带上游错误码的强类型 `InnerAPIError` 返回。
