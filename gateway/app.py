import hmac
import json
import os
from pathlib import Path
from typing import AsyncIterator

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

app = FastAPI(title="TerrifiX Mesh Gateway", version="0.1.0")
WEB_DIR = Path(__file__).resolve().parent / "web"


def check_api_key(authorization: str | None) -> None:
    expected = os.environ.get("GATEWAY_API_KEY", "local-dev-key-change-me")
    supplied = ""
    if authorization and authorization.startswith("Bearer "):
        supplied = authorization.removeprefix("Bearer ").strip()
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail={"error": "Invalid or missing API key"})


def upstream_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    modal_key = os.environ.get("MODAL_PROXY_KEY", "").strip()
    modal_secret = os.environ.get("MODAL_PROXY_SECRET", "").strip()
    if modal_key and modal_secret:
        headers["Modal-Key"] = modal_key
        headers["Modal-Secret"] = modal_secret
    return headers


def upstream_url(path: str) -> str:
    base = os.environ.get("UPSTREAM_URL", "http://mock-inference:8001/v1").rstrip("/")
    return f"{base}/{path.lstrip('/')}"


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/v1/models")
async def models(authorization: str | None = Header(default=None)) -> JSONResponse:
    check_api_key(authorization)
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(upstream_url("models"), headers=upstream_headers())
    return JSONResponse(content=response.json(), status_code=response.status_code)


@app.post("/v1/chat/completions")
async def chat_completions(
    request: Request,
    authorization: str | None = Header(default=None),
):
    check_api_key(authorization)
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")

    if payload.get("stream") is True:
        client = httpx.AsyncClient(timeout=None)
        try:
            upstream_request = client.build_request(
                "POST", upstream_url("chat/completions"),
                headers=upstream_headers(), json=payload,
            )
            response = await client.send(upstream_request, stream=True)
        except Exception:
            await client.aclose()
            raise HTTPException(status_code=502, detail="Could not reach inference service")

        async def relay() -> AsyncIterator[bytes]:
            try:
                async for chunk in response.aiter_raw():
                    yield chunk
            finally:
                await response.aclose()
                await client.aclose()

        headers = {}
        for name in ("cache-control", "x-accel-buffering"):
            if name in response.headers:
                headers[name] = response.headers[name]
        return StreamingResponse(
            relay(), status_code=response.status_code,
            media_type=response.headers.get("content-type", "text/event-stream"),
            headers=headers,
        )

    async with httpx.AsyncClient(timeout=180) as client:
        try:
            response = await client.post(
                upstream_url("chat/completions"),
                headers=upstream_headers(), json=payload,
            )
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail="Could not reach inference service") from exc
    try:
        body = response.json()
    except json.JSONDecodeError:
        return JSONResponse({"error": "Inference service returned a non-JSON response"}, status_code=502)
    return JSONResponse(content=body, status_code=response.status_code)

