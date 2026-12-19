# 状态机与权限（S6-SOPR-013）

`app/state_machine.py::TRANSITIONS` 是唯一事实来源，`GET /api/sop-proposals/meta`
把同一张表发布给前端。测试 `test_state_machine_legal.py::test_published_graph_equals_enforced_graph`
保证"发布的图 == 执行的图"。

## 状态

| 状态 | 含义 | 出口 |
| --- | --- | --- |
| `draft` | 提交人正在写 | `submit` → `submitted`；`withdraw` → `withdrawn` |
| `submitted` | 已提交，待负责人受理 | `start_review` → `in_review`；`withdraw` → `withdrawn` |
| `in_review` | 负责人评审中 | `accept` / `reject` / `needs_revision`（别名 `request_revision`） |
| `needs_revision` | 退回补充，提交人可改 | `submit` → `submitted` |
| `accepted` | 评审通过，待排版本 | `schedule` → `scheduled` |
| `scheduled` | 已绑定目标版本 | `release` → `released` |
| `released` | 目标版本已发布 | 终态 |
| `rejected` | 驳回 | 终态 |
| `withdrawn` | 提交人撤回 | 终态 |

## 合法边

| # | from | action | to | 能力 | 需要的请求字段 | 副作用 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `draft` | `submit` | `submitted` | submitter | `note` 可选 | 写事件 |
| 2 | `draft` | `withdraw` | `withdrawn` | submitter | `note` 可选 | 写事件 |
| 3 | `submitted` | `start_review` | `in_review` | sop_owner | `note` 可选 | `reviewer_id = actor` |
| 4 | `submitted` | `withdraw` | `withdrawn` | submitter | `note` 可选 | 写事件 |
| 5 | `needs_revision` | `submit` | `submitted` | submitter | `note` 可选 | 写事件（保留上一轮评审意见） |
| 6 | `in_review` | `accept` | `accepted` | sop_owner | `note` 可选 | `reviewer_id`、`decision_note` |
| 7 | `in_review` | `reject` | `rejected` | sop_owner | `note` 可选 | `reviewer_id`、`decision_note` |
| 8 | `in_review` | `needs_revision` | `needs_revision` | sop_owner | `note` 建议填写 | `reviewer_id`、`decision_note` |
| 9 | `accepted` | `schedule` | `scheduled` | sop_owner | `target_version_no` 必填 | 绑定 `target_version_no` |
| 10 | `scheduled` | `release` | `released` | sop_owner | `note` 可选 | 状态置 `released`，版本绑定保留 |

表外的任何 (status, action) 组合返回 409 `illegal_transition`，响应体
`details.allowed_actions` 给出该状态当前可用的动作，前端据此禁用按钮而不是靠猜。

## 动作名与别名

订单里退回修改的 action 是 `needs_revision`（`in_review → needs_revision`，sop_owner）。
首版实现的 `request_revision` 保留为**兼容别名**：

- `app/service.py::apply_transition` 入口用 `state_machine.canonical_action` 归一，
  之后的能力判定（`ensure_capability`）、状态机查表、`decision_note` 与审计 `action`
  都只看规范名 `needs_revision`；别名不增加边、不增加能力。
- 别名从错误状态发出仍 409，`IllegalTransition` 的 `action` 与
  `details.allowed_actions` 都是规范名（例如从 `submitted` 发 `request_revision` →
  409，`details.action = "needs_revision"`，且不在 `allowed_actions` 内）。
- `GET /api/sop-proposals/meta` 的 `transitions` 只发布 10 条规范边；
  `actions` 列出 9 个可接受 token（8 规范 + 1 别名），`action_aliases` 给出
  `{"request_revision": "needs_revision"}`。
- `/openapi.json` 的 `TransitionRequest.action` 带 `enum`（含 `needs_revision` 与
  `request_revision`）与 `x-action-aliases`；未知 action 由 service 返回
  `422 unknown_action`，`details.allowed_actions` 为 9 个可接受 token。
- 审计表的 `action` 一律记规范名：`request_revision` 不会出现在 `sop_proposal_event`。

## 能力

| 能力 | 判定 | 失败 |
| --- | --- | --- |
| submitter | `proposal.submitter_id == actor_id` | 403 `not_submitter` |
| sop_owner | 角色含 `sop_owner` / `sop_admin` **且** `sop_template_owner` 中有该模板的该 actor | 403 `sop_owner_role_required` / 403 `template_not_owned` |

SA 也不能越权：`sop_admin` 只是角色，范围仍在 `sop_template_owner` 里。角色与范围
两段都校验，避免"有角色就能改所有模板"。

## 事务与并发

- 流转：`SELECT ... FOR UPDATE` 锁提案行 → 鉴权 → 状态机判定 → 更新 + 写事件 →
  提交。审计与业务同事务，回滚不会留下"写过但没发生"的事件。
- 并发双击：后到者等待行锁，拿到新状态后得到 409，不会产生两条同向事件。
- `statement_timeout` / `lock_timeout` 下推在连接级，长事务不会无限挂起请求。
- 事件 `created_at` 用 `clock_timestamp()`，同一事务内多行也能稳定排序。

## 不可变字段

`status`、`reviewer_id`、`decision_note`、`target_version_no` 只能由流转接口写入；
`PATCH` 携带这些字段返回 422 `immutable_field`。`PATCH` 仅允许
`draft` / `needs_revision`，其它状态 409 `status_not_editable`。

`template_id` 只有 `draft` 可改。模板即审批范围（`ensure_sop_owner` 认的是该模板的
负责人），提交后改挂会把审批权静默换给另一个负责人；审计表只记状态流转，记不下这次
改挂，所以不做。模板选错时：`draft` 直接改；已提交则 `withdraw` 后重建
（`needs_revision` 需先 `submit` 回到 `submitted` 才能 `withdraw`）。
