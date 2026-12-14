# 数据库存储、统一 DAO 边界、GORM 防坑与迁移治理参考手册

## 1. 持久层双轨架构与 `pkg/dao` 唯一持久化边界

| 维度 | 流派 A：`pkg/dao -> pkg/query` (GORM Gen 推荐主航道) | 流派 B：`goctl model + sqlx` (纯高频单表轻量流派) |
| :--- | :--- | :--- |
| **拓扑与职责** | `Logic` 仅调 `svcCtx.DAO` 语义方法；`pkg/dao` 收口事务/乐观锁/软删复活/报表聚合；`pkg/query` 仅提供强类型表达式 | C 端极简高频单键读写，自带行级 Redis 缓存双删一致性 |
| **绝对禁区** | **严禁向 `Logic` 暴露 `*gorm.DB` 或 `GenQuery`**；业务层禁写链式 `.Where()`、禁 `Updates(map[string]any)`、禁 `Unscoped()` | `scripts/gen_model.sh` 必须先生成至 `mktemp -d` 剥离表前缀，仅覆盖 `*_model_gen.go` 保护手写 `*_model.go`（生成列用 `-i` 忽略） |

### 1.1 `pkg/dao` 事务闭包、错误收敛与乐观锁契约
- **统一错误与乐观锁**：底层 `gorm.ErrRecordNotFound` 统一映射为 `dao.ErrNotFound`；条件/状态机更新校验 `RowsAffected != 1` 统一返回 `dao.ErrStateConflict`，业务层强制用 `errors.Is` 判定（禁字符串匹配）。
- **跨表原子事务闭包**：通过 `New(tx)` 在闭包内共享同一事务连接，任一子调用报错自动回滚：
```go
func (d *DAO) Transaction(ctx context.Context, fn func(tx *DAO) error) error {
	return d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error { return fn(New(tx)) })
}
```

---

## 2. 🚨 GORM 非零 `default:` 零值写入篡改防线 (Zero-Value Persistence Guard)

- **致命机理**：当模型字段带有 `gorm:"default:1"` 等**非零默认值**且业务需显式落库零值（`0` 或 `false`，如 `auto_dispatch=0`、`status=0`）时，**即使调用 `Create(&rec)` 加 `Select("*")` 也会被 GORM 回调强行篡改为 `1` 落库**！
- **三大强制守则**：
  1. **`Insert / Upsert`**：严禁对含非零 `default` 且需写 `0` 的结构体直调 `Create(&rec)`；必须在 `pkg/dao` 内通过 `stmt.Parse` 反射提取显式字段 `map[string]any` 执行 `db.Model(rec).Create(values)`（自动跳过零值自增主键与数据库动态默认列并回写主键 ID）；
  2. **`Update`**：整行保存用 `Omit("id", "created_at", "created_by").Select("*").Updates(rec)`，局部零值更新走 GORM Gen 强类型 `UpdateSimple`（严禁裸传 Struct 给 `Updates`）；
  3. **证伪单测门禁**：凡涉及非零 `default` 列写零值的 DAO 方法，**必须配 `go-sqlmock` 单测，显式断言 SQL 实际绑定参数值为 `0` / `false`**。

---

## 3. `sqlx` 多键缓存双删与跨表事务（流派 B 规范）

```go
// 1. 更新时显式收集全部关联索引缓存 Key 触发自动双删
_, err = m.ExecCtx(ctx, func(ctx context.Context, conn sqlx.SqlConn) (sql.Result, error) {
	return conn.ExecCtx(ctx, fmt.Sprintf("UPDATE %s SET `status` = ? WHERE `id` = ?", m.table), status, s.Id)
}, fmt.Sprintf("%s%v", cacheIdPrefix, s.Id), fmt.Sprintf("%s%v", cacheSidPrefix, s.BizId))

// 2. CAS 乱序消息乐观守卫：仅当新事件时间戳 >= 现存时间才推进投影
// ON DUPLICATE KEY UPDATE latest_id = IF(VALUES(msg_time) >= msg_time, VALUES(latest_id), latest_id)
```

---

## 4. 迁移洗数、软删除 1062 原子复活与按月分表自愈

1. **存量洗数四大铁律（`deploy/migrations/`）**：① 严禁无游标全表 `UPDATE`；② 主键游标分批（每次 500~1000 条 `WHERE id >= ? AND id < ?`）；③ 批次间 `sleep 50ms` 让路在线流量；④ 带 `is_migrated = 0` 保证幂等可重入。
2. **软删除唯一键“原子复活 (Revival)”**：**严禁为迁就软删除而删掉物理 `UNIQUE KEY`**！新建捕获 MySQL `1062` 冲突时：若冲突行 `is_deleted == 0` 抛业务重复异常；若 `is_deleted == 1` 则在事务内**原地复活**（置 `is_deleted = 0, deleted_at = NULL`、覆写新属性、保留原 `created_at/created_by`、刷新 `updated_at/updated_by`）。主表标配审计六件套：`created_at/by`, `updated_at/by`, `deleted_at`, `is_deleted`。
3. **按月分表冷启动自愈**：每月 25 日定时预建下月表；写入捕获 `Error 1146 (Table doesn't exist)` 时自动按基准 DDL 建表重试；跨月 `UNION ALL` 查询强制限制跨度 ≤ 3 个月。

---

## 5. 数据库 JSON 列强类型治理 (`sql.Scanner` / `driver.Valuer`)

- 🚨 **红线**：严禁 `fmt.Sprintf` 手拼 JSON；严禁在实体中将 JSON 列声明为裸 `string` 或 `map[string]any`（GORM 亦可直接用 `datatypes.JSONType[T]`）：
```go
type UserSetting struct {
	Theme         string `json:"theme"`          // 主题: light / dark
	NotifyEnabled bool   `json:"notify_enabled"` // 是否开启通知
}
func (u UserSetting) Value() (driver.Value, error) { return json.Marshal(u) }
func (u *UserSetting) Scan(value any) error {
	if value == nil { *u = UserSetting{}; return nil }
	b, ok := value.([]byte)
	if !ok { return fmt.Errorf("expected []byte, got %T", value) }
	return json.Unmarshal(b, u)
}
```
