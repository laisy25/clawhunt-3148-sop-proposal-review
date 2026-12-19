# 会员空间平台 · SOP 改进提案登记与评审状态流转（S6-SOPR-013）

改进提案的登记、评审、纳入版本与发布回收。FastAPI + SQLAlchemy 2 + Alembic +
PostgreSQL 16，真实数据库、真实迁移、真实权限校验；业务字段按 S6-SOPR-012 的
JSON Schema 校验；每次流转在**同一事务**内追加一条只追加审计事件。

## 交付内容

```
app/
  state_machine.py        状态机（10 条合法边 + 8 个规范动作 + 1 个兼容别名 + 能力标注），表驱动，纯函数
  service.py              创建 / 修改 / 流转 / 查询，行锁 + 检查顺序固定
  permissions.py          submitter 与 sop_owner 两种能力；owner 需"角色 + 模板范围"两者
  audit.py                审计写入（与业务同事务）
  schemas.py              JSON Schema 校验、PATCH 合并校验、序列化
  iam.py                  S2-IAM 接口桩（X-Actor-Id / X-Actor-Roles / X-Org-Id / X-Site-Id）
  models.py               3 张表：提案、审计事件、模板负责人范围
  routers/proposals.py    4 个约定接口 + 状态机元数据 + 事件时间线
  main.py                 应用工厂、错误信封、/healthz
alembic/versions/
  3148a1_sop_proposal.py  建表 + CHECK 约束 + 部分索引 + 审计表数据库层 ACL
docs/schema/sop_improvement_proposal.schema.json   S6-SOPR-012 冻结契约（Draft 2020-12）
docs/state-machine.md     状态机与权限对照
docs/api-sop-proposals.md 接口参考（含错误码与示例）
tests/                    114 条用例（真库、真迁移、真 403/409/422）
scripts/bootstrap_db.py   建角色/建库/迁移
scripts/collect_evidence.py  生成 evidence/
scripts/needs_revision_receipt.py  needs_revision 样例请求/响应（真 HTTP）
evidence/                 tests.txt、alembic.txt、openapi.json、schema.txt、live-run.txt、
                          needs-revision-receipt.txt（needs_revision / 别名 / 403 / 409 样例）、
                          event-trail.txt（真库审计轨迹）、rerun-20261219.txt（本轮复跑转录）
```

## 运行与测试

依赖 PostgreSQL 16（交付机 16.9、本轮复核机 16.2 均跑过全套）。所有连接串来自环境变量，仓库内没有
任何 DSN、口令或真实数据。

```bash
pip install -r requirements-dev.txt

# 1) 建角色、建库、跑迁移（需要一次超级用户连接）
export SOP_ADMIN_DSN='postgresql+psycopg://postgres@127.0.0.1:5432/postgres'
export SOP_APP_DSN='postgresql+psycopg://sop3148_app@127.0.0.1:5432/sop3148'
export SOP_APP_DB_ROLE='sop3148_app'
python scripts/bootstrap_db.py --admin-dsn "$SOP_ADMIN_DSN" --reset

# 2) 直接验证迁移可正反跑（验收 4；测试里也会跑）
#    alembic 用属主连到应用库；第 1 步的 postgres 库 DSN 在这里不可用
#    （属主在 postgres 库没有 schema 建表权，会报 permission denied for schema public）
export SOP_ADMIN_DSN='postgresql+psycopg://sop3148_owner@127.0.0.1:5432/sop3148'
export SOP_APP_DSN='postgresql+psycopg://sop3148_app@127.0.0.1:5432/sop3148'
python -m alembic upgrade head
python -m alembic downgrade -1
python -m alembic upgrade head

# 3) 全量测试（测试自己会再 bootstrap 一次，使用独立数据库 sop3148 / sop3148_mig）
python -m pytest

# 4) 证据（可选；已随仓库提供）
python scripts/collect_evidence.py
```

> Windows PowerShell 下把 `export NAME=value` 换成 `$env:NAME="value"`，把
> `"$SOP_ADMIN_DSN"` 换成 `$env:SOP_ADMIN_DSN`，其余命令原样可跑。

`.env.example` 里放的就是第 2 步那组值：`SOP_ADMIN_DSN` 指向**应用库**、由属主连接；
第 1 步的一次性超级用户 DSN 只走 `bootstrap_db.py --admin-dsn` 命令行参数，不从环境文件读。

`pytest` 末行（2026-12-19 返工复跑，PostgreSQL 16.9）：`114 passed, 1 warning in 38.51s`，
exit 0（完整输出见 `evidence/tests.txt`；同一次返工的裸跑为 `114 passed, 1 warning in 37.50s`）。
验收分项与 API 的 `-q` 复跑、alembic 四条 CLI、真 HTTP 转录见 `evidence/rerun-20261219.txt`；
`needs_revision` 的样例请求/响应见 `evidence/needs-revision-receipt.txt`，真库审计轨迹见
`evidence/needs-revision-event-trail.txt`，全流程真 HTTP 见 `evidence/live-run.txt`；
更早的 2026-12-12 / 2026-12-13 记录保留在 `evidence/rerun-20261212.txt` /
`evidence/rerun-20261213.txt`。
测试默认连 `127.0.0.1:55498`，可用 `SOP_TEST_PG_HOST` / `SOP_TEST_PG_PORT` /
`SOP_TEST_ADMIN_DSN` / `SOP_TEST_APP_DSN` 覆盖，或用
`SOP_TEST_SKIP_BOOTSTRAP=1` 复用已建好的库。

测试夹具与种子数据的落点：

| 内容 | 文件 |
| --- | --- |
| 建库/清表/客户端/种子 fixture | `tests/conftest.py`（`provisioned_database`、`clean_tables`、`seeded`） |
| 虚构 actor、合法文档、状态推进 helper | `tests/helpers.py`（`SUBMITTER`/`OWNER`/`STRANGER`/`OTHER_OWNER`、`reach_state`） |
| 模板负责人范围（幂等写入） | `app/seed.py::seed_template_owner` |
| 迁移期授权角色 | `SOP_APP_DB_ROLE`，由 `alembic/versions/3148a1_sop_proposal.py` 执行 GRANT/REVOKE |
| 证据生成 | `scripts/collect_evidence.py`、`scripts/live_demo.py` |

## 环境变量

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `SOP_APP_DSN` | 是 | 运行期唯一使用的连接串（应用角色） |
| `SOP_ADMIN_DSN` | 迁移时 | 迁移属主连接串，只被 Alembic 读取 |
| `SOP_APP_DB_ROLE` | 否 | 迁移据此对应用角色 GRANT/REVOKE；不设则跳过授权块 |
| `SOP_IAM_MODE` | 否 | 目前仅 `stub`；其它取值启动即报错，避免"以为接了真 IAM" |
| `SOP_DEFAULT_ORG_ID` / `SOP_DEFAULT_SITE_ID` | 否 | 请求头缺省时的组织/站点 |
| `SOP_STATEMENT_TIMEOUT_MS` / `SOP_LOCK_TIMEOUT_MS` | 否 | 下推到连接级（默认 5000 / 3000），行锁等待超时而不是无限挂起 |

## 验收对照

| 验收标准 | 实现 | 用例 |
| --- | --- | --- |
| 1. 每条合法流转各有一条测试，另有 ≥5 条非法流转返回 409 | 10 条合法边逐条参数化（退回修改为订单动作名 `needs_revision`）；19 条非法边逐条断言 409 + 状态未变 + 无审计，别名越界另有一条 409 用例 | `tests/test_state_machine_legal.py::test_legal_transition_is_allowed`、`tests/test_state_machine_illegal.py::test_illegal_transition_returns_409`、`::test_request_revision_alias_from_wrong_state_returns_409` |
| 2. 非 SOP 负责人执行 accept 返回 403 | 先鉴权后判状态：缺角色 403 `sop_owner_role_required`，有角色但非该模板负责人 403 `template_not_owned` | `tests/test_permissions.py::test_non_sop_owner_accept_returns_403`、`::test_sop_owner_of_another_template_returns_403` |
| 3. 每次流转后 `sop_proposal_event` 新增一条、from/to 正确 | 审计与业务同事务写入；`clock_timestamp()` 保证同事务内也可稳定排序 | `tests/test_audit_events.py::test_transition_appends_one_event_with_correct_statuses`、`::test_event_trail_follows_the_whole_review_cycle` |
| 4. `alembic upgrade head` 与 `downgrade -1` 均成功 | 独立库 `sop3148_mig` 上跑真实 CLI：升级→降级→再升级；另跑 `alembic check` 确认模型与迁移无漂移 | `tests/test_migration.py::test_upgrade_head_then_downgrade_one_then_upgrade_again`、`::test_migration_matches_orm_metadata` |

## 状态机

```
draft          --submit-->          submitted
draft          --withdraw-->        withdrawn
submitted      --start_review-->    in_review
submitted      --withdraw-->        withdrawn
in_review      --accept-->          accepted
in_review      --reject-->          rejected
in_review      --needs_revision-->  needs_revision
needs_revision --submit-->          submitted
accepted       --schedule-->        scheduled
scheduled      --release-->         released
```

10 条边、8 个规范动作（`submit` / `withdraw` 由提交人发起，其余由该模板 SOP 负责人
发起）。退回修改的 action 按订单写 **`needs_revision`**；首版用过的
`request_revision` 保留为**兼容别名**，在权限与状态判定之前归一为
`needs_revision`，不新增边、不新增能力、不新增审计动作名（详见下方「动作名与别名」）。
`needs_revision` 可重新 `submit`；`accepted → schedule` 必须带
`target_version_no`（格式 `12` / `1.4` / `v2.0.1`），数据库 CHECK 也保证
`scheduled` 行一定有版本号；`release` 表示目标版本已发布，版本绑定不被清空。

### 动作名与别名

| 输入 `action` | 规范动作 | 能力 | 说明 |
| --- | --- | --- | --- |
| `needs_revision` | `needs_revision` | sop_owner | **订单动作名**，`in_review → needs_revision` |
| `request_revision` | `needs_revision` | sop_owner | 兼容别名；归一后走同一条边、同一能力、同一审计动作名 |

- 归一发生在 `app/service.py::apply_transition` 入口（`state_machine.canonical_action`），
  之后的鉴权、状态机查表、`decision_note`、审计 `action` 全部看到规范名
  `needs_revision`；别名从错误状态发出仍返回 409，错误详情里的 `action` 是规范名。
- `GET /api/sop-proposals/meta` 的 `transitions` 只发布 10 条规范边；
  `actions` 列出 9 个可接受 token（8 规范 + 1 别名），`action_aliases` 给出
  `{"request_revision": "needs_revision"}`。
- `/openapi.json` 的 `TransitionRequest.action` 带 `enum`（含 `needs_revision` 与
  `request_revision`）与 `x-action-aliases`，描述写明归一口径；未知 action 仍由
  service 返回 `422 unknown_action`（`details.allowed_actions` 为 9 个可接受 token）。

### 合法边清单（10 条，逐条有测试）

| # | from | action | to | 能力 |
| --- | --- | --- | --- | --- |
| 1 | `draft` | `submit` | `submitted` | submitter |
| 2 | `draft` | `withdraw` | `withdrawn` | submitter |
| 3 | `submitted` | `start_review` | `in_review` | sop_owner |
| 4 | `submitted` | `withdraw` | `withdrawn` | submitter |
| 5 | `needs_revision` | `submit` | `submitted` | submitter |
| 6 | `in_review` | `accept` | `accepted` | sop_owner |
| 7 | `in_review` | `reject` | `rejected` | sop_owner |
| 8 | `in_review` | `needs_revision` | `needs_revision` | sop_owner |
| 9 | `accepted` | `schedule` | `scheduled` | sop_owner |
| 10 | `scheduled` | `release` | `released` | sop_owner |

> 第 8 条用订单动作名 `needs_revision`；别名 `request_revision` 走同一行，
> 不计入另一条边（`tests/test_state_machine_legal.py::test_request_revision_alias_is_normalised`）。

### 非法边清单（19 条，逐条断言 409 + 状态未变 + 无审计）

| # | from | action | 说明 |
| --- | --- | --- | --- |
| 1 | `draft` | `accept` | 未提交不能通过 |
| 2 | `draft` | `start_review` | 未提交不能受理 |
| 3 | `draft` | `release` | 未排版本不能发布 |
| 4 | `draft` | `needs_revision` | 未受理不能退回 |
| 5 | `submitted` | `accept` | 未受理不能通过 |
| 6 | `submitted` | `needs_revision` | 未受理不能退回 |
| 7 | `submitted` | `schedule` | 未通过不能排版本 |
| 8 | `in_review` | `submit` | 评审中不能再提交 |
| 9 | `in_review` | `withdraw` | 评审中不能撤回 |
| 10 | `needs_revision` | `accept` | 退回态不能通过 |
| 11 | `needs_revision` | `needs_revision` | 退回态不能再次退回 |
| 12 | `accepted` | `accept` | 不能重复通过 |
| 13 | `accepted` | `needs_revision` | 已通过不能再退回 |
| 14 | `scheduled` | `submit` | 已排版本不能再提交 |
| 15 | `scheduled` | `accept` | 已排版本不能再通过 |
| 16 | `released` | `schedule` | 已发布不能重排 |
| 17 | `rejected` | `submit` | 终态 |
| 18 | `withdrawn` | `submit` | 终态 |
| 19 | `withdrawn` | `start_review` | 终态 |

别名越界同样 409：从 `submitted` 发 `request_revision`，错误详情里的 `action` 归一到
`needs_revision` 且不在 `allowed_actions` 内
（`tests/test_state_machine_illegal.py::test_request_revision_alias_from_wrong_state_returns_409`）。

完整对照见 `docs/state-machine.md`，运行时可用 `GET /api/sop-proposals/meta` 取
同一张图（前端按钮由此渲染，不硬编码）。

`release` 的授权口径与 `schedule` 完全一致：必须是该模板的 SOP 负责人（角色 +
`sop_template_owner` 范围），没有"系统自动发布"的旁路，也没有独立的 service 身份。
发布工单接入时，要么让发布账号持有对应模板的负责人范围，要么直接调用
`app/service.py::apply_transition(..., action="release")` 并把 `note` 写成发布单号——
两条路径都走同一套状态机与审计，不新增后门。`release` 只在目标版本真正发布后执行，
本单不订阅发布事件（避免臆造对方表结构）。

## 检查顺序（可预测的错误码）

1. 未知 `action` → 422 `unknown_action`（`details.allowed_actions` 为 9 个可接受 token：
   8 个规范动作 + 别名 `request_revision`；`details.action_aliases` 给出别名映射）
2. 提案不存在 / 跨租户 / 已软删 → 404 `not_found`
3. 无权限 → 403（`not_submitter` / `sop_owner_role_required` / `template_not_owned`）
4. 非法流转 → 409 `illegal_transition`（`details.allowed_actions` 给出当前可用动作）
5. `schedule` 缺版本号 → 422 `target_version_required`；格式不对 → 422 `invalid_target_version`

鉴权先于状态判断：外部人永远拿 403，不会从 409/403 的差异里推断提案状态。
写路径统一 `SELECT ... FOR UPDATE` 锁提案行，并发双击时后到者重读到新状态并得到
409，不会写出重复事件。

框架级失败也走同一个信封：路径参数不是 UUID、`note` 超长、流转体带未知字段
（Pydantic `extra=forbid`）→ `422 invalid_request`（`details.errors[]` 带 JSON Pointer）；
未知路由 / 动词不对 → `404 not_found` / `405 method_not_allowed`。也就是说
`detail.code` 在任何失败响应上都存在，前端不需要为"两种 422"写两套分支。

`PATCH` 里 `template_id` 只有 `draft` 可改：模板就是审批范围（`ensure_sop_owner`
认的是 `proposal.template_id` 的负责人），提交之后再改挂等于把审批权静默换人，
而审计表只记状态流转、记不下这次改挂。提交后发现模板选错，走
`withdraw`（`needs_revision` 需先 `submit` 回到 `submitted`）再重建，而不是中途改挂。

## 数据与保密

- 仓库内全部为虚构示例数据（虚构模板、虚构提案、`example.invalid` 链接），无真实
  个人信息或企业信息，不含客户名称。
- 审计只追加：应用层无 UPDATE/DELETE 代码路径；数据库层对应用角色，
  `sop_proposal_event` 只 `GRANT SELECT, INSERT`，`UPDATE/DELETE/TRUNCATE` 被
  PostgreSQL 拒绝（42501）；提案表**不授 DELETE**（删除一律是 `deleted_at` 软删），
  所以审计行既不能被直接删，也不能经外键 `ON DELETE CASCADE` 间接删掉。测试以应用
  角色逐条验证这四条路径。
- 配置与密钥只从环境变量读取；未引入任何向境外发送数据的第三方 SDK。
- 本单信息仅用于完成本单。

## 与其他工单的对接点

- **S3-SOP（SOP 引擎与工作台）**：本单只存 `template_id` 与 `affected_step_no`，
  不复制模板正文；`sop_template_owner` 是"谁是某模板负责人"的本地投影，S3 上线后
  改为从其负责人接口同步（写入函数 `app/seed.py::seed_template_owner`）。
- **S2-IAM（身份、角色与数据范围）**：`app/iam.py::resolve_principal` 是唯一身份
  入口，接入时替换为 IAM 客户端调用，返回 `actor_id`、`roles`、`org_id`、`site_id`
  四元组即可；`org_id` / `site_id` 已贯穿全部表、查询与响应，数据范围可直接收敛。
- **前端工作台 / 小程序**：契约见 `docs/api-sop-proposals.md` 与 `/openapi.json`；
  错误统一 `{"detail": {"code", ...}}`；状态机图取 `GET /api/sop-proposals/meta`。
- **版本发布流程**：`release` 由发布工单在"目标版本真正发布"后调用（当前由负责人
  手动触发），本单不订阅发布事件，避免臆造对方表结构。

## 已知边界

- 不含前端页面、消息通知、附件上传（`evidence_links` 只存链接）。
- 不含跨组织的提案迁移、批量导入、导出。
- 审计表未做分区/归档；数据量增长后可按 `created_at` 月分区，属后续工单。
- 提案软删除仅支持运营后台直接置 `deleted_at`（`UPDATE`），本单未开放删除接口；
  应用角色也没有任何表的 `DELETE` 权限，硬删只能由属主/DBA 做。
- **正文修改不写审计事件**：工单把 `sop_proposal_event` 定义为"每次流转一条"
  （`from_status`/`to_status`），所以 `PATCH` 只更新正文、不追加事件，也没有正文版本
  快照。正因如此，`template_id` 离开 `draft` 后一律冻结——否则"审批范围属于哪个模板
  的负责人"会被一次无审计的 `PATCH` 改掉。正文版本留痕（谁在第几轮改了什么）属后续工单。
- **`sop_template_owner` 是 IAM 投影表**，只有 `id` / `org_id` / `template_id` /
  `actor_id` / `created_at`，不带 `site_id` / `created_by` / `updated_at` / `deleted_at`；
  它是 S2-IAM 数据范围的本地替身，接入真 IAM 后整表由 IAM 的模板负责人范围替代，
  不作为长期业务表维护。
