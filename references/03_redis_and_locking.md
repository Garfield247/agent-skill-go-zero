# Redis 高并发缓存、强类型 Hash 门面与原子分布式锁参考手册

## 1. 命名空间、多租户与多环境隔离规范 (Key Namespace)

### 1.1 标准分层格式与环境标签
```text
{project}:[{env}:]{module}:{object}:[{tenant_id}:]{identifiers...}
```
- **环境标签 (`env`)**：`local`（本地联调防污染内网共用实例）、`dev`（集成开发）、`test`（QA 流水线）、`stage`/`long`（灰度/长期预发与生产共用实例逻辑隔离）、`prod`（物理独立集群时可省略 `env` 段）。
- **多租户隔离铁律**：凡涉及多租户业务状态（会话、负载、排队、路由），**必须将 `tenant_id` 置于业务标识前位**，严防跨租户串号越权。

### 1.2 🚨 严禁裸拼 Key 与外部直调底层构造器 (`pkg/util/redisx/key.go`)
- **双重禁令**：严禁在 `logic/`、`handler/`、`model/` 中手写 `fmt.Sprintf("app:user:%d", id)` 拼接 Key 或 Pub/Sub 频道；`buildKey` 仅限 `redisx` 包内私有调用，外部业务层必须通过**具名导出函数**获取 Key（保障 LSP 全链路引用可追踪）：
```go
package redisx

var globalPrefix = "myapp:prod" // 启动期由 ServiceContext 从 c.Redis.KeyPrefix 注入

func buildKey(module, object string, ids ...any) string {
	parts := append([]string{globalPrefix, module, object}, toStrSlice(ids)...)
	return strings.Join(parts, ":")
}

func KeyWorkerLoad(tenantID, workerID uint64) string  { return buildKey("worker", "load", tenantID, workerID) }
func KeyConnRoute(role string, tenantID, uid uint64) string { return buildKey("route", role, tenantID, uid) }
func KeyLock(biz string, uniqueID any) string         { return buildKey("lock", biz, uniqueID) }
```

---

## 2. Redis Hash 强类型结构体治理规范 (Typed Hash & HashStore)

严禁在业务 Logic 层散落 `map[string]string` 手动 `strconv.Atoi` 解析或裸传魔法字段名调用 `HSet`，强制实行**“`pkg/schema` 强类型实体 + `pkg/util/redisx` 门面收口”**：

### 2.1 强类型实体建模与枚举二进制契约 (`pkg/schema/`)
- 所有 Redis Hash 实体统一归拢至 `pkg/schema/`，逐字段显式声明 `redis:"snake_case"` 标签（不落 Redis 的主键或内存派生字段省略 `redis` 标签或标 `redis:"-"`）；
- 若结构体字段采用 `pkg/enums/` 强类型枚举，该枚举必须实现 `encoding.BinaryMarshaler` 与 `encoding.BinaryUnmarshaler`（见 `08_domain_enums_system.md`），否则 `go-redis/v9` 执行 `HSet` / `Scan` 运行时必报序列化失败。

### 2.2 🚨 写入三模态隔离铁律（严防全量 `HSet` 零值覆写事故）
`go-redis/v9` 执行 `rdb.HSet(ctx, key, &struct)` 时**不会忽略零值字段**，若业务层构造仅含单个字段的半残结构体全量写入，会将线上并发计数或配置上限静默覆写为 `0`。`HashStore` 必须严格拆分三类写入方法：
1. **全量建档/重置 (`SetXxxFull`)**：仅用于首次初始化或离线重置，传入完整 `*schema.Entity` 并通过 Pipeline 原子绑定 `Expire` TTL；
2. **局部状态演进 (`UpdateXxxStatus` / `TouchXxx`)**：在 `HashStore` 门面内部受控传入字段对 `HSet(ctx, key, "status", status.String(), "updated_at", now)`（若历史重构存在 String 改 Hash 兼容期，仅允许在门面层捕获 `WRONGTYPE` 后清理重建）；
3. **高并发数值增减 (`IncrXxx`)**：实时配额或并发会话数**严禁 `Get -> +1 -> Set`（TOCTOU 竞态必丢数）**，强制封装 `HIncrBy` 原子指令。

### 2.3 🚨 `HGetAll` 空键静默零值陷阱与自愈契约
当 Hash Key 不存在或已过期时，`rdb.HGetAll(ctx, key)` **不会返回 `redis.Nil`，而是返回空 Map `{}`**，`.Scan(&entity)` 亦不报错而保留全零值结构体。实体必须按语义配套防御方法：
- **配置/容量型 Hash** ➔ 实现 `EnsureDefaults()`，在 `Scan` 后立即补齐安全缺省上限与离线态（防除零或容量为 `0` 锁死业务）；
- **路由/会话寻址型 Hash** ➔ 实现 `IsValid() bool`，校验核心寻址要素非空以区分“缓存未命中”与“有效路由”。

#### 生产级标杆骨架（`pkg/schema` + `pkg/util/redisx/hash_store.go`）
```go
// 1. pkg/schema/worker_load.go — 强类型 Hash 实体与零值自愈
type WorkerLoad struct {
	WorkerID  uint64           `json:"worker_id"`                       // 内存回填主键，无 redis tag
	Status    enums.WorkStatus `json:"status" redis:"status"`           // 强类型枚举(已实现 BinaryMarshaler)
	Current   int              `json:"current" redis:"current"`         // 实时并发数(仅允许 HIncrBy 修改)
	Max       int              `json:"max" redis:"max"`                 // 容量上限
	UpdatedAt int64            `json:"updated_at" redis:"updated_at"`   // 状态更新秒级时间戳
}

func (d *WorkerLoad) EnsureDefaults() {
	if d.Max <= 0 { d.Max = 15 }
	if d.Status == enums.WorkStatusUnknown { d.Status = enums.WorkStatusOffline }
}

// 2. pkg/util/redisx/hash_store.go — 读写分离三模态门面
type HashStore struct{ rdb *redis.Client }

func (s *HashStore) GetWorkerLoad(ctx context.Context, tenantID, workerID uint64) (*schema.WorkerLoad, error) {
	var data schema.WorkerLoad
	if err := s.rdb.HGetAll(ctx, KeyWorkerLoad(tenantID, workerID)).Scan(&data); err != nil {
		return nil, fmt.Errorf("scan worker load hash: %w", err)
	}
	data.WorkerID = workerID
	data.EnsureDefaults() // 拦截空 Hash 全零值陷阱
	return &data, nil
}

func (s *HashStore) SetWorkerLoadFull(ctx context.Context, tenantID, workerID uint64, d *schema.WorkerLoad, ttl time.Duration) error {
	d.EnsureDefaults()
	key := KeyWorkerLoad(tenantID, workerID)
	pipe := s.rdb.Pipeline()
	pipe.HSet(ctx, key, d)
	pipe.Expire(ctx, key, ttl)
	_, err := pipe.Exec(ctx)
	return err
}

func (s *HashStore) UpdateWorkerStatus(ctx context.Context, tenantID, workerID uint64, st enums.WorkStatus) error {
	// 局部字段写入：严禁传半残 WorkerLoad 结构体冲毁线上 current 与 max
	return s.rdb.HSet(ctx, KeyWorkerLoad(tenantID, workerID), "status", st.String(), "updated_at", time.Now().Unix()).Err()
}

func (s *HashStore) IncrWorkerCurrent(ctx context.Context, tenantID, workerID uint64, delta int64) (int64, error) {
	return s.rdb.HIncrBy(ctx, KeyWorkerLoad(tenantID, workerID), "current", delta).Result()
}
```
- **单测门禁（`miniredis/v2`）**：新增 `HashStore` 方法必测三项：① 空 Key 读取缺省值自愈；② 局部状态更新不冲毁相邻计数字段；③ 多协程并发 `HIncrBy` 计数零丢失。

---

## 3. TTL 生命周期与安全分布式锁 (UUID + Lua)

- **显式 TTL 铁律**：除全局持久序列器外，所有业务 Key 必须设置 `TTL > 0`（长连接路由通过心跳滑动 `Expire` 续期，防冷数据撑爆内存）；大 Hash 严禁超过 5000 字段。
- **原子安全分布式锁**：
  - **隔离锁名**：强制走 `redisx.KeyLock(biz, id)`（共享 Redis 实例必带环境前缀，防止测试环境加锁死锁线上实体）；
  - **防误删铁律**：加锁 Value 必须为唯一随机令牌（UUID/ULID）并带超时 TTL；**释放锁必须通过 Lua 原子校验令牌一致性**，严禁裸 `DEL` 误删他人新获取的锁：
```lua
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
```
