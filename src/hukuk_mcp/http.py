"""Paylaşılan HTTP istemcisi: tarayıcı başlıkları, 429 bekleme, bağlantı yenileme."""

from __future__ import annotations

import asyncio
import logging
import ssl
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)

BROWSER_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
}


class RateLimitError(Exception):
    def __init__(self, retry_after: float, message: str = "Kaynak hız sınırına takıldı.") -> None:
        self.retry_after = retry_after
        super().__init__(f"{message} {retry_after:.1f} sn bekleyin.")


class TokenBucket:
    def __init__(self, refill_seconds: float = 3.5) -> None:
        self.refill_seconds = refill_seconds
        self._lock = asyncio.Lock()
        self._next = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            wait = self._next - now
            if wait > 0:
                await asyncio.sleep(wait)
            self._next = time.monotonic() + self.refill_seconds

    def penalize(self, seconds: float) -> None:
        self._next = max(self._next, time.monotonic() + seconds)


def legacy_tls_context() -> ssl.SSLContext:
    """EKAP gibi eski TLS şifreleri isteyen siteler için."""
    ctx = ssl.create_default_context()
    ctx.set_ciphers("DEFAULT:@SECLEVEL=1")
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


class HttpClient:
    def __init__(
        self,
        *,
        extra_headers: dict[str, str] | None = None,
        timeout: float = 60.0,
        verify: bool | ssl.SSLContext = True,
        legacy_tls: bool = False,
        bucket: TokenBucket | None = None,
    ) -> None:
        headers = {**BROWSER_HEADERS, **(extra_headers or {})}
        self._client = httpx.AsyncClient(
            headers=headers,
            timeout=timeout,
            verify=legacy_tls_context() if legacy_tls else verify,
            follow_redirects=True,
        )
        self.bucket = bucket or TokenBucket()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        await self.bucket.acquire()
        try:
            response = await self._client.post(url, json=payload, params=params)
        except RateLimitError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("POST %s: %s", url, exc)
            return _error_envelope(str(exc))
        if response.status_code == 429:
            retry = _retry_after(response)
            self.bucket.penalize(retry)
            if retry <= 5.0:
                await asyncio.sleep(retry)
                await self.bucket.acquire()
                try:
                    response = await self._client.post(url, json=payload, params=params)
                except httpx.HTTPError as exc:
                    logger.warning("POST retry %s: %s", url, exc)
                    return _error_envelope(str(exc))
            else:
                raise RateLimitError(retry)
        return self._parse(response, url)

    async def get_json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        await self.bucket.acquire()
        try:
            response = await self._client.get(url, params=params)
        except RateLimitError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("GET %s: %s", url, exc)
            return _error_envelope(str(exc))
        return self._parse(response, url)

    def _html_headers(self) -> dict[str, str]:
        # HeadersKeys küçük harf; "Accept" eklemek ikinci Accept üretir (WAF 418).
        headers = {
            k: v
            for k, v in self._client.headers.items()
            if k.lower() not in {"content-type", "accept"}
        }
        headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        return headers

    async def get_html(self, url: str, params: dict[str, Any] | None = None) -> tuple[int, str]:
        await self.bucket.acquire()
        try:
            response = await self._client.get(url, params=params, headers=self._html_headers())
        except httpx.HTTPError as exc:
            logger.warning("GET HTML %s: %s", url, exc)
            return 0, str(exc)
        if response.status_code == 429:
            retry = _retry_after(response)
            self.bucket.penalize(retry)
            raise RateLimitError(retry)
        return response.status_code, response.text

    async def post_form(self, url: str, data: dict[str, Any] | list[tuple[str, str]]) -> tuple[int, str]:
        await self.bucket.acquire()
        headers = self._html_headers()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            response = await self._client.post(url, data=data, headers=headers)
        except httpx.HTTPError as exc:
            logger.warning("POST form %s: %s", url, exc)
            return 0, str(exc)
        if response.status_code == 429:
            retry = _retry_after(response)
            self.bucket.penalize(retry)
            raise RateLimitError(retry)
        return response.status_code, response.text

    async def get_bytes(self, url: str) -> bytes:
        await self.bucket.acquire()
        try:
            response = await self._client.get(url, headers=self._html_headers())
        except httpx.HTTPError as exc:
            logger.warning("GET bytes %s: %s", url, exc)
            return b""
        if response.status_code == 429:
            retry = _retry_after(response)
            self.bucket.penalize(retry)
            raise RateLimitError(retry)
        try:
            response.raise_for_status()
        except httpx.HTTPError:
            return b""
        return response.content

    def _parse(self, response: httpx.Response, url: str) -> dict[str, Any]:
        if response.status_code == 429:
            retry = _retry_after(response)
            self.bucket.penalize(retry)
            raise RateLimitError(retry)
        try:
            response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("HTTP %s %s: %s", response.status_code, url, exc)
            return _error_envelope(str(exc))
        try:
            data = response.json()
        except Exception as exc:
            logger.error("JSON çözülemedi (%s): %s", url, exc)
            return _error_envelope(f"JSON çözülemedi: {exc}")
        if not isinstance(data, dict):
            return {"data": data}
        return data


def _retry_after(response: httpx.Response) -> float:
    raw = response.headers.get("Retry-After", "")
    try:
        return max(1.0, min(float(raw), 60.0))
    except (TypeError, ValueError):
        return 30.0


def _error_envelope(message: str) -> dict[str, Any]:
    return {
        "data": None,
        "metadata": {
            "FMTY": "ERROR",
            "FMTE": message,
            "FMU": message,
        },
    }
