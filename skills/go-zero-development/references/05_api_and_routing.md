# API 契约、Swagger 导出、路由与 zrpc 规范手册

## 1. 契约驱动与模块化目录拓扑

- **契约驱动 (SSOT)**：修改 `.api` ➔ `make gen-api`（及按需 `make api-swagger`）➔ 编写 `Logic`；**`internal/handler/`、`internal/types/`、`routes.go` 全量只读**。
- **主入口纯 `import`（<30 行） + 按端分目录**（`@server(group)` 与 `internal/logic/<group>/` 1:1 镜像）：
```text
app/{service}/
├── {service_snake}.api                  # 主入口聚合根 (与 service 同名如 api_server.api；配齐 info(title,desc,version) 与 import)
└── desc/
    ├── common/common.api                # 公共字典与基础结构
    ├── admin/account.api, report.api    # 管理端领域 (group: admin_account -> internal/logic/admin_account/)
    ├── account/session.api              # 坐席/员工端领域
    ├── user/chat.api                    # 访客/C 端领域
    └── inner/company.api                # 内部服务间调用契约
```

---

## 2. 路由、`@server` 与 `@doc` 规范（Swagger 导出兼容）

- **路由分层与双轨命名**：公网 `/web-api/v1/{module}/{action}`；内网 `/inner-api/v1/{service}/{module}/{action}`（禁露外网）。URL 路径与服务目录用 `kebab-case`，**Go 包名与 `@server(group)` 强制 `snake_case`（禁 `-`）**。
- **`@server` 完整声明**：声明完整 `prefix`、`group`、`middleware`；外部接口平台需要中文分组目录时补充 `swtags: "中文分组"`（保持 `group` 为英文 `snake_case`）；鉴权使用 `jwt:` 时 `goctl-swagger` 会自动附加 `security` 标记。
- **核心动作动词**：`index`（分页）、`list`（全量字典）、`detail`/`info`（详情）、`create`/`start`（新建）、`update`（更新）、`delete`/`close`（删除）、`status`（状态切换）。
- **`@doc` 必填**：常规接口用 `@doc "接口中文标题"`（映射 Swagger `summary`），复杂接口用多行 `@doc(summary: "..." description: "...")` 补齐详细说明。

---

## 3. DTO 结构体、Swagger Schema 映射与契约红线

- **传参载体与 `form/json` 严格隔离**：常规查询推荐 GET 走 `form:"..."`、写操作走 `json:"..."`（若业务或既定项目设计使用 RESTful Path 参数如 `/orders/:id`，按项目设计执行并标 `path:"id"`）。🚨 **`goctl-swagger` 检出任意 `form` Tag 即把该接口标为 `multipart/form-data`，POST/PUT/PATCH JSON 请求结构体严禁混入 `form`**。
- **🚨 禁外层信封套娃与空返参约定**：`./template/api/handler.tpl` 已通过 `xhttp.Ok/Fail` 包裹 `BaseResponse[T]`（自适应 `errorx.CodeSuccess` `200`/`0`，见 `03_errorx_xhttp_and_templates.md`），**`.api` 的 `*Resp` 严禁手写 `Code/Msg/Data` 外层字段**；无业务返参时省略 `returns` 或返回空结构，分页空列表初始化 `[]`（禁 `null`）。
- **强类型唯一命名与禁弱类型**：跨模块 `Req/Resp` 命名保持全局唯一防导入合并时 `$ref` 覆盖；**严禁 `map[string]any`、`interface{}`、`any`、假 JSON 字符串与多维切片（如 `[][]Struct`）**，防止 Swagger 退化为空 `object` 或 `Format: "UNKNOWN"`。
- **雪花 ID 防截断**：标准出参标 `json:",string"`（防 JS $2^{53}-1$ 截断），混合类型入参统一用 `pkg/schema.FlexUint64`。
- **🚨 强制逐字段行尾注释 + 约束标签（受 `PreToolUse` 门禁拦截）**：除单标识符匿名内嵌（如 `PageReq`）外，**每个具名字段行尾必须带 `// 中文说明`**（直接映射为 Swagger `description`），并结合 `optional`（决定 `required`）、`default=...`、`options=a|b`（生成 `enum`）、`range=[1:100]`、`example=...` 导出完整字段字典：
  1. **常规字段**：写明业务含义（如 ``Title string `json:"title"` // 群发任务名称``）；
  2. **枚举/状态/布尔字段**：列全取值映射（如 ``Status uint8 `json:"status,options=0|1"` // 状态: 0停用 1启用``）；
  3. **时间/金额/时长字段**：注明格式或量纲（如 ``Amount int64 `json:"amount"` // 实付金额(单位:分)``）。
- **多态子字段两大标准范式**：
  - **方案 A（推荐：可选嵌套结构体指针）**：
    ```api
    type SendMessageReq {
        MsgType  uint8         `json:"msg_type"`           // 消息类型: 1文本, 2图片
        TextMsg  *TextPayload  `json:"text_msg,optional"`  // 文本载荷(msg_type=1必填)
        ImageMsg *ImagePayload `json:"image_msg,optional"` // 图片载荷(msg_type=2必填)
    }
    ```
  - **方案 B（`json.RawMessage` 二次反序列化，仅用于 Go DTO）**：在结构体中以 `Payload json.RawMessage` 保留原始字节，在 `Logic` 内按 `MsgType` 精准 `Unmarshal`。

---

## 4. Logic 分层边界、包名防遮蔽与 `httpx` 校验/上传

- **禁跨 `Logic` 互调与 `pkg/types` 遮蔽**：共享逻辑下沉 `pkg/domain/`、Model 或 `ServiceContext`；跨服务/WS/MQ 通用模型归拢 `pkg/schema/`（异步事件归 `pkg/protocol/`），严禁建 `pkg/types` 遮蔽 `internal/types`。
- **校验与中文报错**：`httpx.Parse` 自动触发请求体 `Validate() error` 或全局 `httpx.SetValidator(...)`，校验失败经 `xhttp.ParamError` 收口为 `CodeErrParam`（600）。
- **文件上传 (`multipart/form-data`)**：不在 `.api` 中把二进制流塞入 `types.*Req`，在自定义 Handler 调用 `r.ParseMultipartForm` + `r.FormFile` 校验体积上限与文件头魔数后再交由 `Logic` 处理。

---

## 5. `zrpc` 跨服务透传与 Proto 向前兼容

- **超时与元数据/错误透传**：`zrpc` 默认超时仅 `2000ms`（慢调用在 YAML 显式覆写）；Client 经 `zrpc.WithUnaryClientInterceptor` 写入 `request_id`/租户至 `metadata`，Server 经 `s.AddUnaryInterceptors` 注入 `pkg/ctxdata` 并将 `*errorx.BusinessError` 编码为 `status.Error`，调用端还原透传防统一掩码成 500。
- **Proto 向前兼容**：新增字段用新 tag 编号，不改已有编号语义，废弃字段声明 `reserved`。
