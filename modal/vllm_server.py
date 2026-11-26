import json
import signal
import subprocess
import time
import urllib.error
import urllib.request

import modal


APP_NAME = "terrifix-vllm-cloud"
SERVER_NAME = "vllm"

MODEL_ID = "Qwen/Qwen2.5-0.5B-Instruct"
SERVED_MODEL_NAME = "mesh-small"

PORT = 8000
STARTUP_TIMEOUT_SECONDS = 1_200
READINESS_TIMEOUT_SECONDS = 1_100
READINESS_POLL_SECONDS = 5

VOLUME_NAME = "terrifix-model-cache"
MODEL_CACHE_DIR = "/model-cache"

app = modal.App(APP_NAME)

model_volume = modal.Volume.from_name(
    VOLUME_NAME,
    create_if_missing=True,
)

vllm_image = (
    modal.Image.from_registry(
        "vllm/vllm-openai:v0.10.2",
        add_python="3.12",
    )
    .entrypoint([])
    .env(
        {
            "HF_HOME": MODEL_CACHE_DIR,
            "HUGGINGFACE_HUB_CACHE": f"{MODEL_CACHE_DIR}/hub",
            "VLLM_ATTENTION_BACKEND": "XFORMERS",
            "VLLM_USE_FLASHINFER_SAMPLER": "0",
            "VLLM_USE_V1": "0",
        }
    )
)


def _get(url: str, timeout: int = 5):
    request = urllib.request.Request(url)
    return urllib.request.urlopen(request, timeout=timeout)


@app.server(
    name=SERVER_NAME,
    image=vllm_image,
    gpu="T4",
    volumes={MODEL_CACHE_DIR: model_volume},
    min_containers=1,
    max_containers=1,
    target_concurrency=1,
    max_concurrency=1,
    scaledown_window=60,
    startup_timeout=STARTUP_TIMEOUT_SECONDS,
    port=PORT,
    routing_region="us-east",
)
class VLLMServer:
    @modal.enter()
    def start(self):
        command = [
            "vllm",
            "serve",
            MODEL_ID,
            "--host",
            "0.0.0.0",
            "--port",
            str(PORT),
            "--served-model-name",
            SERVED_MODEL_NAME,
            "--download-dir",
            MODEL_CACHE_DIR,
            "--dtype",
            "half",
            "--max-model-len",
            "2048",
            "--max-num-seqs",
            "1",
            "--gpu-memory-utilization",
            "0.85",
        ]

        print("Starting vLLM:", " ".join(command), flush=True)
        self.process = subprocess.Popen(command)
        self._wait_until_ready()

    def _wait_until_ready(self):
        deadline = time.monotonic() + READINESS_TIMEOUT_SECONDS
        health_url = f"http://127.0.0.1:{PORT}/health"
        models_url = f"http://127.0.0.1:{PORT}/v1/models"

        while time.monotonic() < deadline:
            return_code = self.process.poll()
            if return_code is not None:
                raise RuntimeError(
                    f"vLLM exited during startup with code {return_code}. "
                    "Check the Modal app logs for the underlying error."
                )

            try:
                with _get(health_url) as response:
                    health_ok = response.status == 200

                if health_ok:
                    with _get(models_url) as response:
                        model_data = json.loads(response.read().decode("utf-8"))

                    model_ids = {
                        item.get("id")
                        for item in model_data.get("data", [])
                    }

                    if SERVED_MODEL_NAME in model_ids:
                        model_volume.commit()
                        print(
                            f"vLLM is ready and serving "
                            f"{SERVED_MODEL_NAME!r}; model cache committed.",
                            flush=True,
                        )
                        return

            except (
                urllib.error.URLError,
                TimeoutError,
                OSError,
                json.JSONDecodeError,
            ):
                pass

            time.sleep(READINESS_POLL_SECONDS)

        raise TimeoutError(
            f"vLLM did not become ready within "
            f"{READINESS_TIMEOUT_SECONDS} seconds."
        )

    @modal.exit()
    def stop(self):
        process = getattr(self, "process", None)
        if process is None or process.poll() is not None:
            return

        process.send_signal(signal.SIGTERM)

        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()