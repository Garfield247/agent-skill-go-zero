# 数据库存储、统一 DAO 边界、GORM 防坑与迁移治理手册

## 1. 持久层双轨选型与唯一持久化边界

| 维度 | 流派 A：`pkg/dao -> pkg/query` (GORM Gen 主航道) | 流派 B：`goctl model + sqlx` (纯高频单表轻量) |
| :--- | :--- | :--- |
| **拓扑与职责** | `Logic` 仅调 `svcCtx.DAO` 语义方法；`pkg/dao` 收口事务/乐观锁/软删复活/聚合；`pkg/query` 仅提供强类型表达式 | C 端极简高频单键读写，自带行级 Redis 缓存双删一致性 |
| **绝对禁区** | **严禁向 `Logic` 暴露 `*gorm.DB` 或 `GenQuery`**；业务层禁写链式 `.Where()`、禁 `Updates(map[string]any)`、禁 `Unscoped()` | `scripts/gen_model.sh` 需先生成至 `mktemp -d` 剥离表前缀，仅覆盖 `*_model_gen.go` 保护手写 `*_model.go` |

---

## 2. 表建模、审计六件套与强类型 JSON 列

1. **审计与物理唯一约束**：主表标配审计六件套（`created_at/by`, `updated_at/by`, `deleted_at`, `is_deleted`）；**严禁为迁就软删除而删掉物理 `UNIQUE KEY`**。
2. **模型生成保护**：`goctl model` 生成列用 `-i` 忽略；GORM Gen 由 `make gen-dao`（`cmd/gen`）统一维护。
3. **JSON 列强类型治理**：严禁 `fmt.Sprintf` 手拼 JSON 或声明为裸 `string`/`map[string]any`；统一使用 `datatypes.JSONType[T]` 或实现 `driver.Valuer` / `sql.Scanner`：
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

---

## 3. 流派 A（`pkg/dao`）：事务、乐观锁与非零 `default` 防篡改

- **错误收敛与跨表事务**：`gorm.ErrRecordNotFound` 映射 `dao.ErrNotFound`；条件更新 `RowsAffected != 1` 返回 `dao.ErrStateConflict`（业务层统一 `errors.Is` 判定）。事务通过 `New(tx)` 在闭包共享连接：
```go
func (d *DAO) Transaction(ctx context.Context, fn func(tx *DAO) error) error {
	return d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error { return fn(New(tx)) })
}
```
- **🚨 GORM 非零 `default:` 零值篡改防线**：模型含 `gorm:"default:1"` 等非零默认值且需落库 `0`/`false` 时，**连 `Create(&rec)` 加 `Select("*")` 也会被 GORM 回调篡改为 `1`**：
  1. **`Insert / Upsert`**：在 `pkg/dao` 用 `stmt.Parse` 反射提取显式字段 `map[string]any` 执行 `db.Model(rec).Create(values)`（跳过零值自增主键与数据库动态默认列并回写主键 ID）；
  2. **`Update`**：整行保存用 `Omit("id", "created_at", "created_by").Select("*").Updates(rec)`，局部零值更新走 GORM Gen `UpdateSimple`（禁传裸 Struct 给 `Updates`）；
  3. **证伪单测门禁**：凡涉非零 `default` 列写零值的 DAO 方法，**必配 `go-sqlmock` 单测断言 SQL 绑定参数为 `0` / `false`**。

---

## 4. 流派 B（`goctl model + sqlx`）：缓存双删与 CAS 乱序守卫

```go
// 1. 更新时收集全部关联索引缓存 Key 触发自动双删
_, err = m.ExecCtx(ctx, func(ctx context.Context, conn sqlx.SqlConn) (sql.Result, error) {
	return conn.ExecCtx(ctx, fmt.Sprintf("UPDATE %s SET `status` = ? WHERE `id` = ?", m.table), status, s.Id)
}, fmt.Sprintf("%s%v", cacheIdPrefix, s.Id), fmt.Sprintf("%s%v", cacheSidPrefix, s.BizId))

// 2. CAS 乱序守卫：仅当新事件时间戳 >= 现存时间才推进投影
// ON DUPLICATE KEY UPDATE latest_id = IF(VALUES(msg_time) >= msg_time, VALUES(latest_id), latest_id)
```

---

## 5. 数据洗数、软删除 1062 原子复活与按月分表自愈

1. **存量洗数四大铁律（`deploy/migrations/`）**：禁无游标全表 `UPDATE`；按主键游标分批（`500~1000` 条 `WHERE id >= ? AND id < ?`）；批次间 `sleep 50ms`；带 `is_migrated = 0` 保证幂等可重入。
2. **软删除 1062 原地复活**：新建捕获 MySQL `1062` 冲突时，若冲突行 `is_deleted == 0` 抛业务重复异常；若 `is_deleted == 1` 则在事务内复活（置 `is_deleted = 0, deleted_at = NULL`、覆写新属性、保留原 `created_at/by`、刷新 `updated_at/by`）。
3. **按月分表自愈**：每月 25 日预建下月表；写入捕获 `Error 1146 (Table doesn't exist)` 按基准 DDL 自动建表重试；跨月 `UNION ALL` 查询跨度限 `<= 3` 个月。
