# TerrifiX Mesh Gateway

A small OpenAI-compatible API gateway with a local mock inference service and a basic streaming chat page. The default setup runs on Docker Desktop from WSL and does not need a local GPU. Set the gateway's upstream URL to your Modal vLLM deployment when you want real model responses.

**Owner:** Abel Adamu Buba
## Implementation status

**Implemented by Abel Adamu Buba. Status recorded 26 November 2026.**

The local Docker Compose gateway and the Modal-hosted vLLM server are deployed and connected. The gateway runs on the WSL laptop; inference runs on Modal using the `Qwen/Qwen2.5-0.5B-Instruct` model served as `mesh-small`.

Verified so far:

- The chat page loads from `http://localhost:8080` and streams a response from the local mock service.
- The gateway's `GET /v1/models` route reaches the Modal server. Its response reports `owned_by: vllm` and `root: Qwen/Qwen2.5-0.5B-Instruct`, confirming that this request is no longer going to the mock.
- The Modal server's direct chat-completion endpoint was also exercised during deployment.

To verify a chat completion through the local gateway all the way to Modal, run the final check below or send a prompt from the browser UI, which uses the same route.


## What is included

- `gateway/`: FastAPI gateway with bearer-key authentication and OpenAI-compatible routes.
- `mock-inference/`: small mock service for local development. It returns a clearly labeled mock response; it does not load a language model.
- `web/`: simple chat page that streams responses from the gateway.
- `docker-compose.yml`: starts the gateway and mock service together.
- `modal/vllm_server.py`: Modal deployment for the real vLLM service.

The request path is Browser or API client -> FastAPI gateway -> configured upstream. The upstream can be the local mock service for development or Modal vLLM for real inference. The currently verified configuration points to Modal.

## Requirements

- WSL 2 with Ubuntu
- Docker Desktop running with WSL integration enabled for Ubuntu
- The `docker compose` command available inside WSL

The gateway itself uses CPU and little memory. The mock is suitable for checking request handling and streaming on this laptop. Real model inference happens on Modal when configured.

## Run locally with the mock

In your WSL Ubuntu terminal, paste:

```bash
cd ~/terrifiX-mesh
if [ ! -f .env ]; then cp .env.example .env; fi
nano .env
```

For this local mock run, set `UPSTREAM_URL=http://mock-inference:8001/v1` and leave `MODAL_PROXY_KEY` and `MODAL_PROXY_SECRET` blank. Set `GATEWAY_API_KEY` to a private value. Save in nano with `Ctrl+O`, Enter, then exit with `Ctrl+X`. Keep `.env` private; it is ignored by Git.

Start both containers:

```bash
docker compose up --build -d
docker compose ps
```

Open the chat page at <http://localhost:8080>. Enter the same `GATEWAY_API_KEY` value you put in `.env`, type a message, and click **Send**. The response identifies itself as a mock response.

Check the API from WSL. Replace the key below with the value in your `.env`:

```bash
curl -s http://localhost:8080/health
curl -s http://localhost:8080/v1/models \
  -H 'Authorization: Bearer REPLACE_WITH_YOUR_GATEWAY_API_KEY'
```

Try a completion:

```bash
curl -s http://localhost:8080/v1/chat/completions \
  -H 'Authorization: Bearer REPLACE_WITH_YOUR_GATEWAY_API_KEY' \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "mesh-small",
    "messages": [{"role": "user", "content": "Say hello in one sentence."}],
    "max_tokens": 64
  }'
```

Try streaming:

```bash
curl -N http://localhost:8080/v1/chat/completions \
  -H 'Authorization: Bearer REPLACE_WITH_YOUR_GATEWAY_API_KEY' \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "mesh-small",
    "messages": [{"role": "user", "content": "Explain what this demo does."}],
    "max_tokens": 64,
    "stream": true
  }'
```

Stop the local services with:

```bash
docker compose down
```

## Use the Modal vLLM endpoint

The gateway can forward requests to your deployed vLLM server. Create a fresh Modal proxy token and use its key and secret. Do not reuse credentials that have been pasted into chat, terminal transcripts, or a tracked file. If any real token was exposed, revoke it and create a replacement before continuing.

Edit `.env`:

```bash
cd ~/terrifiX-mesh
nano .env
```

Set the following values. Keep your own gateway key from the local setup. Put the Modal proxy token's key and secret into the two Modal fields; do not include `Bearer` in either value.

```dotenv
UPSTREAM_URL=https://abelphedia--terrifix-vllm-cloud-vllm.us-east.modal.direct/v1
MODAL_PROXY_KEY=YOUR_NEW_MODAL_PROXY_KEY
MODAL_PROXY_SECRET=YOUR_NEW_MODAL_PROXY_SECRET
```

Save, then recreate the gateway container so it reads the new environment:

```bash
docker compose up -d --force-recreate gateway
```

The local mock container can remain running; the gateway will send inference requests to Modal while `UPSTREAM_URL` points there. The browser still calls only `localhost:8080` and never receives the Modal credentials.

Check the configured model through the gateway:

```bash
GATEWAY_API_KEY="$(sed -n 's/^GATEWAY_API_KEY=//p' .env)"
curl -s http://localhost:8080/v1/models \
  -H "Authorization: Bearer $GATEWAY_API_KEY"
```

A response with `"owned_by":"vllm"` and `"root":"Qwen/Qwen2.5-0.5B-Instruct"` confirms the request reached the Modal vLLM server. A response with `"owned_by":"local-mock"` means the gateway is still configured to use the mock.

Send a real chat completion through the gateway:

```bash
curl -s http://localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "mesh-small",
    "messages": [{"role": "user", "content": "Say hello in one sentence."}],
    "max_tokens": 64
  }'
```

Expect a real vLLM response when the Modal app has a live container. The first request can take longer if Modal needs to start a container.

To return to the mock, change `.env` back to:

```dotenv
UPSTREAM_URL=http://mock-inference:8001/v1
MODAL_PROXY_KEY=
MODAL_PROXY_SECRET=
```

Then recreate the gateway again:

```bash
docker compose up -d --force-recreate gateway
```

## Troubleshooting

- **`docker: command not found` or cannot connect to daemon:** start Docker Desktop and enable its WSL integration for Ubuntu.
- **Gateway is unhealthy:** inspect logs with `docker compose logs --tail=100 gateway`.
- **Mock service is unhealthy:** inspect logs with `docker compose logs --tail=100 mock-inference`.
- **401 from the local gateway:** check that the request's bearer key exactly matches `GATEWAY_API_KEY` in `.env`.
- **Modal reports proxy authentication errors:** check the two Modal proxy fields, rotate any exposed token, and recreate the gateway container.
- **Modal says no upstream is available:** inspect the Modal app and function logs; the vLLM container must finish starting before the endpoint can serve requests.

## Security notes

- `.env` is excluded by `.gitignore`; do not commit it or paste its contents into an issue or chat.
- The gateway key protects `/v1/models` and `/v1/chat/completions`. `/health` is intentionally unauthenticated for local health checks.
- Compose binds the web/API port to `127.0.0.1`, so the demo is available from this machine only by default.
- The browser sends the gateway key to the local gateway. Modal proxy credentials remain in the gateway container's environment.
- The mock is for demonstrating and developing the gateway path; it is not a model and its output must not be presented as vLLM inference.





## Appendix: Proposed Serving Extensions

This appendix describes proposed work for the assessment. The current project demonstrates a FastAPI gateway, a local mock, and a Modal-hosted vLLM endpoint. The items below are design proposals; they are not implemented capabilities in this repository.

### 1. vLLM monitoring

Scrape vLLM's Prometheus-compatible `/metrics` endpoint with Prometheus and use Grafana for dashboards and alerts. For the current vLLM 0.10.2 image, track request counts and queue depth (`vllm:num_requests_running`, `vllm:num_requests_waiting`), GPU KV-cache use (`vllm:gpu_cache_usage_perc`), successful requests, prompt and generated tokens, queue time, end-to-end latency, time to first token, and time per output token. Collect host CPU, memory, GPU utilization, VRAM, restarts, and health checks alongside the vLLM metrics.

Alert on service unavailability, sustained request errors or queue growth, latency outside the agreed SLO, cache pressure, and GPU memory exhaustion. Keep prompt and response text, API keys, and personal data out of metrics and labels. Confirm metric names against the pinned vLLM image before deploying dashboards. See the [vLLM 0.10.2 metrics reference](https://docs.vllm.ai/en/v0.10.2/design/metrics.html).

### 2. Multiple inference backends

Keep the gateway's client-facing OpenAI-compatible API stable and add a backend adapter interface for model listing, chat completions, streaming, health, and supported capabilities. Implement separate adapters for vLLM, SGLang, and NVIDIA TensorRT-LLM. Select the backend through deployment configuration at first; only add routing rules after the team has agreed how model, streaming, errors, timeouts, and tool-call behavior should map across engines.

Run the same API contract and inference-quality checks against each adapter. Record backend and model version in operational telemetry, but do not log prompts or credentials. This separates API clients from serving-engine choices while keeping engine-specific behavior inside the adapters.

### 3. CPU-serving optimization

Treat CPU inference as a measured low-resource mode, not an assumed equivalent to GPU serving. Establish a quality and latency baseline, then benchmark a small model using a CPU runtime such as llama.cpp with a supported quantized model, or ONNX Runtime where the model is supported. Vary quantization, thread count, batching, context length, and concurrency.

For each configuration, measure task accuracy, time to first token, end-to-end latency, tokens per second, peak RAM, and CPU utilization. Use representative prompts and the same tool-call evaluation set as GPU tests. Choose an acceptable operating point with the customer, cap concurrency and context if needed, and document when requests should be queued or rejected. CPU serving is a proposed optimization path and has not been added to this project.

### 4. Dynamic GPU LoRA serving

Use a trusted adapter registry and map authenticated tenants to approved adapter names. The gateway selects the adapter from that mapping; the caller and model do not provide arbitrary adapter paths. Keep adapter load and unload controls on a restricted administrative path, verify adapter provenance, and enforce limits for adapter count, rank, and GPU memory. Track load time, memory use, failures, and which approved adapter handled a request.

vLLM 0.10.2 documents runtime LoRA load and unload endpoints, but enabling runtime updates is security-sensitive. Restrict those endpoints to trusted administrators, test tenant isolation and adapter lifecycle under concurrency, and retain a rollback path. Dynamic LoRA is a proposed capability and is not configured in the current Modal deployment. See the [vLLM 0.10.2 LoRA serving documentation](https://docs.vllm.ai/en/v0.10.2/features/lora.html).
