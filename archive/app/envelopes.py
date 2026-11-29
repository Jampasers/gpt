from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse


def success(data: Any, request_id: str, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"success": True, "data": data, "meta": {"request_id": request_id, **(meta or {})}}


def error(code: str, message: str, request_id: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "success": False,
            "error": {"code": code, "message": message},
            "meta": {"request_id": request_id},
        },
    )
