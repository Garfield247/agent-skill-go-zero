# API 契约、路由设计与代码生成参考手册

## 1. API 契约与路由设计规范

- **契约驱动 (SSOT)**：修改 `.api` 契约 ➔ `make <target>` 标准化生成 ➔ 编写 Logic 业务实现；**生成代码（`internal/handler/`、`internal/types/`、`routes.go`）只读**，严禁手动编辑。
- **路由分层与双轨命名铁律 (Kebab vs Snake)**：外部公网 `/web-api/v1/{module}/{action}`；集群内部 `/inner-api/v1/{service}/{module}/{action}`（禁外网暴露）；URL 路径与微服务顶层/编译产物目录统一用中划线 `kebab-case`（如 `api-server`、`/user-group/detail`），而 **Go 源码包名与 `.api` 中的 `@server(group)` 严禁包含中划线 `-`，强制使用下划线 `snake_case`**（如 `group: admin_account`）。
- **核心动作动词**：`index`（分页列表）、`list`（全量字典不分页）、`detail`/`info`（单条详情）、`create`/`start`（新建/开启）、`update`（更新）、`delete`/`close`（删除/关闭）、`status`（状态切换）。
- **传参与雪花精度红线**：
  - **传参载体默认约定（除明确业务需求或具体项目接口设计外）**：常规查询推荐 GET 走 Query（`?user_id=1001`）、写操作走 JSON Body；若业务或项目既定契约使用 RESTful Path 参数（如 `/orders/:id`），按具体项目设计执行并通过 `path:"id"` Tag 接参；
  - 🚨 **64 位长整型防截断 (`json:",string"` 与 `schema.FlexUint64`)**：雪花 ID 在标准出参 DTO 中必须标注 `,string`（如 `json:"id,string"`），防前端 JS 精度截断（$2^{53}-1$）；若跨端入参或历史存量 JSON 字段存在数字（`123`）、字符串（`"123"`）或空串混合输入，统一使用 `pkg/schema.FlexUint64`（入参双向兼容解析，出参恒定序列化为带引号字符串）。

---

## 2. API 契约模块化拆分标准 (Modular .api Architecture)

严禁单 `.api` 堆砌全系统契约，遵循**“主入口纯 import（<30 行） + 按端分目录 + `@server(group)` 与物理目录 1:1 镜像”**：
```text
app/{service}/
├── {service_snake}.api                  # 主入口聚合根 (与 service 同名，如 api_server.api；仅 syntax/info 与 import "desc/...")
└── desc/
    ├── common/common.api                # 公共字典与基础结构
    ├── admin/account.api, report.api    # 管理端领域 (group: admin_account -> internal/logic/admin_account/)
    ├── account/session.api              # 坐席/员工端领域
    ├── user/chat.api                    # 访客/C 端领域
    └── inner/company.api                # 内部服务间调用契约
```

---

## 3. 统一响应信封、自适应状态码与契约禁套娃红线

- **统一响应信封 (`pkg/xhttp.BaseResponse[T]`)**：HTTP Status 恒为 `200`，外层固定为 `{ "code": 200, "msg": "success", "data": { ... }, "request_id": "..." }`（**自适应成功码**：存量项目严格对齐既有 `errorx.CodeSuccess` 定义的 `200` 或 `0`，严禁硬编码魔法数字；分页无数据时 `list` 必须初始化空切片 `[]`，禁 `null`）。
- **状态码与白名单脱敏 (`pkg/errorx` + `xhttp.Fail`)**：立项默认采用中台标准码（`200/0` 成功、`400` 业务/服务异常、`401` 未认证、`403` Token/无权限、`600` 参数错误、`800` 路由/Method 错误、`900` 内部依赖故障、`4xxx/5xxx` 具名领域码）；**仅 `errors.As` 命中的 `*errorx.BusinessError` 允许向前端透出 `Msg`**，其余底层 DB/RPC 原始错误一律记 `Errorf` 堆栈日志并对外掩码为 `"服务内部错误"`（完整代码与立项 `./template` 托管见 `03_errorx_xhttp_and_templates.md`）。
- **🚨 `.api` 契约禁外层信封套娃红线**：因 `./template/api/handler.tpl` 已统一调用 `xhttp.Ok / Fail` 自动包裹外层信封，**严禁在 `.api` 的 `*Resp` 结构体中重复声明 `Code / Msg / Data` 外层套娃字段**，`.api` 仅定义纯净的 `Data` 内部业务字段（无返回载荷的写接口省略 `returns` 或返回空结构）。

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

---

## 5. `httpx` 参数校验、文件上传与 `zrpc` 跨服务约定

1. **校验与自定义中文报错**：`httpx.Parse` 会在反序列化后自动触发结构体自身的 `Validate() error` 方法，也可在启动期调用 `httpx.SetValidator(...)` 注入统一中文校验器；校验失败经 `xhttp.ParamError` 收口为 `CodeErrParam`（600）。
2. **文件上传（`multipart/form-data`）**：上传接口不在 `.api` 中把二进制流写进 `types.*Req`，在自定义 Handler 中调用 `r.ParseMultipartForm` + `r.FormFile` 读取并校验体积上限与文件头魔数后再传 `io.Reader` / 元数据给 `Logic`。
3. **`zrpc` 跨服务透传与错误还原**：`zrpc` 客户端/服务端默认超时仅 **`2000ms`**，慢调用需在 YAML 显式覆盖；客户端经 `zrpc.WithUnaryClientInterceptor` 将 `request_id` 与租户身份写入 gRPC `metadata`，服务端经 `s.AddUnaryInterceptors` 注入 `pkg/ctxdata` 并把 `*errorx.BusinessError` 编码为 `status.Error`，调用端还原透传防统一掩码成 500。

---

## 6. Swagger / OpenAPI 导出友好编写规范（直导 Apipost / Apifox / Postman）

为保证 `.api` 经 `goctl-swagger` 导出后可直接无损导入第三方接口平台联调与生成文档，必须满足以下 6 条规范：

1. **主入口 `info` 与路由 `@server` 完整**：主入口 `.api` 配齐 `info(title, desc, version)`；`@server` 声明完整 `prefix`，需要中文模块分组时补充 `swtags: "中文分组"`（保留 `group` 为 `snake_case` Go 包名）。
2. **`@doc` 写清摘要与描述**：常规接口用 `@doc "接口中文标题"` 生成 Swagger `summary`；复杂接口用多行 `@doc ( summary: "..." description: "..." )` 补齐详细说明。
3. **Tag 与行尾注释精准映射 Schema**：
   - 每个字段行尾 `// 中文说明` 映射为 Swagger `description`；
   - 合理使用 `go-zero` 标签：`optional`（区分 `required`）、`default=...`、`options=a|b`（生成 `enum`）、`range=[1:100]`（生成最值约束）与 `example=...`。
4. **严格区分 `json` 与 `form` Tag（防 Content-Type 错乱）**：`goctl-swagger` 检测到任意字段含 `form` Tag 会把该接口标记为 `multipart/form-data`；因此 **POST/PUT/PATCH JSON 请求结构体严禁混入 `form:"..."`**，`form` 仅用于 GET Query 或文件上传表单。
5. **禁匿名/弱类型与多维切片**：`interface{}` / `any` / `map` 会退化为无字段说明的空 `object`，多维切片（如 `[][]Struct`）会导出 `Format: "UNKNOWN"`；一律声明具名强类型 `Struct` 保证 `$ref` 模型树完整。
6. **避免空壳与冲突命名**：所有跨模块共享 Req/Resp 类型命名保持全局唯一防合并导入时 `$ref` 覆盖；写接口无业务返参时直接省略 `returns (...)` 或明确返回空结构，不保留未使用的幽灵结构体。
