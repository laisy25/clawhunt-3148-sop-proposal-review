# 接口参考 · SOP 改进提案（S6-SOPR-013）

Base path：`/api/sop-proposals`。身份头：`X-Actor-Id`（必填）、`X-Actor-Roles`、
`X-Org-Id`、`X-Site-Id`（后两者缺省取 `SOP_DEFAULT_*`）。

错误响应统一：

```json
{"detail": {"code": "illegal_transition", "message": "...", "details": {...}}}
```

框架层就失败的请求（路径参数不是 UUID、`note` 超过 2000 字、流转体里有多余字段）
也是这个信封：`422 invalid_request`，`details.errors[]` 每项带 `pointer` / `message` /
`validator`。前端只按 `detail.code` 分支即可，不存在"第二种 422 形状"。

## POST /api/sop-proposals

创建提案，状态固定为 `draft`，`submitter_id = 当前 actor`。请求体按
`docs/schema/sop_improvement_proposal.schema.json` 校验（Draft 2020-12，
`additionalProperties: false`）。

```http
POST /api/sop-proposals
X-Actor-Id: aaaaaaaa-0000-4000-8000-000000000001
X-Actor-Roles: member
Content-Type: application/json

{
  "template_id": "33333333-3333-4333-8333-333333333331",
  "title": "签到台排队超过 15 分钟时的分流步骤",
  "problem_statement": "周五下午签到台单队列排队超过 15 分钟，会员在门口滞留。",
  "proposed_change": "把签到拆成预登记与现场两条队列，现场队列超过 8 人时开第二条。",
  "priority": "high",
  "affected_step_no": 3
}
```

`201` 返回完整提案（含 `status=draft`、`submitter_id`、`org_id`、`site_id`、
`created_at`）。缺必填字段 / 类型错 / 多余字段 / `priority` 不在枚举内 → `422
schema_validation_failed`，`details.errors[]` 带 JSON Pointer。

## PATCH /api/sop-proposals/{id}

仅 `draft` 与 `needs_revision` 可改，且仅提交人可改。

- 非提交人 → `403 not_submitter`
- 状态不允许 → `409 status_not_editable`（`details.editable_statuses`）
- 试图写 `status` / `reviewer_id` / `decision_note` / `target_version_no` →
  `422 immutable_field`
- 在 `needs_revision` 改挂 `template_id` → `422 immutable_field`
  （`details.fields = ["template_id"]`，`details.status` 是当前状态）。`submitted` /
  `in_review` 等整条不可改的状态先返回上面的 `409 status_not_editable`（任何字段都
  不可改）。模板就是审批范围，提交后改挂会把审批权静默换给另一个模板的负责人，
  而审计表只记状态流转；模板选错请撤回后重建。
- 合并后不是合法文档 → `422 schema_validation_failed`

```http
PATCH /api/sop-proposals/{id}
X-Actor-Id: aaaaaaaa-0000-4000-8000-000000000001

{"priority": "urgent", "title": "签到台排队超过 15 分钟时的双队列分流"}
```

## POST /api/sop-proposals/{id}/transitions

```json
{"action": "needs_revision", "note": "补一份排队时长截图"}
```

`action` 取值（9 个可接受 token）：`submit`、`withdraw`、`start_review`、`accept`、
`reject`、`needs_revision`、`schedule`、`release`，以及兼容别名 `request_revision`
（归一为 `needs_revision`，不增加边、能力或审计动作名；审计 `action` 与错误详情只记
规范名）。**退回修改按订单用 `needs_revision`**（仅 `in_review` 可用，sop_owner）。
`note` ≤ 2000 字；`schedule` 必须带 `target_version_no`（`12` / `1.4` / `v2.0.1`）。

成功返回更新后的提案。例如 `in_review` 下由该模板 SOP 负责人发
`{"action": "needs_revision", "note": "补一份排队时长截图"}` → `200`：

```json
{
  "id": "…",
  "status": "needs_revision",
  "reviewer_id": "bbbbbbbb-0000-4000-8000-000000000002",
  "decision_note": "补一份排队时长截图",
  "target_version_no": null
}
```

同一请求改用别名 `{"action": "request_revision", "note": "…"}` 同样 `200`、状态
`needs_revision`，审计事件 `action` 记 `needs_revision`；从 `submitted` 等错误状态发
`request_revision` 仍 `409`，`details.action` 为规范名 `needs_revision`。

| 情况 | 响应 |
| --- | --- |
| 成功 | `200`，返回更新后的提案（含 `reviewer_id` / `decision_note` / `target_version_no`） |
| 未知 action | `422 unknown_action`（`details.allowed_actions` 为 9 个可接受 token，`details.action_aliases` 给别名映射） |
| 无权 | `403 not_submitter` / `sop_owner_role_required` / `template_not_owned` |
| 非法流转 | `409 illegal_transition`（`details.action` 为规范名，`details.allowed_actions` 为当前状态可用规范动作） |
| `schedule` 缺版本号 | `422 target_version_required` |
| 版本号格式错 | `422 invalid_target_version` |

## GET /api/sop-proposals

查询参数：`template_id`、`status`（逗号分隔可多值）、`priority`、`site_id`、
`submitter_id`、`page`（≥1）、`page_size`（1–100）。

```json
{
  "items": [ ... ],
  "page": 1,
  "page_size": 20,
  "total": 37,
  "pages": 2
}
```

排序固定为 `created_at DESC, id DESC`，只返回本组织未软删的记录。未知状态过滤
`422 invalid_status_filter`，`page_size` 越界 `422 invalid_page_size`。

## GET /api/sop-proposals/{id}

单条详情；不存在 / 跨组织 / 已软删 → `404 not_found`。

## GET /api/sop-proposals/{id}/events

审计时间线，按 `created_at, id` 升序：

```json
{"items": [
  {"proposal_id": "...", "from_status": null, "to_status": "draft",
   "action": "create", "actor_id": "...", "note": null, "created_at": "..."},
  {"proposal_id": "...", "from_status": "draft", "to_status": "submitted",
   "action": "submit", "actor_id": "...", "note": null, "created_at": "..."}
]}
```

## GET /api/sop-proposals/meta

状态机图（`statuses`、`terminal_statuses`、`transitions[]`，每条含 `from`、
`action`、`to`、`capability`、`requires_target_version_no`）。`transitions` 只发布
10 条规范边（退回修改为 `needs_revision`）；`actions` 列出 9 个可接受 token（8 规范 +
1 别名），`action_aliases` 给出 `{"request_revision": "needs_revision"}`。
前端按钮由此渲染。

## 错误码

| HTTP | code | 触发 |
| --- | --- | --- |
| 401 | `actor_required` / `invalid_actor` | 缺 `X-Actor-Id` 或不是 UUID |
| 403 | `not_submitter` | 非提交人修改/撤回/提交 |
| 403 | `sop_owner_role_required` | 无 `sop_owner` / `sop_admin` 角色 |
| 403 | `template_not_owned` | 有角色但不是该模板负责人 |
| 404 | `not_found` | 提案不存在或不属于本组织；路由不存在也用它 |
| 405 | `method_not_allowed` | 路径存在但动词不对 |
| 409 | `illegal_transition` / `status_not_editable` | 状态机不允许 |
| 422 | `invalid_request` | 框架层校验失败：路径/查询/请求体类型或长度不对、多余字段 |
| 422 | `schema_validation_failed` / `immutable_field` / `unknown_field` / `empty_patch` | 请求体不合契约，或改了不可变字段（含提交后改挂 `template_id`） |
| 422 | `unknown_action` / `target_version_required` / `invalid_target_version` | 流转参数不合契约 |
| 422 | `invalid_status_filter` / `invalid_priority_filter` / `invalid_page` / `invalid_page_size` | 查询参数不合契约 |
