"""The single error shape of the API contract (docs/api.md, "Error envelope").

Every non-2xx response must look like::

    {"error": {"code": "VALIDATION", "message": "...", "details": [...]}}

`app/main.py` registers the exception handlers that use these helpers; routers
in later tasks raise `HTTPException` (or return `error_response`) and never
build this shape by hand.
"""

from typing import Any, Iterable

from fastapi.responses import JSONResponse

# Error codes from the contract table (docs/api.md). Only the ones this module
# needs today; later tasks add the endpoint-specific codes where they raise.
CODE_VALIDATION = "VALIDATION"
CODE_NOT_FOUND = "NOT_FOUND"
CODE_INTERNAL = "INTERNAL"

# Plain-language fallbacks so no handler ever leaks an exception repr.
MESSAGE_INVALID_BODY = "invalid request body"
MESSAGE_UNEXPECTED = "unexpected backend error; the details are in the server logs"


def error_body(
    code: str,
    message: str,
    details: Iterable[Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Build the contract envelope as a plain dict (usable in job payloads too)."""
    return {
        "error": {
            "code": code,
            "message": message,
            "details": list(details) if details is not None else [],
        }
    }


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: Iterable[Any] | None = None,
) -> JSONResponse:
    """Build the contract envelope as a JSON response with the given HTTP status."""
    return JSONResponse(
        status_code=status_code,
        content=error_body(code, message, details),
    )
