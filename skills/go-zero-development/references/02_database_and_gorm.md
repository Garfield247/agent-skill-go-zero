# 数据库存储、goctl sqlx、GORM 与迁移治理参考手册

## 1. 持久层双轨协同：`goctl + sqlx` vs `GORM / GORM Gen`

| 维度 | 流派 A：`goctl model + sqlx` (内置官方) | 流派 B：`GORM / GORM Gen` (生态扩展) |
| :--- | :--- | :--- |
| **优势与场景** | 零反射、自带行级缓存一致性；适用于 **C 端高并发核心链路**（消息管道、网关、状态机） | 强类型代码生成（`cmd/gen/generate.go`）、链式组合查询；适用于 **B 端管理后台与多维报表** |
| **黄金守则** | 临时目录剥离表前缀，仅覆盖 `*_model_gen.go`，保护手写 `*_model.go` | 严禁 `Where(fmt.Sprintf(...))`；更新零值（`0/false/""`）必须用指针或 `Select`；事务走 `db.Transaction` |

---

## 2. `sqlx` 缓存双删、跨表事务与 CAS 乱序守卫

```go
// 1. 显式收集多 Key 传入 ExecCtx 自动触发缓存双删
_, err = m.ExecCtx(ctx, func(ctx context.Context, conn sqlx.SqlConn) (sql.Result, error) {
    return conn.ExecCtx(ctx, fmt.Sprintf("UPDATE %s SET `status` = ? WHERE `id` = ?", m.table), status, s.Id)
}, fmt.Sprintf("%s%v", cacheIdPrefix, s.Id), fmt.Sprintf("%s%v", cacheSidPrefix, s.SessionId))

// 2. 跨 Model 事务原子绑定 (透传 sqlx.Session)
err := l.svcCtx.SessionsModel.TransactCtx(ctx, func(ctx context.Context, session sqlx.Session) error {
    if err := l.svcCtx.SessionsModel.UpdateStatusInTx(ctx, session, sid, status); err != nil { return err }
    return l.svcCtx.ProjectionModel.UpsertInTx(ctx, session, data)
})
```
- **CAS 乱序消息乐观守卫**：`ON DUPLICATE KEY UPDATE latest_sid = IF(VALUES(msg_time) >= msg_time, VALUES(latest_sid), latest_sid)`。

---

## 3. 数据库迁移 (`deploy/migrations/`) 与存量洗数四大红线

- 目录分层：`schema/`（`*.up.sql` / `*.down.sql`）与 `data/`（洗数补丁）。
- **存量洗数四大铁律**：1. **严禁单条无游标全表 `UPDATE`**；2. **主键游标分批**（每次 500~1000 条 `WHERE id >= ? AND id < ?`）；3. **批次间微休止**（`sleep 50ms` 让路在线流量）；4. **幂等可重入**（带 `WHERE is_migrated = 0` 过滤）。

---

## 4. 软删除唯一键“原子复活 (Revival)”与按月分表自愈

> 🚨 **核心红线**：严禁为避让软删除而移除物理唯一索引 (`UNIQUE KEY`)！

1. **捕获 1062 原子复活 SOP**：新建捕获 MySQL 1062 冲突时，若冲突行 `is_deleted == 0` 则抛业务重复错误；若 `is_deleted == 1` 则**原地复活**（更新 `is_deleted = 0, deleted_at = NULL`、覆写新属性、保留原始 `created_at/created_by`、更新 `updated_by/updated_at`）。
2. **主实体审计六件套 DDL**：`created_at`, `created_by`, `updated_at`, `updated_by`, `deleted_at`, `is_deleted`（配 `KEY idx_is_deleted`）。
3. **按月分表自愈**：每月 25 日预建下月表；写入捕获 `Error 1146 (Table doesn't exist)` 时自动建表并重试；跨月 `UNION ALL` 查询强制限制跨度 ≤ 3 个月。

---

## 5. 数据库 JSON 字段强类型治理 (`sql.Scanner` / `driver.Valuer`)

- 🚨 **红线**：严禁用 `fmt.Sprintf` 手工拼接 JSON；严禁在 Model 中将 JSON 列声明为裸 `string` 或 `map[string]any`。
- **强类型驱动映射范式**（GORM 可直接采用 `datatypes.JSONType[UserSetting]`）：
```go
type UserSetting struct {
    Theme         string `json:"theme"`          // 主题: light / dark
    NotifyEnabled bool   `json:"notify_enabled"` // 是否开启桌面通知
}
func (u UserSetting) Value() (driver.Value, error) { return json.Marshal(u) }
func (u *UserSetting) Scan(value any) error {
    if value == nil { *u = UserSetting{}; return nil }
    b, ok := value.([]byte)
    if !ok { return fmt.Errorf("expected []byte, got %T", value) }
    return json.Unmarshal(b, u)
}
```
