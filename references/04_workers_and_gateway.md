# 异步批处理引擎、长连接网关与跨服务强类型载荷参考手册

## 1. 异步 Worker 控制面与高吞吐双触发批处理

> 🚨 **架构红线**：后台巡检与消费 Worker 进程**严禁退化为无探针的黑盒裸脚本**，必须挂载标准 HTTP 控制面与优雅排空机制。

### 1.1 容器探针与运维控制端点
1. **K8s 探针端点**：标配 `/worker/health` 与 `/worker/ping`，支撑存活（Liveness）与就绪（Readiness）探活自愈；
2. **应急运维端点**：提供受内网保护的 `/worker/admin/trigger/flush`（停机前手动强制排空缓冲）与 `/worker/admin/trigger/table-provision`（手动预建分表）。

### 1.2 双触发批量削峰刷盘流水线 (Double-Trigger Batch Flusher)
高频写入（IM 消息、审计流水、埋点）严禁逐条同步打库耗尽 MySQL IOPS，统一采用 `chan Item` 缓冲 + 双阈值触发批量 `INSERT`：
- **容量触发**：批次缓冲达到 `batch_size`（如 200 条）立即批量落库；
- **时间触发**：`time.Ticker` 达到 `flush_interval`（如 200ms）即使未满批也强制刷盘；
- **优雅停机零丢数排空 (Graceful Drain)**：捕获 `SIGTERM` 后先停止上游投递并关闭输入 Channel，将缓冲残余批次全部刷入 DB 后再退出进程。

### 1.3 基于 Redis ZSet 的零慢查定时巡检
- **禁大表轮询**：严禁在百万级业务表上跑周期性 `SELECT ... WHERE status = 1 AND updated_at < ?` 慢查询；
- **ZSet 时间轴驱动**：以业务 ID 为 Member、到期时间戳为 Score 写入 Redis ZSet；定时通过 `ZRangeByScoreWithScores` 每次拉取 100 条到期项，处理完毕后原子 `ZRem` 移除，全程对 MySQL 零扫描压力。

---

## 2. 长连接网关、单调递增发号器与 3 步 ACK 闭环

### 2.1 单调递增 `SeqID` 发号器与 DB 回源冷启动自愈
- 正常态走 Redis `INCR` 高速发号；当 Redis Key 因淘汰或长期静默缺失时，**严禁直接从 `1` 重新发号导致序号倒挂**！
- **原子冷启动恢复**：回源 DB 查询当前会话 `SELECT COALESCE(MAX(seq_id), 0)`，通过 Lua 脚本原子初始化水位（`if redis.call("exists", KEYS[1]) == 0 then redis.call("set", KEYS[1], ARGV[1], "EX", ARGV[2]) end`）后再执行 `INCR`。

### 2.2 客户端幂等与 3 步 ACK 状态机
1. **上行幂等**：客户端生成唯一 `client_msg_id`，服务端依托唯一索引拦截网络超时重传；
2. **三步回执闭环**：`Step 1 Server ACK`（服务端落盘分配 ID 与 SeqID，置“已发送”）➔ `Step 2 Delivered ACK`（对端长连接推流成功，置“已送达”）➔ `Step 3 Read ACK`（对端上报已读游标更新未读 ZSet，置“已读”）。

### 2.3 多端互斥踢线与僵尸连接回收
- 新设备登录建立长连接时，先向旧连接下发 `kick_out` 通知帧说明原因，再主动关闭旧 Socket 并刷新 Redis 路由表；
- 双向 Ping-Pong 探活，连续 2~3 个周期无响应判定为僵尸连接，主动 `Close` 并清理本地连接池与 Redis 在线路由。

---

## 3. 跨服务通信载荷强类型聚合规范 (`pkg/schema/`)

针对 WebSocket 下行帧、MQ 消息体与 Redis Pub/Sub 广播事件：
1. **单向纯净依赖铁律**：`pkg/schema` 属于底层契约层，**仅允许依赖 `pkg/enums`、标准库与 `pkg/util`**，严禁反向依赖 `app/*` 业务层、`pkg/dao` 持久层或 `pkg/wshub` 网关实现层。
2. **禁裸 Map 与防结构体碎片化（同生命周期聚合 + `omitempty`）**：
   - 严禁用 `map[string]any` 或 `fmt.Sprintf` 拼装消息载荷；
   - **拒绝“一个子动作建一个微小 Struct”**：将同一生命周期的相近事件合并为高内聚领域载荷（如会话分配/转接/关闭共用 `WSSessionLifecycleData`），非当前子态所需字段一律标注 `omitempty` 实现零 `null` 冗余输出，且逐字段必须配备中文业务与枚举注释：
```go
package schema

type WSSessionLifecycleData struct {
	SessionID   string              `json:"session_id"`              // 会话全局唯一ID(字符串防前端截断)
	Status      enums.SessionStatus `json:"status"`                  // 最新状态: 1排队 2接待中 3已关闭
	OperatorID  string              `json:"operator_id,omitempty"`   // 操作人ID(仅分配/转接/人工结单时输出)
	CloseReason string              `json:"close_reason,omitempty"`  // 结单原因(仅status=3时输出，其余态零冗余)
	UpdatedAt   int64               `json:"updated_at"`              // 状态跃迁毫秒时间戳
}
```
