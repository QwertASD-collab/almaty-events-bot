from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)


class TelegramClient:
    """Thin wrapper over Telegram Bot HTTP API (no polling)."""

    def __init__(self, bot_token: str, timeout: float = 15.0) -> None:
        self.bot_token = bot_token
        self.base_url = f"https://api.telegram.org/bot{bot_token}"
        self._client = httpx.Client(timeout=timeout)

    def close(self) -> None:
        self._client.close()

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=6),
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
        reraise=True,
    )
    def send_message(
        self,
        chat_id: str | int,
        text: str,
        parse_mode: str = "HTML",
        reply_markup: dict[str, Any] | None = None,
        disable_web_page_preview: bool = True,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": str(chat_id),
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": disable_web_page_preview,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        resp = self._client.post(f"{self.base_url}/sendMessage", json=payload)
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        if not data.get("ok"):
            logger.warning("Telegram sendMessage returned not ok: %s", data)
        return data

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=6),
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
        reraise=True,
    )
    def get_updates(self, offset: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        resp = self._client.get(
            f"{self.base_url}/getUpdates",
            params={"offset": offset, "limit": limit, "timeout": 0},
        )
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        if not data.get("ok"):
            return []
        result = data.get("result")
        return result if isinstance(result, list) else []

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=6),
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
        reraise=True,
    )
    def send_document(
        self,
        chat_id: str | int,
        file_path: Path,
        caption: str = "",
    ) -> dict[str, Any]:
        with file_path.open("rb") as fh:
            resp = self._client.post(
                f"{self.base_url}/sendDocument",
                data={"chat_id": str(chat_id), "caption": caption},
                files={"document": (file_path.name, fh)},
            )
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        return data
