"""Application factory."""

from __future__ import annotations

from fastapi import FastAPI

from .errors import ApiError, install_error_handlers
from .routers import proposals

DESCRIPTION = """
改进提案登记与评审状态流转（S6-SOPR-013）。

* 业务字段按 S6-SOPR-012 的 JSON Schema 校验，不通过返回 422。
* 状态机：draft → submitted → in_review → accepted / rejected / needs_revision；
  needs_revision 可重新 submitted；accepted → scheduled → released；
  draft 与 submitted 可 withdrawn。
* 退回修改的 action 为 `needs_revision`（SOP 负责人）；`request_revision` 保留为
  兼容别名，归一为 `needs_revision`，不增加边。
* 非法流转 409，越权 403，每次流转写一条 `sop_proposal_event` 审计事件。
* 身份来自 S2-IAM 接口桩：`X-Actor-Id` / `X-Actor-Roles` / `X-Org-Id` / `X-Site-Id`。
""".strip()


def create_app() -> FastAPI:
    app = FastAPI(
        title="会员空间平台 · SOP 改进提案登记与评审",
        version="1.0.0",
        description=DESCRIPTION,
        docs_url="/docs",
        openapi_url="/openapi.json",
    )
    install_error_handlers(app)
    app.include_router(proposals.router)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
