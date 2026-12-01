#!/usr/bin/env python3
"""Small streaming benchmark for an OpenAI-compatible chat gateway.

TTFT is measured client-side from request start to the first non-empty SSE
content delta. TPOT is approximated as (completion - TTFT) / (tokens - 1).
For GPU-side queueing and scheduler timings, use the vLLM /metrics endpoint.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx


def percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = (len(ordered) - 1) * quantile
    lower = math.floor(index)
    upper = math.ceil(index)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower)


def summary(values: list[float]) -> dict[str, float | None]:
    return {
        "count": len(values),
        "mean": round(statistics.fmean(values), 6) if values else None,
        "p50": round(percentile(values, 0.50), 6) if values else None,
        "p95": round(percentile(values, 0.95), 6) if values else None,
        "p99": round(percentile(values, 0.99), 6) if values else None,
    }


async def run_one(
    client: httpx.AsyncClient, url: str, key: str, model: str, prompt: str,
    output_tokens: int, timeout: float,
) -> dict[str, float | int | str | None]:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": output_tokens,
        "stream": True,
    }
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    started = time.perf_counter()
    first_token = None
    content_parts: list[str] = []
    status = None
    error = None
    try:
        async with client.stream("POST", url, json=payload, headers=headers, timeout=timeout) as response:
            status = response.status_code
            if status >= 400:
                error = (await response.aread()).decode("utf-8", errors="replace")[:500]
            else:
                async for line in response.aiter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    try:
                        event = json.loads(line[6:])
                        choices = event.get("choices", [])
                        delta = choices[0].get("delta", {}) if choices else {}
                        content = delta.get("content")
                        if isinstance(content, str) and content:
                            if first_token is None:
                                first_token = time.perf_counter() - started
                            content_parts.append(content)
                    except (json.JSONDecodeError, TypeError, IndexError):
                        continue
    except (httpx.HTTPError, TimeoutError) as exc:
        error = f"{type(exc).__name__}: {exc}"[:500]

    completed = time.perf_counter()
    latency = completed - started
    text = "".join(content_parts)
    # vLLM's text API stream does not expose token IDs; whitespace tokenization is
    # only an estimate. Use usage-inclusive stream_options when supported for exact counts.
    estimated_tokens = len(text.split())
    tpot = (latency - first_token) / (estimated_tokens - 1) if first_token is not None and estimated_tokens > 1 else None
    return {
        "status": status,
        "latency_seconds": latency,
        "ttft_seconds": first_token,
        "tpot_seconds_estimated": tpot,
        "estimated_output_tokens_whitespace": estimated_tokens,
        "output_tokens_per_second_estimated": estimated_tokens / latency if latency > 0 and estimated_tokens else 0.0,
        "error": error,
    }


async def main() -> int:
    parser = argparse.ArgumentParser(description="Measure streaming TTFT, latency, and approximate token rate.")
    parser.add_argument("--url", default=os.getenv("GATEWAY_URL", "http://127.0.0.1:8080/v1/chat/completions"))
    parser.add_argument("--model", default=os.getenv("MODEL_NAME", "mesh-small"))
    parser.add_argument("--requests", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--prompt", default="Explain in one paragraph how a reverse proxy protects an inference service.")
    parser.add_argument("--output-tokens", type=int, default=64)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--output", type=Path, help="Optional JSON file for the report.")
    args = parser.parse_args()
    key = os.getenv("GATEWAY_API_KEY", "")
    if not key:
        parser.error("Set GATEWAY_API_KEY in the environment.")
    if args.requests < 1 or args.concurrency < 1 or args.warmup < 0 or args.output_tokens < 1:
        parser.error("requests, concurrency and output-tokens must be positive; warmup cannot be negative.")

    limits = httpx.Limits(max_connections=args.concurrency, max_keepalive_connections=args.concurrency)
    async with httpx.AsyncClient(limits=limits) as client:
        # Warmup request is intentionally reported separately from measurements.
        warmup_results = [
            await run_one(client, args.url, key, args.model, args.prompt, args.output_tokens, args.timeout)
            for _ in range(args.warmup)
        ]
        semaphore = asyncio.Semaphore(args.concurrency)

        async def limited_request() -> dict[str, float | int | str | None]:
            async with semaphore:
                return await run_one(client, args.url, key, args.model, args.prompt, args.output_tokens, args.timeout)

        wall_start = time.perf_counter()
        results = await asyncio.gather(*(limited_request() for _ in range(args.requests)))
        wall_seconds = time.perf_counter() - wall_start

    successful = [r for r in results if r["error"] is None and isinstance(r["status"], int) and r["status"] < 400]
    latencies = [float(r["latency_seconds"]) for r in successful]
    ttfts = [float(r["ttft_seconds"]) for r in successful if r["ttft_seconds"] is not None]
    tpots = [float(r["tpot_seconds_estimated"]) for r in successful if r["tpot_seconds_estimated"] is not None]
    token_rates = [float(r["output_tokens_per_second_estimated"]) for r in successful]
    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "endpoint": args.url,
        "model": args.model,
        "measurement": "client-side streaming through gateway",
        "configuration": {"requests": args.requests, "concurrency": args.concurrency, "warmup_requests": args.warmup, "prompt_characters": len(args.prompt), "max_output_tokens": args.output_tokens, "timeout_seconds": args.timeout},
        "warmup": [{k: v for k, v in r.items() if k != "error"} | {"success": r["error"] is None and isinstance(r["status"], int) and r["status"] < 400} for r in warmup_results],
        "measured": {
            "attempted": len(results), "successful": len(successful), "failed": len(results) - len(successful),
            "wall_seconds": round(wall_seconds, 6),
            "successful_requests_per_second": round(len(successful) / wall_seconds, 6) if wall_seconds else 0.0,
            "end_to_end_latency_seconds": summary(latencies),
            "ttft_seconds": summary(ttfts),
            "tpot_seconds_estimated": summary(tpots),
            "output_tokens_per_second_estimated_mean": round(statistics.fmean(token_rates), 6) if token_rates else None,
        },
        "requests": results,
        "limitations": [
            "TTFT and latency are measured from the client through the gateway; they include network and proxy overhead.",
            "Completion token counts use whitespace splitting because streamed token IDs are not exposed; TPOT and output token rate are approximate.",
            "The Modal deployment is configured for one concurrent request; higher client concurrency measures queueing, not scalable parallel serving.",
            "A warmup request is not a cold-start measurement. For cold start, invoke after the Modal container has scaled to zero and record time until the first successful streamed response.",
        ],
    }
    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return 0 if report["measured"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
