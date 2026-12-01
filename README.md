# TerrifiX Mesh Gateway

A small OpenAI-compatible API gateway with a local mock inference service and a basic streaming chat page. The default setup runs on Docker Desktop from WSL and does not need a local GPU. Set the gateway's upstream URL to your Modal vLLM deployment when you want real model responses.

**Owner:** Abel Adamu Buba
## Implementation status

**Implemented by Abel Adamu Buba. Status recorded 1 December 2026.**

The local Docker Compose gateway and the Modal-hosted vLLM server are deployed and connected. The gateway runs on the WSL laptop; inference runs on Modal using the `Qwen/Qwen2.5-0.5B-Instruct` model served as `mesh-small`. This milestone adds gateway Prometheus instrumentation, a selectable inference adapter contract, automated contract tests, and a repeatable latency/throughput probe.

Verified so far:

- The chat page loads from `http://localhost:8080` and streams a response from the local mock service.
- The gateway's `GET /v1/models` route reaches the Modal server. Its response reports `owned_by: vllm` and `root: Qwen/Qwen2.5-0.5B-Instruct`, confirming that this request is no longer going to the mock.
- The Modal server's direct chat-completion endpoint was also exercised during deployment.
- The new automated suite passes: 14 tests cover gateway authentication, model listing, completion, streaming, Modal proxy headers, metrics, adapter contracts, and the protected LoRA load route using a mock transport.
- The benchmark utility is available, but no performance figures are claimed until it is run against a selected backend and workload.

To verify a chat completion through the local gateway all the way to Modal, run the final check below or send a prompt from the browser UI, which uses the same route.



## What is included

- `gateway/`: FastAPI gateway, Prometheus instrumentation, and selectable OpenAI-compatible backend adapters.
- `mock-inference/`: small mock service for local development. It returns a clearly labeled mock response; it does not load a language model.
- `web/`: simple chat page that streams responses from the gateway.
- `docker-compose.yml`: starts the gateway and mock service; Prometheus is included for local scraping.
- `docker-compose.cpu.yml`: optional CPU-only llama.cpp server for GGUF models.
- `prometheus/prometheus.yml`: scrapes gateway metrics every 15 seconds.
- `tests/`: automated gateway and adapter-contract tests.
- `benchmarks/benchmark_gateway.py`: concurrent latency and request-throughput probe.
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

For this local mock run, set `INFERENCE_BACKEND=mock`, `UPSTREAM_URL=http://mock-inference:8001/v1`, and leave `MODAL_PROXY_KEY` and `MODAL_PROXY_SECRET` blank. Set `GATEWAY_API_KEY` to a private value. Save in nano with `Ctrl+O`, Enter, then exit with `Ctrl+X`. Keep `.env` private; it is ignored by Git.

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
INFERENCE_BACKEND=vllm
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





## Appendix: Serving Work and Remaining Proposals

This appendix records the serving work and the remaining proposal items. The monitoring endpoint and backend adapter contract are implemented in the repository. The llama.cpp adapter and authenticated runtime LoRA controls are implemented locally. GPU LoRA lifecycle and live SGLang/TensorRT-LLM deployments still need validation.

### 1. vLLM monitoring

The gateway exposes Prometheus metrics at `/metrics`, and the Compose stack includes Prometheus scraping the gateway at 15-second intervals. The instrumentation records request totals and full response duration (including streamed responses), upstream request totals and time to response headers, status, route, and selected backend. It does not record prompts, completions, keys, or user identifiers. The current monitoring container scrapes gateway metrics; it does not yet scrape the separate Modal-hosted vLLM process. For vLLM 0.10.2, the next scrape target should include request counts and queue depth (`vllm:num_requests_running`, `vllm:num_requests_waiting`), GPU KV-cache use (`vllm:gpu_cache_usage_perc`), successful requests, prompt and generated tokens, queue time, end-to-end latency, time to first token, and time per output token. Collect host CPU, memory, GPU utilization, VRAM, restarts, and health checks alongside these metrics.

Alert on service unavailability, sustained request errors or queue growth, latency outside the agreed SLO, cache pressure, and GPU memory exhaustion. Keep prompt and response text, API keys, and personal data out of metrics and labels. Confirm metric names against the pinned vLLM image before deploying dashboards. See the [vLLM 0.10.2 metrics reference](https://docs.vllm.ai/en/v0.10.2/design/metrics.html).

### 2. Multiple inference backends

The gateway now has a shared adapter contract for model listing, chat completions, and streaming, with vLLM, SGLang, TensorRT-LLM, and mock adapter implementations for the common OpenAI-compatible endpoints. Select one adapter with `INFERENCE_BACKEND` and one upstream URL with `UPSTREAM_URL`. This is configuration-based selection, not per-request multi-engine routing. The automated contract tests use a mock HTTP transport; live SGLang and TensorRT-LLM instances still need integration testing. Only add routing rules after model, streaming, error, timeout, and tool-call behavior are verified across engines.

Run the same API contract and inference-quality checks against each adapter. Record backend and model version in operational telemetry, but do not log prompts or credentials. This separates API clients from serving-engine choices while keeping engine-specific behavior inside the adapters.

### 3. CPU-serving optimization

Treat CPU inference as a measured low-resource mode, not an assumed equivalent to GPU serving. Establish a quality and latency baseline, then benchmark a small model using a CPU runtime such as llama.cpp with a supported quantized model, or ONNX Runtime where the model is supported. Vary quantization, thread count, batching, context length, and concurrency.

For each configuration, measure task accuracy, time to first token, end-to-end latency, tokens per second, peak RAM, and CPU utilization. Use representative prompts and the same tool-call evaluation set as GPU tests. Choose an acceptable operating point with the customer, cap concurrency and context if needed, and document when requests should be queued or rejected. The llama.cpp adapter is implemented; this repository does not yet include a managed CPU model container or benchmark results.

### 4. Dynamic GPU LoRA serving

Use a trusted adapter registry and map authenticated tenants to approved adapter names. The gateway selects the adapter from that mapping; the caller and model do not provide arbitrary adapter paths. Keep adapter load and unload controls on a restricted administrative path, verify adapter provenance, and enforce limits for adapter count, rank, and GPU memory. Track load time, memory use, failures, and which approved adapter handled a request.

vLLM 0.10.2 documents runtime LoRA load and unload endpoints, but enabling runtime updates is security-sensitive. Restrict those endpoints to trusted administrators, test tenant isolation and adapter lifecycle under concurrency, and retain a rollback path. The Modal server now enables runtime LoRA and the gateway has authenticated load/unload routes. A live Modal GPU lifecycle test and tenant-to-adapter policy remain outstanding. See the [vLLM 0.10.2 LoRA serving documentation](https://docs.vllm.ai/en/v0.10.2/features/lora.html).

## Tests, metrics, and benchmark

Install the development dependencies in WSL and run the contract tests:

```bash
cd ~/terrifiX-mesh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The tests cover gateway authentication, model listing, non-streaming and SSE responses, Modal proxy headers, Prometheus output, and the shared contract for each registered adapter. The SGLang and TensorRT-LLM contract checks use a mock HTTP transport; they do not claim that those engines were deployed or tested live.

Start Prometheus with the Compose stack:

```bash
docker compose up --build -d
docker compose ps
```

Open <http://localhost:9090> and query `gateway_http_requests_total` or `gateway_upstream_request_duration_seconds_bucket`. The gateway also serves its raw metrics at <http://localhost:8080/metrics>. In this configuration Prometheus scrapes the gateway; Modal's protected vLLM `/metrics` endpoint is not yet included as a scrape target.

Run a small latency and throughput probe against the currently configured backend:

```bash
cd ~/terrifiX-mesh
export GATEWAY_API_KEY="$(sed -n 's/^GATEWAY_API_KEY=//p' .env)"
python benchmarks/benchmark_gateway.py --requests 30 --concurrency 4 --warmup 1
```

The script reports successful requests per second and p50/p95/p99 latency. Run the same request count, concurrency, model, prompt, and warmup when comparing backends. The result is a repeatable probe, not a capacity guarantee.




## Inference measurements

The benchmark uses streamed chat completions so it can report client-observed time to first token (TTFT), end-to-end latency, throughput, and approximate time per output token (TPOT). It separates warmup requests from the measured sample and records the configuration and each request in JSON.

```bash
cd ~/terrifiX-mesh
export GATEWAY_API_KEY="$(sed -n 's/^GATEWAY_API_KEY=//p' .env)"
.venv/bin/python benchmarks/benchmark_gateway.py \
  --url http://localhost:8080/v1/chat/completions \
  --requests 5 --concurrency 1 --warmup 1 \
  --output-tokens 64 --output benchmarks/results/modal-c1.json
```

Start with concurrency 1. Increase only in small steps after observing the service. The current Modal server is configured for one concurrent request, so larger client concurrency mostly measures waiting and should not be presented as parallel GPU throughput. The first successful request after scale-to-zero includes container/model startup; the script’s warmup request is not a cold-start sample. For a cold-start number, let the Modal container scale down, run one request, and record the wall time until the first streamed token. Use a separate JSON report for that run.

TTFT and latency include client-to-gateway and gateway-to-Modal network time. The stream does not include token IDs by default, so output length is whitespace-estimated; TPOT and output tokens per second are consequently estimates. Compare runs with the same prompt, requested output length, model and concurrency. Use vLLM’s server-side metrics for engine timings and do not treat a short smoke sample as capacity certification.

## Monitoring

Prometheus scrapes the gateway at `gateway:8000/metrics` on the Compose network. Gateway metrics include HTTP request counts and durations, upstream request counts and durations, and the configured backend label. The route and status labels help separate endpoint traffic and failures. The gateway histogram measures the full HTTP response lifetime for streaming calls.

The Modal vLLM process also exposes `/metrics` on its serving port. For the pinned `vllm/vllm-openai:v0.10.2` image, the versioned vLLM documentation lists `vllm:time_to_first_token_seconds`, `vllm:time_per_output_token_seconds`, `vllm:num_requests_running`, `vllm:num_requests_waiting`, `vllm:gpu_cache_usage_perc`, `vllm:prompt_tokens_total`, and `vllm:generation_tokens_total`. Monitor TTFT/TPOT histograms, running/waiting requests, KV cache pressure and token counters together. The TPOT metric is deprecated in v0.11 in favor of `vllm:inter_token_latency_seconds`; verify names whenever upgrading vLLM.

Prometheus in this Compose setup cannot scrape the Modal endpoint directly with the current configuration: the URL is remote, the Modal proxy token is a secret, and the gateway does not expose a protected metrics relay. Do not put a Modal token in Prometheus labels or a checked-in config. A production follow-up is a private scrape path or authenticated collector that obtains credentials from a secret store and forwards only the vLLM metrics response to Prometheus.

## Backend adapters

The gateway routes through a shared OpenAI-compatible adapter interface. The repository includes vLLM, SGLang, TensorRT-LLM, llama.cpp, and mock adapter classes. They share model-list, chat-completion, and streaming operations. Adapter selection is configured with `INFERENCE_BACKEND`; the gateway does not yet choose an engine per request or perform failover.

The vLLM/Modal path has been exercised. The SGLang and TensorRT-LLM classes use their OpenAI-compatible API surface, but those engines have not been run in this environment. Their compatibility and streaming behavior still need integration tests against live servers before describing them as validated deployments.




### CPU inference path

`LlamaCppAdapter` uses the same OpenAI-compatible interface, so the gateway can point at a llama.cpp server with `INFERENCE_BACKEND=llamacpp` and `UPSTREAM_URL=http://llama-cpp:8080/v1`. The gateway laptop has limited WSL memory and no CUDA GPU; this path is intended for a host with enough RAM for the selected GGUF model. Keep context length, CPU threads, and parallel slots modest, then benchmark time to first token, tokens per second, peak resident memory, and task quality for each quantization. The project does not claim CPU performance results. To run the optional local service, place a compatible GGUF file at `models/model.gguf` (or set `GGUF_MODEL` to its filename), then set these values in `.env`: `INFERENCE_BACKEND=llamacpp`, `UPSTREAM_URL=http://llama-cpp-cpu:8080/v1`, `LLAMA_THREADS=4`, `LLAMA_CONTEXT=2048`, and `LLAMA_PARALLEL=1`. Start the CPU server and gateway with:

```bash
cd ~/terrifiX-mesh
mkdir -p models
docker compose -f docker-compose.yml -f docker-compose.cpu.yml up --build -d gateway llama-cpp-cpu
```

The server is reachable from WSL at `http://localhost:8081`; the gateway remains at `http://localhost:8080`. Use a small quantized model and watch memory use closely. The 3.8 GiB WSL environment reported for this laptop may not have enough headroom for every model, especially while Docker Desktop and other containers are running. Do not run this CPU profile at the same time as other memory-heavy workloads on this machine.



### Dynamic LoRA on Modal vLLM

The Modal server is configured with runtime LoRA enabled and bounded by `--max-loras 4` and `--max-lora-rank 64`. The gateway exposes authenticated administrative endpoints `POST /admin/lora/load` and `POST /admin/lora/unload`, protected by the gateway bearer key. Adapter names are validated and translated to a path below `/model-cache/lora`; callers cannot provide arbitrary filesystem paths. Only trusted operators should use these controls.

First upload an approved LoRA directory from WSL to the existing Modal volume:

```bash
modal volume put terrifix-model-cache ./adapters/support-v1 /lora/support-v1
```

Load it through the gateway using the gateway key from `.env`:

```bash
export GATEWAY_API_KEY="$(sed -n 's/^GATEWAY_API_KEY=//p' .env)"
curl -sS -X POST http://localhost:8080/admin/lora/load \
  -H "Authorization: Bearer $GATEWAY_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"name":"support-v1"}'
```

After the load succeeds, send chat completions with `"model":"support-v1"`; vLLM exposes a loaded adapter under its LoRA name. To unload it, call `POST /admin/lora/unload` with the same `{"name":"support-v1"}` body and bearer key. The current gateway has no tenant-to-adapter authorization or adapter registry, so keep this administrative key private. The Modal deployment must be redeployed from `modal/vllm_server.py` before these controls work; the lifecycle has not yet been exercised on a live Modal GPU. 



## Remaining serving work

- **Monitoring:** Prometheus scrapes gateway request and upstream metrics. Modal vLLM metrics are not yet scraped because the endpoint is remote and protected by a Modal proxy token. Add a secured collector or private scrape path; do not put proxy credentials in Prometheus labels or a checked-in config. Watch request/error rates, queue depth, TTFT/TPOT, KV-cache use, token rates, GPU memory, and container restarts.
- **Multiple engines:** adapter classes are present, but validate SGLang and TensorRT-LLM against live deployments using the same auth, streaming, error, timeout, and model-alias tests. Per-request routing, health-based failover, and load balancing are not implemented.
- **CPU optimization:** llama.cpp can be selected through its adapter when a compatible server is available. Benchmark quantization, context, thread count, and concurrency on the target CPU; do not infer speed or quality from model size alone.
- **LoRA:** runtime load/unload controls and Modal server flags are implemented locally. Still needed: live Modal GPU lifecycle validation, trusted artifact provenance, tenant-to-adapter authorization, quotas, and operational rollback.

### Prometheus and benchmark commands

Prometheus scrapes the gateway at `gateway:8000/metrics`. Use <http://localhost:9090> to query `gateway_http_requests_total`, `gateway_http_request_duration_seconds`, and `gateway_upstream_request_duration_seconds`. The gateway metrics avoid prompt, response, and credential labels. They measure gateway-visible requests, not vLLM engine internals.

Run the automated checks inside the project virtual environment:

```bash
cd ~/terrifiX-mesh
source .venv/bin/activate
python -m pytest -q
```

Run the benchmark against the selected backend after the gateway is healthy:

```bash
export GATEWAY_API_KEY="$(sed -n 's/^GATEWAY_API_KEY=//p' .env)"
python benchmarks/benchmark_gateway.py \
  --url http://localhost:8080/v1/chat/completions \
  --requests 5 --concurrency 1 --warmup 1 \
  --output-tokens 64 --output benchmarks/results/serving-c1.json
```

The Modal function currently allows one concurrent sequence. A short run is a smoke benchmark, not a capacity estimate. Report cold starts separately from warm requests and compare engines with the same model, prompt, output length, and concurrency.
