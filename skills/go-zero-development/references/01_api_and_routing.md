# API 契约、路由设计与代码生成参考手册

## 1. API 契约与路由设计规范

- **契约驱动 (SSOT)**：修改 `.api` 契约 ➔ `make <target>` 标准化生成 ➔ 编写 Logic 业务实现；**生成代码（`internal/handler/`、`internal/types/`、`routes.go`）只读**，严禁手动编辑。
- **路由分层与命名**：外部公网 `/web-api/v1/{module}/{action}`；集群内部 `/inner-api/v1/{service}/{module}/{action}`（禁外网暴露）；路径统一使用小写 `kebab-case`（如 `/user-group/detail`）。
- **核心动作动词**：`index`（分页列表）、`list`（全量字典不分页）、`detail`/`info`（单条详情）、`create`/`start`（新建/开启）、`update`（更新）、`delete`/`close`（删除/关闭）、`status`（状态切换）。
- **传参与雪花精度红线**：
  - 🚨 **禁在 URL Path 传递业务动态 ID**：GET 走 Query（`?user_id=1001`），POST/PUT 走 JSON Body；
  - 🚨 **64 位长整型防截断 (`json:",string"`)**：雪花 ID 在 DTO 中必须加 `,string`（如 `json:"id,string"`），防前端 JS 精度截断（$2^{53}-1$）。

---

## 2. API 契约模块化拆分标准 (Modular .api Architecture)

严禁单 `.api` 堆砌全系统契约，遵循**“主入口纯 import（<30 行） + 按端分目录 + `@server(group)` 与物理目录 1:1 镜像”**：
```text
app/{service}/
├── api.api                              # 主入口聚合根 (仅 syntax/info 与 import "desc/...")
└── desc/
    ├── common/common.api                # 公共字典与基础结构
    ├── admin/account.api, report.api    # 管理端领域 (group: admin_account -> internal/logic/admin_account/)
    ├── account/session.api              # 坐席/员工端领域
    ├── user/chat.api                    # 访客/C 端领域
    └── inner/company.api                # 内部服务间调用契约
```

---

## 3. 统一响应与分段错误码体系

- **标准响应体**：`{ "code": 0, "msg": "ok", "data": { "page": 1, "page_size": 20, "total": 95, "list": [] } }`（无数据时 `list` 必须返回空切片 `[]`，禁 `null`）。
- **错误码与脱敏**：统一 HTTP 200 + 业务 Code（`0` 成功；`10001~10099` 客户端参数/鉴权/频控错误；`20001~29999` 业务状态冲突；`30001~39999` 基础设施异常）；内部 `%w` 记录完整堆栈，外部响应严禁泄露 SQL/Panic 详情：
```go
httpx.SetErrorHandlerCtx(func(ctx context.Context, err error) (int, any) {
    if e, ok := err.(*errorx.CodeError); ok { return http.StatusOK, types.BaseResponse{Code: e.Code, Msg: e.Msg} }
    logx.WithContext(ctx).Errorf("[GlobalError] unhandled: %+v", err)
    return http.StatusOK, types.BaseResponse{Code: 500, Msg: "服务繁忙，请稍后重试"}
})
```

---

## 4. 核心防御性工程铁律

### 4.1 🚨 严禁跨 Logic 调用与包名遮蔽防范 (`pkg/schema`)
- **禁跨 Logic**：严禁在 `Logic A` 中实例化调用 `Logic B`；共享逻辑下沉至 `pkg/domain/`、Model 扩展或 `ServiceContext`。
- **禁 `pkg/types` 反模式**：`goctl` 生成的 DTO 位于 `internal/types`；跨服务通用模型（如 `PageReq`/`PageResult[T]`）**强制归拢至 `pkg/schema/`**（异步事件归拢至 `pkg/protocol/`），彻底规避 `pkgtypes` 包名遮蔽。

### 4.2 🚨 契约禁裸 Map / 禁 String 伪装 JSON / 强制逐字段行内注释
- **禁裸 Map 与假 JSON**：`.api` 中严禁声明 `map[string]any` 或用 `string` 接收/返回 JSON 字符串逃避强类型；
- **强制逐字段行尾注释（受 `PreToolUse` 门禁刚性拦截）**：所有路由必须配 `@doc`，出入参结构体的**每一个具名字段必须在同一行末尾附带 `// 中文说明`**（严禁以“字段名自明”为由省略导致 Swagger/Apipost 接口字典空白；单标识符匿名内嵌组合如 `PageReq` 自动豁免）：
  1. **常规字段**：写明准确业务含义（如 ``Title string `json:"title"` // 群发任务名称``）；
  2. **枚举/状态/布尔字段**：列全所有取值映射（如 ``Status uint8 `json:"status"` // 状态: 0停用 1启用``）；
  3. **时间/金额/时长字段**：注明标准格式或量纲单位（如 ``ExecuteAt string `json:"execute_at"` // 执行时间(YYYY-MM-DD HH:MM:SS)``、``Amount int64 `json:"amount"` // 实付金额(单位:分)``）。
- **多态子字段两大标准范式**：
  - **方案 A（推荐：扁平化可选嵌套结构体指针）**：
    ```api
    type SendMessageReq {
        MsgType  uint8         `json:"msg_type"`           // 消息类型: 1文本, 2图片
        TextMsg  *TextPayload  `json:"text_msg,optional"`  // 文本载荷(msg_type=1必填)
        ImageMsg *ImagePayload `json:"image_msg,optional"` // 图片载荷(msg_type=2必填)
    }
    ```
  - **方案 B（同名 `payload` 载荷：`json.RawMessage` 二次强类型反序列化）**：
    ```go
    type SendMessageReq struct {
        MsgType uint8           `json:"msg_type"` // 消息类型
        Payload json.RawMessage `json:"payload"`  // 保持原始字节，在 Logic 中按 switch MsgType 精准 Unmarshal 到强类型 Struct
    }
    ```
- **RPC 向前兼容**：Proto 新增字段用新 tag 编号，严禁修改已有编号语义，废弃字段声明 `reserved`。
