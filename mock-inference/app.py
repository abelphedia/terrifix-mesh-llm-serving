import asyncio
import json
import time
import uuid

from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

app = FastAPI(title="Mock OpenAI Inference Service")
MODEL = "mesh-small"


class ChatRequest(BaseModel):
    model: str = MODEL
    messages: list[dict]
    stream: bool = False
    max_tokens: int | None = 128


@app.get("/health")
async def health():
    return {"status": "ok", "service": "mock-inference"}


@app.get("/v1/models")
async def models():
    return {"object": "list", "data": [{"id": MODEL, "object": "model", "created": int(time.time()), "owned_by": "local-mock"}]}


def make_reply(messages: list[dict]) -> str:
    last_user = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
    if isinstance(last_user, list):
        last_user = " ".join(str(part.get("text", "")) for part in last_user if isinstance(part, dict))
    return f"This is a mock response from the local inference service. I received: {str(last_user)[:400]}"


@app.post("/v1/chat/completions")
async def chat_completions(body: ChatRequest):
    reply = make_reply(body.messages)
    completion_id = f"chatcmpl-{uuid.uuid4()}"
    created = int(time.time())

    if body.stream:
        async def events():
            role_chunk = {"id": completion_id, "object": "chat.completion.chunk", "created": created, "model": MODEL, "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]}
            yield f"data: {json.dumps(role_chunk)}\n\n"
            words = reply.split(" ")
            for index, word in enumerate(words):
                piece = word if index == 0 else " " + word
                chunk = {"id": completion_id, "object": "chat.completion.chunk", "created": created, "model": MODEL, "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]}
                yield f"data: {json.dumps(chunk)}\n\n"
                await asyncio.sleep(0.04)
            final = {"id": completion_id, "object": "chat.completion.chunk", "created": created, "model": MODEL, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
            yield f"data: {json.dumps(final)}\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": created,
        "model": MODEL,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }
