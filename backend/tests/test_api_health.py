"""Task 3.1: the FastAPI skeleton, the error envelope and `GET /health`.

The app itself has only `/health` so far; the envelope handlers are exercised
through a throwaway probe app built *in this test file* (with the same handler
functions), so the real route table stays exactly what `docs/api.md` documents.
"""

import os

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import config as cfg
from app.main import (
    app,
    http_exception_handler,
    request_validation_handler,
    unhandled_exception_handler,
)

client = TestClient(app)


# --- /health ----------------------------------------------------------------


def test_health_returns_status_version_and_workers() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"status", "sumo_version", "cpu_workers", "profile"}
    assert body["status"] == "ok"
    assert body["profile"] in {"field", "thorough"}
    assert isinstance(body["sumo_version"], str)
    assert "SUMO" in body["sumo_version"]

    expected_workers = max(1, min((os.cpu_count() or 1) - 1, cfg.MAX_WORKERS))
    assert body["cpu_workers"] == expected_workers


# --- Error envelope (probe app, not the real API) ---------------------------


class ProbeBody(BaseModel):
    count: int


def _build_probe_app() -> FastAPI:
    """A minimal app wired to the real handlers, with one route per behaviour."""
    probe = FastAPI()
    probe.add_exception_handler(RequestValidationError, request_validation_handler)
    probe.add_exception_handler(StarletteHTTPException, http_exception_handler)
    probe.add_exception_handler(Exception, unhandled_exception_handler)

    @probe.post("/probe/body")
    def probe_body(body: ProbeBody) -> dict:
        return {"count": body.count}

    @probe.get("/probe/http-400")
    def probe_http_400() -> None:
        raise HTTPException(status_code=400, detail="count must be >= 0")

    @probe.get("/probe/http-404")
    def probe_http_404() -> None:
        raise HTTPException(status_code=404, detail="project p_deadbeef not found")

    @probe.get("/probe/boom")
    def probe_boom() -> None:
        raise RuntimeError("secret internal detail that must never leak")

    return probe


def test_invalid_body_is_400_validation_envelope() -> None:
    probe_client = TestClient(_build_probe_app())

    response = probe_client.post("/probe/body", json={"count": "not-a-number"})

    # Never FastAPI's default 422 {"detail": [...]}.
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "VALIDATION"
    assert body["error"]["message"] == "invalid request body"
    assert isinstance(body["error"]["details"], list)
    assert body["error"]["details"], "details must name the offending location"
    assert any("body.count" in detail for detail in body["error"]["details"])
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}


def test_missing_body_is_400_validation_envelope() -> None:
    probe_client = TestClient(_build_probe_app())

    response = probe_client.post("/probe/body")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION"
    assert response.json()["error"]["details"]


def test_http_exception_keeps_status_and_uses_detail_as_message() -> None:
    probe_client = TestClient(_build_probe_app())

    response = probe_client.get("/probe/http-400")

    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "VALIDATION",
            "message": "count must be >= 0",
            "details": [],
        }
    }


def test_http_exception_404_is_not_found_code() -> None:
    probe_client = TestClient(_build_probe_app())

    response = probe_client.get("/probe/http-404")

    # 404 maps to NOT_FOUND; endpoint-specific codes (PRECONDITION,
    # JOB_RUNNING, SUMO_FAILED, ...) are raised via error_response.
    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "NOT_FOUND",
            "message": "project p_deadbeef not found",
            "details": [],
        }
    }


def test_unhandled_error_is_503_envelope_without_leaking_details() -> None:
    probe_client = TestClient(_build_probe_app(), raise_server_exceptions=False)

    response = probe_client.get("/probe/boom")

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "INTERNAL"
    assert body["error"]["details"] == []
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert "secret internal detail" not in response.text
    assert "RuntimeError" not in response.text
