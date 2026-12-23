from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from python_shared.contract import (
    Conflict,
    Forbidden,
    create_item,
    database_ready,
    enqueue_rebuild,
    get_item,
    principal_from_authorization,
    validate_item_payload,
)


class ItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    description: str | None = None


class RebuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


app = FastAPI(title="E-012 FastAPI reference adapter", version="0.168.4")


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request, _exc):
    return JSONResponse({"error": "invalid_request"}, status_code=400)


def _principal(authorization: str | None):
    principal = principal_from_authorization(authorization)
    if principal is None:
        raise HTTPException(status_code=401, detail={"error": "unauthorized"})
    return principal


@app.get("/healthz")
def health():
    try:
        ready = database_ready()
    except Exception:
        ready = False
    if not ready:
        raise HTTPException(status_code=503, detail={"error": "unavailable"})
    return {"status": "ok"}


@app.post("/v1/items", status_code=201)
def create_item_route(
    payload: ItemCreate,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    principal = _principal(authorization)
    try:
        item_payload = validate_item_payload(payload.model_dump())
        return create_item(
            principal,
            idempotency_key,
            item_payload["title"],
            item_payload["description"],
        )
    except ValueError:
        raise HTTPException(status_code=400, detail={"error": "invalid_request"})
    except Forbidden:
        raise HTTPException(status_code=403, detail={"error": "forbidden"})
    except Conflict:
        raise HTTPException(status_code=409, detail={"error": "idempotency_conflict"})


@app.get("/v1/items/{item_id}")
def get_item_route(item_id: str, authorization: str | None = Header(default=None)):
    principal = _principal(authorization)
    item = get_item(principal, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    return item


@app.post("/v1/items/{item_id}/rebuild", status_code=202)
def rebuild_route(
    item_id: str,
    _payload: RebuildRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    principal = _principal(authorization)
    try:
        job_id = enqueue_rebuild(principal, item_id, idempotency_key)
    except ValueError:
        raise HTTPException(status_code=400, detail={"error": "invalid_request"})
    except Forbidden:
        raise HTTPException(status_code=403, detail={"error": "forbidden"})
    except Conflict:
        raise HTTPException(status_code=409, detail={"error": "idempotency_conflict"})
    if job_id is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    return {"job_id": job_id, "status": "queued"}
