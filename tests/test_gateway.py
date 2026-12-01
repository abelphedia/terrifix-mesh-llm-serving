import json

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.app import GatewaySettings, create_app
from gateway.backends import create_backend


API_KEY = "test-gateway-key"


def make_client(handler, backend_name="vllm", modal_key="", modal_secret=""):
    settings = GatewaySettings(
        api_key=API_KEY,
        backend_name=backend_name,
        upstream_url="http://inference.test/v1",
        modal_proxy_key=modal_key,
        modal_proxy_secret=modal_secret,
    )
    transport = httpx.MockTransport(handler)
    app = create_app(settings=settings, transport=transport)
    return TestClient(app)


def auth():
    return {"Authorization": f"Bearer {API_KEY}"}


def test_health_is_available_without_auth_and_reports_backend():
    with make_client(lambda request: httpx.Response(500)) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "backend": "vllm"}


def test_model_list_requires_gateway_key_and_does_not_call_upstream_on_401():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"object": "list", "data": []})

    with make_client(handler) as client:
        response = client.get("/v1/models")
    assert response.status_code == 401
    assert calls == []


@pytest.mark.parametrize("backend_name", ["vllm", "sglang", "tensorrt_llm", "mock"])
def test_adapters_follow_same_models_and_chat_contract(backend_name):
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": [{"id": "mesh-small"}]})
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "model": "mesh-small",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "hello"}, "finish_reason": "stop"}],
            },
        )

    with make_client(handler, backend_name=backend_name) as client:
        models = client.get("/v1/models", headers=auth())
        completion = client.post(
            "/v1/chat/completions",
            headers=auth(),
            json={"model": "mesh-small", "messages": [{"role": "user", "content": "hello"}]},
        )

    assert models.status_code == 200
    assert models.json()["data"][0]["id"] == "mesh-small"
    assert completion.status_code == 200
    assert completion.json()["choices"][0]["message"]["content"] == "hello"
    assert seen == [("GET", "/v1/models"), ("POST", "/v1/chat/completions")]


def test_modal_proxy_headers_are_forwarded_without_exposing_gateway_key():
    observed = {}

    def handler(request):
        observed["modal_key"] = request.headers.get("Modal-Key")
        observed["modal_secret"] = request.headers.get("Modal-Secret")
        observed["authorization"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"object": "list", "data": []})

    with make_client(handler, modal_key="wk-test", modal_secret="ws-test") as client:
        response = client.get("/v1/models", headers=auth())

    assert response.status_code == 200
    assert observed == {
        "modal_key": "wk-test",
        "modal_secret": "ws-test",
        "authorization": None,
    }


def test_streaming_response_is_relayed_as_server_sent_events():
    expected = b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n\n'

    class EventStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield expected

        async def aclose(self):
            return None

    def handler(request):
        assert request.url.path == "/v1/chat/completions"
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=EventStream(),
        )

    with make_client(handler) as client:
        response = client.post(
            "/v1/chat/completions",
            headers=auth(),
            json={"model": "mesh-small", "messages": [{"role": "user", "content": "hello"}], "stream": True},
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.content == expected


def test_prometheus_metrics_include_routes_and_upstream_without_request_text():
    def handler(request):
        return httpx.Response(200, json={"object": "list", "data": []})

    with make_client(handler) as client:
        client.get("/health")
        client.get("/v1/models", headers=auth())
        metrics = client.get("/metrics").text

    http_samples = [line for line in metrics.splitlines() if line.startswith("gateway_http_requests_total{")]
    upstream_samples = [line for line in metrics.splitlines() if line.startswith("gateway_upstream_requests_total{")]
    assert any('route="/health"' in line and 'status="200"' in line and 'backend="vllm"' in line for line in http_samples)
    assert any('operation="models"' in line and 'status="200"' in line and 'backend="vllm"' in line for line in upstream_samples)
    assert "hello" not in metrics


def test_unknown_backend_name_fails_with_supported_choices():
    with pytest.raises(ValueError, match="Unsupported INFERENCE_BACKEND"):
        create_backend("not-an-engine", "http://inference.test/v1")





from benchmarks.benchmark_gateway import percentile, summary


def test_benchmark_percentile_interpolates():
    assert percentile([1.0, 3.0, 5.0], 0.5) == 3.0
    assert percentile([1.0, 3.0, 5.0], 0.95) == 4.8
    assert percentile([], 0.95) is None


def test_benchmark_summary_handles_empty_and_samples():
    assert summary([]) == {"count": 0, "mean": None, "p50": None, "p95": None, "p99": None}
    result = summary([1.0, 3.0, 5.0])
    assert result["count"] == 3
    assert result["mean"] == 3.0
    assert result["p50"] == 3.0




def test_lora_load_requires_gateway_auth():
    client = make_client(lambda request: httpx.Response(200, json={"ok": True}))

    response = client.post("/admin/lora/load", json={"name": "support-v1"})

    assert response.status_code == 401


def test_lora_load_uses_a_validated_adapter_path():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True})

    client = make_client(handler)
    response = client.post(
        "/admin/lora/load",
        headers=auth(),
        json={"name": "support-v1"},
    )

    assert response.status_code == 200
    assert requests[0].url.path.endswith("/load_lora_adapter")
    assert requests[0].read()
    assert json.loads(requests[0].content) == {
        "lora_name": "support-v1",
        "lora_path": "/model-cache/lora/support-v1",
    }

def test_lora_load_uses_a_validated_adapter_path():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True})

    with make_client(handler) as client:
        response = client.post(
            "/admin/lora/load",
            headers=auth(),
            json={"name": "support-v1"},
        )

    assert response.status_code == 200
    assert requests[0].url.path.endswith("/load_lora_adapter")
    assert json.loads(requests[0].content) == {
        "lora_name": "support-v1",
        "lora_path": "/model-cache/lora/support-v1",
    }
