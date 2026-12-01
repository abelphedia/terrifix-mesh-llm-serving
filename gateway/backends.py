"""Inference adapters sharing one OpenAI-compatible gateway contract."""
from __future__ import annotations
from typing import Any, Protocol
import httpx

class InferenceBackend(Protocol):
    name: str
    capabilities: frozenset[str]
    async def list_models(self, client: httpx.AsyncClient) -> httpx.Response: ...
    async def complete(self, client: httpx.AsyncClient, payload: dict[str, Any]) -> httpx.Response: ...
    async def stream(self, client: httpx.AsyncClient, payload: dict[str, Any]) -> httpx.Response: ...
    async def load_lora(self, client: httpx.AsyncClient, name: str, path: str) -> httpx.Response: ...
    async def unload_lora(self, client: httpx.AsyncClient, name: str) -> httpx.Response: ...

class OpenAICompatibleAdapter:
    """HTTP transport shared by OpenAI-compatible inference servers."""
    name = "openai-compatible"
    capabilities = frozenset({"models", "chat_completions", "streaming"})
    supports_lora = False
    def __init__(self, base_url: str, headers: dict[str, str] | None = None):
        self.base_url = base_url.rstrip("/")
        self.headers = {"Accept": "application/json", **(headers or {})}
    def endpoint(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"
    async def list_models(self, client: httpx.AsyncClient) -> httpx.Response:
        return await client.get(self.endpoint("models"), headers=self.headers)
    async def complete(self, client: httpx.AsyncClient, payload: dict[str, Any]) -> httpx.Response:
        return await client.post(self.endpoint("chat/completions"), headers=self.headers, json=payload)
    async def stream(self, client: httpx.AsyncClient, payload: dict[str, Any]) -> httpx.Response:
        request = client.build_request("POST", self.endpoint("chat/completions"), headers={**self.headers, "Accept": "text/event-stream"}, json=payload, timeout=httpx.Timeout(connect=10, read=None, write=30, pool=10))
        return await client.send(request, stream=True)
    async def load_lora(self, client: httpx.AsyncClient, name: str, path: str) -> httpx.Response:
        raise NotImplementedError("Runtime LoRA management is not supported by this backend")
    async def unload_lora(self, client: httpx.AsyncClient, name: str) -> httpx.Response:
        raise NotImplementedError("Runtime LoRA management is not supported by this backend")

class VLLMAdapter(OpenAICompatibleAdapter):
    name = "vllm"
    supports_lora = True
    capabilities = OpenAICompatibleAdapter.capabilities | frozenset({"runtime_lora"})
    async def load_lora(self, client: httpx.AsyncClient, name: str, path: str) -> httpx.Response:
        return await client.post(self.endpoint("load_lora_adapter"), headers=self.headers, json={"lora_name": name, "lora_path": path})
    async def unload_lora(self, client: httpx.AsyncClient, name: str) -> httpx.Response:
        return await client.post(self.endpoint("unload_lora_adapter"), headers=self.headers, json={"lora_name": name})

class SGLangAdapter(OpenAICompatibleAdapter): name = "sglang"
class TensorRTLLMAdapter(OpenAICompatibleAdapter): name = "tensorrt_llm"
class LlamaCppAdapter(OpenAICompatibleAdapter):
    name = "llamacpp"
    capabilities = OpenAICompatibleAdapter.capabilities | frozenset({"cpu_quantized_models"})
class MockAdapter(OpenAICompatibleAdapter): name = "mock"

_ADAPTERS: dict[str, type[OpenAICompatibleAdapter]] = {
    adapter.name: adapter for adapter in (VLLMAdapter, SGLangAdapter, TensorRTLLMAdapter, LlamaCppAdapter, MockAdapter)
}

def create_backend(name: str, base_url: str, headers: dict[str, str] | None = None) -> InferenceBackend:
    """Choose one configured engine adapter; this does not perform dynamic routing."""
    try: adapter = _ADAPTERS[name.lower()]
    except KeyError as exc:
        supported = ", ".join(sorted(_ADAPTERS))
        raise ValueError(f"Unsupported INFERENCE_BACKEND {name!r}; choose: {supported}") from exc
    return adapter(base_url, headers)

ADAPTER_NAMES = frozenset(_ADAPTERS)
