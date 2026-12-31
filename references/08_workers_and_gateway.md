# 异步 Worker、长连接网关与推送载荷手册

## 1. 异步 Worker 控制面、削峰批处理与 ZSet 调度

> 🚨 **进程基线**：后台消费与巡检 Worker 严禁写成无探针的黑盒裸脚本，必须挂内网 HTTP 控制面与停机排空逻辑。

1. **K8s 探针与应急控制端点**：标配 `/worker/health`、`/worker/ping`；受内网保护提供 `/worker/admin/trigger/flush`（停机前手动强刷缓冲）与 `/worker/admin/trigger/table-provision`（手动预建分表）。
2. **双触发批量削峰刷盘 (`Double-Trigger Flusher`)**：高频写入（消息/审计/埋点）禁逐条同步打库，统一经 `chan Item` 缓冲触发批量 `INSERT`：
   - **容量阈值**（满 `batch_size` 如 200 条立即写）或 **时间阈值**（`time.Ticker` 如 200ms 强制写）；
   - **停机零丢数排空**：捕获 `SIGTERM` 后先停上游投递并关闭 Channel，将缓冲残余批次全部刷盘再退出（退水全序见 `10_logging_and_devops.md`）。
3. **Redis ZSet 零慢查时间轴调度**：禁大表周期轮询 `SELECT ... WHERE status = 1 AND updated_at < ?`；以业务 ID 为 Member、到期时间戳为 Score 写入 ZSet，定时 `ZRangeByScoreWithScores` 每次拉取 100 条处理后原子 `ZRem`。

---

## 2. 长连接网关与可靠投递状态机

1. **连接生命周期（互斥踢线与僵尸回收）**：新设备上线先向旧连接下发 `kick_out` 通知帧，再关闭旧 Socket 并刷新 Redis 路由；双向 Ping-Pong 探活，连续 2~3 个周期无响应判定僵尸连接并清理本地连接池与在线路由。
2. **单调递增 `SeqID` 与冷启动自愈**：正常态走 Redis `INCR`；Key 因淘汰/过期缺失时**严禁直接从 `1` 重发导致序号倒挂**，必须回源 DB 查询 `SELECT COALESCE(MAX(seq_id), 0)`，通过 Lua 原子初始化水位后再 `INCR`：
   ```lua
   if redis.call("exists", KEYS[1]) == 0 then redis.call("set", KEYS[1], ARGV[1], "EX", ARGV[2]) end
   ```
3. **上行幂等与 3 步 ACK 闭环**：客户端携带唯一 `client_msg_id` 依托数据库唯一索引防重传；下行推进三步回执：`Step 1 Server ACK`（落盘分配 ID 与 SeqID）➔ `Step 2 Delivered ACK`（对端 Socket 推送成功）➔ `Step 3 Read ACK`（对端上报已读游标更新未读 ZSet）。

---

## 3. 跨服务与长连接异步载荷规范 (`pkg/schema/`)

针对 WebSocket 下行帧、MQ 消息与 Pub/Sub 广播（保持 `pkg/schema` 底层纯净，严禁反向依赖业务与网关实现）：
- **禁裸 Map / `fmt.Sprintf` 拼接，拒微 Struct 碎片化**：同生命周期相近事件（分配/转接/关闭）合并为单一领域结构，按子态用 `omitempty` 消除冗余 `null`，并逐字段附中文业务与枚举注释：
```go
package schema

type WSSessionLifecycleData struct {
	SessionID   string              `json:"session_id"`             // 会话全局唯一ID(字符串防前端截断)
	Status      enums.SessionStatus `json:"status"`                 // 最新状态: 1排队 2接待中 3已关闭
	OperatorID  string              `json:"operator_id,omitempty"`  // 操作人ID(仅分配/转接/结单输出)
	CloseReason string              `json:"close_reason,omitempty"` // 结单原因(仅status=3输出)
	UpdatedAt   int64               `json:"updated_at"`             // 状态跃迁毫秒时间戳
}
```
