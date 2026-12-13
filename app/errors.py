"""API error envelope.

Every failure is rendered as ``{"detail": {"code", "message", "details"}}`` so
the workbench and the mini-program can branch on a stable machine code instead
of parsing prose.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class ApiError(Exception):
    status_code = 500
    code = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.details = details or {}

    def to_body(self) -> dict[str, Any]:
        return {
            "detail": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }


class Unauthorized(ApiError):
    status_code = 401
    code = "actor_required"


class Forbidden(ApiError):
    status_code = 403
    code = "forbidden"


class NotFound(ApiError):
    status_code = 404
    code = "not_found"


class Conflict(ApiError):
    status_code = 409
    code = "conflict"


class Unprocessable(ApiError):
    status_code = 422
    code = "invalid_request"


def _loc_pointer(loc: tuple[Any, ...]) -> str:
    if not loc:
        return "/"
    return "/" + "/".join(str(part) for part in loc)


def install_error_handlers(app) -> None:
    @app.exception_handler(ApiError)
    async def _handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_body())

    @app.exception_handler(RequestValidationError)
    async def _handle_request_validation(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Framework-level 422s (bad path UUID, oversized note, unknown body key).

        FastAPI's default is ``{"detail": [ ... ]}``; the workbench and the
        mini-program branch on ``detail.code``, so these failures are rendered
        with the same envelope as the domain errors instead of leaking a second
        error shape.
        """
        errors = [
            {
                "pointer": _loc_pointer(tuple(error.get("loc") or ())),
                "message": error.get("msg", ""),
                "validator": error.get("type", ""),
            }
            for error in exc.errors()
        ]
        first = errors[0] if errors else {"pointer": "/", "message": "invalid request"}
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "code": "invalid_request",
                    "message": (
                        f"request failed validation at {first['pointer']}: "
                        f"{first['message']}"
                    ),
                    "details": {"errors": errors},
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_error(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        """Routing-level failures (404 unknown path, 405 wrong verb)."""
        code = {404: "not_found", 405: "method_not_allowed"}.get(
            exc.status_code, "http_error"
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": {"code": code, "message": str(exc.detail), "details": {}}
            },
        )
