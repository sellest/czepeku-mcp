"""Bounded, paced access to public HTML and preview images."""
from __future__ import annotations

import asyncio
import urllib.error
import urllib.request


class Fetcher:
    def __init__(self, interval: float = 0.25):
        self.interval = interval
        self._pacing = asyncio.Lock()
        self._next = 0.0
        self._slots = asyncio.Semaphore(4)

    async def _pace(self):
        async with self._pacing:
            loop = asyncio.get_running_loop()
            await asyncio.sleep(max(0, self._next - loop.time()))
            self._next = loop.time() + self.interval

    @staticmethod
    def _request(url: str, max_bytes: int) -> tuple[bytes, str]:
        request = urllib.request.Request(url, headers={
            "User-Agent": "czepeku-mcp/0.1 (public catalog and previews)",
            "Referer": "https://www.czepeku.com/",
        })
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise ValueError(f"Response exceeds {max_bytes} bytes")
            return body, response.headers.get_content_type()

    async def fetch(self, url: str, max_bytes: int = 16_000_000) -> tuple[bytes, str]:
        async with self._slots:
            for attempt in range(3):
                await self._pace()
                try:
                    return await asyncio.to_thread(self._request, url, max_bytes)
                except urllib.error.HTTPError as exc:
                    if exc.code not in {429, 500, 502, 503, 504} or attempt == 2:
                        raise
                    retry_after = exc.headers.get("Retry-After", "")
                    delay = min(float(retry_after), 30) if retry_after.isdigit() else 2 ** attempt
                except (urllib.error.URLError, TimeoutError):
                    if attempt == 2:
                        raise
                    delay = 2 ** attempt
                await asyncio.sleep(delay)
        raise RuntimeError("Unreachable")

    async def html(self, url: str) -> str:
        data, content_type = await self.fetch(url)
        if content_type != "text/html":
            raise ValueError(f"Expected HTML from {url}, received {content_type}")
        return data.decode("utf-8")
