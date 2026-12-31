# Redis 缓存命名空间、强类型 Hash 门面与分布式锁手册

## 1. Key 命名空间、多租户隔离与 `redisx` 唯一入口

```text
{project}:[{env}:]{module}:{object}:[{tenant_id}:]{identifiers...}
```
- **环境与租户隔离**：`env` 区分 `local` / `dev` / `test` / `stage` / `prod`（防本地联调污染内网实例）；涉及多租户状态（会话/负载/排队/路由）时，**`tenant_id` 必须前置**于业务标识前。
- **🚨 严禁业务层裸拼 Key (`pkg/util/redisx/key.go`)**：禁在 `logic/`、`handler/`、`model/` 手写 `fmt.Sprintf` 拼 Key 或 Pub/Sub 频道；`buildKey` 仅限包内私有，外部统一调用**具名导出函数**（启动期由 `ServiceContext` 从 `c.Redis.KeyPrefix` 注入 `globalPrefix`）：
```go
package redisx

var globalPrefix = "myapp:prod"

func buildKey(module, object string, ids ...any) string {
	return strings.Join(append([]string{globalPrefix, module, object}, toStrSlice(ids)...), ":")
}

func KeyWorkerLoad(tenantID, workerID uint64) string       { return buildKey("worker", "load", tenantID, workerID) }
func KeyConnRoute(role string, tenantID, uid uint64) string { return buildKey("route", role, tenantID, uid) }
func KeyLock(biz string, uniqueID any) string              { return buildKey("lock", biz, uniqueID) }
```

---

## 2. TTL 生命周期与容量防线（全类型通用）

- **显式 TTL 铁律**：除全局持久序列器外，所有业务 Key 写入必须设 `TTL > 0`（长连接路由随心跳滑动 `Expire` 续期，防冷数据撑爆内存）。
- **防 BigKey 与阻塞禁令**：单 Hash 字段严格控制在 `5000` 以内；线上严禁 `KEYS`、全量 `HGetAll` 大 Key 或无游标扫描。

---

## 3. 强类型 Hash 建模与 `HashStore` 三模态门面

严禁在 `Logic` 散落 `map[string]string` 手动 `strconv` 解析或裸传魔法字段调 `HSet`，强制实行 **`pkg/schema` 强类型实体 + `pkg/util/redisx` 门面收口**：

1. **实体建模与枚举二进制契约 (`pkg/schema/`)**：逐字段声明 `redis:"snake_case"`（不落库的主键/派生字段省略 `redis` 标签或标 `redis:"-"`）；枚举字段必须实现 `encoding.BinaryMarshaler` / `BinaryUnmarshaler`（见 `04_domain_enums_system.md`），否则 `go-redis/v9` 运行时必报序列化失败。
2. **🚨 写入三模态隔离（严防全量 `HSet` 零值冲毁）**：`rdb.HSet(ctx, key, &struct)` 会把结构体里的 `0` 值字段一并写入冲毁线上计数，`HashStore` 必须严格拆分：
   - **全量建档/重置 (`SetXxxFull`)**：仅用于首次初始化或离线重置，传完整 `*schema.Entity` 并通过 Pipeline 原子绑定 `Expire`；
   - **局部状态演进 (`UpdateXxxStatus` / `TouchXxx`)**：门面内部仅传变更字段对 `HSet(ctx, key, "status", ..., "updated_at", ...)`（存在 String 改 Hash 历史兼容期时，仅允许在门面捕获 `WRONGTYPE` 后重建）；
   - **高并发计数 (`IncrXxx`)**：严禁 `Get -> +1 -> Set`（TOCTOU 竞态必丢数），强制走 `HIncrBy` 原子指令。
3. **🚨 读取 `HGetAll` 空键零值陷阱自愈**：Key 不存在或过期时 `HGetAll` 返回 `{}` 而非 `redis.Nil`，`.Scan(&entity)` 不报错且全字段为零值；**配置/容量型**需实现 `EnsureDefaults()` 补齐安全缺省上限与离线态，**路由/寻址型**需实现 `IsValid() bool` 区分未命中。

```go
// pkg/schema/worker_load.go
type WorkerLoad struct {
	WorkerID  uint64           `json:"worker_id"`                     // 内存回填主键，无 redis tag
	Status    enums.WorkStatus `json:"status" redis:"status"`         // 已实现 BinaryMarshaler
	Current   int              `json:"current" redis:"current"`       // 仅允许 HIncrBy 修改
	Max       int              `json:"max" redis:"max"`               // 容量上限
	UpdatedAt int64            `json:"updated_at" redis:"updated_at"` // 更新时间戳
}
func (d *WorkerLoad) EnsureDefaults() {
	if d.Max <= 0 { d.Max = 15 }
	if d.Status == enums.WorkStatusUnknown { d.Status = enums.WorkStatusOffline }
}

// pkg/util/redisx/hash_store.go
type HashStore struct{ rdb *redis.Client }

func (s *HashStore) GetWorkerLoad(ctx context.Context, tenantID, workerID uint64) (*schema.WorkerLoad, error) {
	var data schema.WorkerLoad
	if err := s.rdb.HGetAll(ctx, KeyWorkerLoad(tenantID, workerID)).Scan(&data); err != nil {
		return nil, fmt.Errorf("scan worker load hash: %w", err)
	}
	data.WorkerID = workerID
	data.EnsureDefaults()
	return &data, nil
}
func (s *HashStore) SetWorkerLoadFull(ctx context.Context, tenantID, workerID uint64, d *schema.WorkerLoad, ttl time.Duration) error {
	d.EnsureDefaults()
	key := KeyWorkerLoad(tenantID, workerID)
	pipe := s.rdb.Pipeline()
	pipe.HSet(ctx, key, d); pipe.Expire(ctx, key, ttl)
	_, err := pipe.Exec(ctx); return err
}
func (s *HashStore) UpdateWorkerStatus(ctx context.Context, tenantID, workerID uint64, st enums.WorkStatus) error {
	return s.rdb.HSet(ctx, KeyWorkerLoad(tenantID, workerID), "status", st.String(), "updated_at", time.Now().Unix()).Err()
}
func (s *HashStore) IncrWorkerCurrent(ctx context.Context, tenantID, workerID uint64, delta int64) (int64, error) {
	return s.rdb.HIncrBy(ctx, KeyWorkerLoad(tenantID, workerID), "current", delta).Result()
}
```

---

## 4. 原子安全分布式锁 (`UUID + Lua`)

- **隔离锁名与防误删**：强制经 `redisx.KeyLock(biz, id)` 加环境前缀锁；Value 必须为随机唯一令牌（UUID/ULID）并带超时 TTL，临界区超耗时配看门狗续期或落库幂等。**释放锁必须用 Lua 校验令牌一致性**，严禁裸 `DEL`：
```lua
if redis.call("get", KEYS[1]) == ARGV[1] then return redis.call("del", KEYS[1]) else return 0 end
```

---

## 5. `miniredis/v2` 单测门禁

新增或改造 `HashStore` / 锁方法必跑 `miniredis/v2` + `go test -race` 覆盖三项：① 空 Key 读取缺省值自愈；② 局部更新不冲毁相邻计数；③ 多协程并发 `HIncrBy` 零丢失与锁令牌防误删。
