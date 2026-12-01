"""FastAPI gateway with authentication, metrics, streaming, and protected LoRA controls."""
from __future__ import annotations

import hmac
import os
import re
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Callable, TypeVar

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, make_asgi_app

from gateway.backends import InferenceBackend, create_backend

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
LORA_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
T = TypeVar("T", bound=httpx.Response)


@dataclass(frozen=True)
class GatewaySettings:
    api_key: str = "local-dev-key-change-me"
    backend_name: str = "mock"
    upstream_url: str = "http://mock-inference:8001/v1"
    modal_proxy_key: str = ""
    modal_proxy_secret: str = ""
    timeout_seconds: float = 120.0
    lora_adapter_root: str = "/model-cache/lora"

    @classmethod
    def from_env(cls) -> "GatewaySettings":
        return cls(
            api_key=os.environ.get("GATEWAY_API_KEY", "local-dev-key-change-me"),
            backend_name=os.environ.get("INFERENCE_BACKEND", "mock").strip().lower(),
            upstream_url=os.environ.get("UPSTREAM_URL", "http://mock-inference:8001/v1").rstrip("/"),
            modal_proxy_key=os.environ.get("MODAL_PROXY_KEY", "").strip(),
            modal_proxy_secret=os.environ.get("MODAL_PROXY_SECRET", "").strip(),
            timeout_seconds=float(os.environ.get("UPSTREAM_TIMEOUT_SECONDS", "120")),
            lora_adapter_root=os.environ.get("LORA_ADAPTER_ROOT", "/model-cache/lora").rstrip("/"),
        )


def _auth_headers(settings: GatewaySettings) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if settings.modal_proxy_key and settings.modal_proxy_secret:
        headers["Modal-Key"] = settings.modal_proxy_key
        headers["Modal-Secret"] = settings.modal_proxy_secret
    return headers


def _check_api_key(authorization: str | None, expected: str) -> None:
    supplied = ""
    if authorization and authorization.startswith("Bearer "):
        supplied = authorization.removeprefix("Bearer ").strip()
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail={"error": "Invalid or missing API key"})


def create_app(settings: GatewaySettings | None = None, backend: InferenceBackend | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or GatewaySettings.from_env()
    backend = backend or create_backend(settings.backend_name, settings.upstream_url, _auth_headers(settings))
    registry = CollectorRegistry()
    request_count = Counter("gateway_http_requests_total", "Completed HTTP requests handled by the gateway.", ("method", "route", "status", "backend"), registry=registry)
    request_duration = Histogram("gateway_http_request_duration_seconds", "Time from request receipt through the final response body, including streams.", ("method", "route", "backend"), registry=registry)
    upstream_count = Counter("gateway_upstream_requests_total", "Requests sent from the gateway to an inference backend.", ("operation", "status", "backend"), registry=registry)
    upstream_duration = Histogram("gateway_upstream_request_duration_seconds", "Time until the inference backend returns response headers.", ("operation", "backend"), registry=registry)
    backend_info = Gauge("gateway_backend_configured", "Configured inference backend (one series per gateway process).", ("backend",), registry=registry)
    backend_info.labels(backend.name).set(1)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        timeout = httpx.Timeout(settings.timeout_seconds, connect=10.0)
        app.state.http_client = httpx.AsyncClient(timeout=timeout, transport=transport)
        app.state.backend = backend
        yield
        await app.state.http_client.aclose()

    app = FastAPI(title="TerrifiX Mesh Gateway", version="0.3.0", lifespan=lifespan)
    app.state.metrics = {"request_count": request_count, "request_duration": request_duration, "upstream_count": upstream_count, "upstream_duration": upstream_duration}

    class PrometheusRequestMiddleware:
        def __init__(self, downstream): self.downstream = downstream
        async def __call__(self, scope, receive, send):
            path = scope.get("path", "")
            if scope["type"] != "http" or path.startswith("/metrics"):
                await self.downstream(scope, receive, send); return
            started, status, recorded = time.perf_counter(), 500, False
            method = scope.get("method", "GET")
            route = {("GET", "/"): "/", ("GET", "/health"): "/health", ("GET", "/v1/models"): "/v1/models", ("POST", "/v1/chat/completions"): "/v1/chat/completions", ("POST", "/admin/lora/load"): "/admin/lora/load", ("POST", "/admin/lora/unload"): "/admin/lora/unload"}.get((method, path), "unmatched")
            def record():
                nonlocal recorded
                if not recorded:
                    recorded = True
                    request_count.labels(method, route, str(status), backend.name).inc()
                    request_duration.labels(method, route, backend.name).observe(time.perf_counter() - started)
            async def measured_send(message):
                nonlocal status
                if message["type"] == "http.response.start": status = message["status"]
                await send(message)
                if message["type"] == "http.response.body" and not message.get("more_body", False): record()
            try: await self.downstream(scope, receive, measured_send)
            except Exception: record(); raise

    app.add_middleware(PrometheusRequestMiddleware)
    app.mount("/metrics", make_asgi_app(registry=registry), name="metrics")

    async def measured_upstream(operation: str, call: Callable[[], T]) -> T:
        started = time.perf_counter()
        try: response = await call()
        except httpx.HTTPError:
            upstream_count.labels(operation, "error", backend.name).inc()
            upstream_duration.labels(operation, backend.name).observe(time.perf_counter() - started); raise
        upstream_count.labels(operation, str(response.status_code), backend.name).inc()
        upstream_duration.labels(operation, backend.name).observe(time.perf_counter() - started)
        return response

    def require_auth(authorization: str | None): _check_api_key(authorization, settings.api_key)
    async def json_response(response: httpx.Response):
        try: body = response.json()
        except ValueError as exc: raise HTTPException(status_code=502, detail="Backend returned invalid JSON") from exc
        return JSONResponse(content=body, status_code=response.status_code)

    @app.get("/")
    async def index(): return FileResponse(WEB_DIR / "index.html")

    @app.get("/health")
    async def health(): return {"status": "ok", "backend": backend.name}

    @app.get("/v1/models")
    async def models(authorization: str | None = Header(default=None)):
        require_auth(authorization)
        try: response = await measured_upstream("models", lambda: backend.list_models(app.state.http_client))
        except httpx.HTTPError as exc: raise HTTPException(status_code=502, detail="Inference backend unavailable") from exc
        return await json_response(response)

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request, authorization: str | None = Header(default=None)):
        require_auth(authorization)
        try: payload = await request.json()
        except ValueError as exc: raise HTTPException(status_code=400, detail="Request body must be JSON") from exc
        if not isinstance(payload, dict): raise HTTPException(status_code=400, detail="Expected a JSON object")
        if payload.get("stream") is True:
            try: response = await measured_upstream("chat_completions", lambda: backend.stream(app.state.http_client, payload))
            except httpx.HTTPError as exc: raise HTTPException(status_code=502, detail="Inference backend unavailable") from exc
            async def relay() -> AsyncIterator[bytes]:
                try:
                    async for chunk in response.aiter_raw(): yield chunk
                finally: await response.aclose()
            headers = {"Content-Type": response.headers.get("content-type", "text/event-stream")}
            for name in ("cache-control", "x-accel-buffering"):
                if name in response.headers: headers[name] = response.headers[name]
            return StreamingResponse(relay(), status_code=response.status_code, headers=headers)
        try: response = await measured_upstream("chat_completions", lambda: backend.complete(app.state.http_client, payload))
        except httpx.HTTPError as exc: raise HTTPException(status_code=502, detail="Inference backend unavailable") from exc
        return await json_response(response)

    async def manage_lora(request: Request, authorization: str | None, operation: str):
        require_auth(authorization)
        if not getattr(backend, "supports_lora", False): raise HTTPException(status_code=501, detail="Runtime LoRA management is available only with vLLM")
        try: payload = await request.json()
        except ValueError as exc: raise HTTPException(status_code=400, detail="Request body must be JSON") from exc
        name = payload.get("name") if isinstance(payload, dict) else None
        if not isinstance(name, str) or not LORA_NAME_RE.fullmatch(name) or ".." in name:
            raise HTTPException(status_code=400, detail="name must be a simple adapter identifier")
        try:
            if operation == "load": call = lambda: backend.load_lora(app.state.http_client, name, f"{settings.lora_adapter_root}/{name}")
            else: call = lambda: backend.unload_lora(app.state.http_client, name)
            response = await measured_upstream(f"lora_{operation}", call)
        except NotImplementedError as exc: raise HTTPException(status_code=501, detail=str(exc)) from exc
        except httpx.HTTPError as exc: raise HTTPException(status_code=502, detail="Inference backend unavailable") from exc
        return await json_response(response)

    @app.post("/admin/lora/load")
    async def load_lora(request: Request, authorization: str | None = Header(default=None)):
        return await manage_lora(request, authorization, "load")

    @app.post("/admin/lora/unload")
    async def unload_lora(request: Request, authorization: str | None = Header(default=None)):
        return await manage_lora(request, authorization, "unload")

    return app


app = create_app()
