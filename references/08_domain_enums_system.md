# 领域枚举强类型三层映射与零值安全体系

## 1. 三层映射架构与零值安全两分法则

全系统遵循**“底层存储数值化（MySQL `tinyint unsigned`） $\leftrightarrow$ 代码层强类型化（`pkg/enums/`） $\leftrightarrow$ 外层传输语义化（JSON 小写 `string`）”**：

| 枚举分类 | 典型场景 | 取值规约 | 防御机理 |
| :--- | :--- | :--- | :--- |
| **二元状态 / 启停开关** | `is_deleted`, `status` 启停, `is_guest` | **`0` 与 `1`**（`0`: 否/关/停用；`1`: 是/开/启用） | 天然对齐 Go 结构体默认零值安全（未初始化时默认未删除/未启用） |
| **多元枚举 / 状态机** | `SenderType`, `SessionStatus`, `MsgType` | **有效业务值从 `1` 开始递增**；**`0` 强制预留为 `Unknown` 占位** | **防零值穿透**：防止 DTO 漏传或变量未初始化时误击穿为有效业务状态 |

---

## 2. 标准枚举七件套标杆实现 (`pkg/enums/`：JSON / SQL / Redis Hash 三栖映射)

每个领域枚举独立文件，内聚实现 `String()`、`Desc()`、`MarshalJSON`/`UnmarshalJSON`（兼容 string/int）、`Value`/`Scan`（MySQL）、`MarshalBinary`/`UnmarshalBinary`（`go-redis` Hash 结构体映射）与**业务谓词**：

```go
package enums

type AccountStatus uint8

const (
	AccountStatusUnknown AccountStatus = iota // 0 预留 Unknown 防零值击穿
	AccountStatusOnline                       // 1 在线
	AccountStatusBusy                         // 2 忙碌
	AccountStatusOffline                      // 3 离线
)

func (a AccountStatus) String() string { return map[AccountStatus]string{1: "online", 2: "busy", 3: "offline"}[a] }
func (a AccountStatus) Desc() string   { return map[AccountStatus]string{1: "在线", 2: "忙碌", 3: "离线"}[a] }

func (a AccountStatus) MarshalJSON() ([]byte, error) { return json.Marshal(a.String()) }
func (a *AccountStatus) UnmarshalJSON(b []byte) error {
	var s string
	if err := json.Unmarshal(b, &s); err == nil { *a = ParseAccountStatus(s); return nil }
	var n uint8
	if err := json.Unmarshal(b, &n); err == nil { *a = AccountStatus(n); return nil }
	return fmt.Errorf("invalid AccountStatus: %s", string(b))
}

func (a AccountStatus) Value() (driver.Value, error) { return int64(a), nil }
func (a *AccountStatus) Scan(v any) error {
	switch val := v.(type) {
	case int64:  *a = AccountStatus(val)
	case []byte: n, _ := strconv.Atoi(string(val)); *a = AccountStatus(n)
	default:     *a = AccountStatusUnknown
	}
	return nil
}

// 实现 encoding.BinaryMarshaler/Unmarshaler，支持 go-redis HSet(&struct) 与 HGetAll.Scan(&struct)
func (a AccountStatus) MarshalBinary() ([]byte, error)  { return []byte(a.String()), nil }
func (a *AccountStatus) UnmarshalBinary(b []byte) error { *a = ParseAccountStatus(string(b)); return nil }

// 业务谓词 (🚨 严禁在 Logic 层写 status == 1 裸数字比较)
func (a AccountStatus) CanAcceptSession() bool { return a == AccountStatusOnline }
```

---

## 3. GORM Gen 强类型绑定与全局字典出口

1. **GORM Gen 映射 (`cmd/gen/generate.go`)**：通过 `gen.FieldType("status", "enums.AccountStatus")` 将 `tinyint` 列直接生成为强类型枚举字段，查询时使用 `Where(query.Account.Status.Eq(enums.AccountStatusOnline))`。
2. **全局枚举字典出口 (`/common/enums`)**：统一向前端吐出 `{Value, Name, Desc}` 列表，消除前端硬编码。
3. **单元测试门禁 (`enums_test.go`)**：新增枚举必须覆盖 `String/Desc`、业务谓词、`ParseXxx` 兜底 `Unknown`、JSON 双模反序列化、`Value/Scan` 驱动读写 5 项断言。
