"""Network checks for the app: latency to the model endpoints and an internet speed test."""

from __future__ import annotations

import statistics
import time

import httpx

ENDPOINTS = {
    "Gemini": "https://generativelanguage.googleapis.com/",
    "OpenAI": "https://api.openai.com/v1/models",
    "Ollama (local)": "http://127.0.0.1:11434/api/version",
}
DOWN_URL = "https://speed.cloudflare.com/__down?bytes={n}"
UP_URL = "https://speed.cloudflare.com/__up"


async def latency(url: str, tries: int = 3) -> float | None:
    """Median round trip of a small HTTP request on a warm connection, in milliseconds."""
    times = []
    async with httpx.AsyncClient(timeout=5, follow_redirects=False) as c:
        try:
            await c.get(url)  # warm up DNS + TLS
        except httpx.HTTPError:
            return None
        for _ in range(tries):
            t = time.perf_counter()
            try:
                await c.get(url)
            except httpx.HTTPError:
                continue
            times.append((time.perf_counter() - t) * 1000)
    return statistics.median(times) if times else None


async def speed_test(down_bytes: int = 25_000_000, up_bytes: int = 5_000_000) -> dict:
    """Download and upload throughput in Mbit/s, via Cloudflare's speed test endpoints."""
    out: dict = {}
    async with httpx.AsyncClient(timeout=60) as c:
        t = time.perf_counter()
        n = 0
        async with c.stream("GET", DOWN_URL.format(n=down_bytes)) as r:
            async for chunk in r.aiter_bytes():
                n += len(chunk)
        out["down_mbps"] = n * 8 / (time.perf_counter() - t) / 1e6
        t = time.perf_counter()
        await c.post(UP_URL, content=b"\0" * up_bytes)
        out["up_mbps"] = up_bytes * 8 / (time.perf_counter() - t) / 1e6
    return out
