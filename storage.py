from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dateutil import parser as date_parser
from rapidfuzz import fuzz

from parser import Event, normalize_title


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp_path, path)


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


# ---------------- SENT EVENTS ----------------
def load_sent_events(path: Path) -> dict[str, Any]:
    data = _read_json(path, {"version": 1, "sent": {}})
    if not isinstance(data, dict) or not isinstance(data.get("sent"), dict):
        return {"version": 1, "sent": {}}
    return data


def save_sent_events(path: Path, store: dict[str, Any]) -> None:
    _atomic_write_json(path, store)


def prune_sent_events(store: dict[str, Any], now: datetime, max_age_days: int = 60) -> int:
    """Remove sent events whose start/sent_at is older than max_age_days."""
    cutoff = now - timedelta(days=max_age_days)
    sent: dict[str, Any] = store.get("sent") or {}
    to_delete: list[str] = []

    for event_id, meta in sent.items():
        raw_dt = meta.get("start") or meta.get("sent_at")
        if not raw_dt:
            continue
        try:
            dt = date_parser.isoparse(str(raw_dt))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=now.tzinfo)
            if dt < cutoff:
                to_delete.append(event_id)
        except (ValueError, TypeError):
            continue

    for event_id in to_delete:
        del sent[event_id]
    return len(to_delete)


def is_duplicate_event(
    event: Event,
    store: dict[str, Any],
    fuzzy_threshold: int = 90,
) -> bool:
    """Double deduplication: exact event_id match OR rapidfuzz title match >= threshold."""
    sent: dict[str, Any] = store.get("sent") or {}
    if event.id in sent:
        return True

    target_norm = normalize_title(event.title)
    for meta in sent.values():
        existing_title = str(meta.get("title") or "")
        if not existing_title:
            continue
        score = fuzz.token_sort_ratio(target_norm, normalize_title(existing_title))
        if score >= fuzzy_threshold:
            return True
    return False


def record_sent_event(
    store: dict[str, Any],
    event: Event,
    now: datetime,
    tags: list[str] | None = None,
) -> None:
    sent: dict[str, Any] = store.setdefault("sent", {})
    sent[event.id] = {
        "title": event.title,
        "start": event.start.isoformat(),
        "source": event.source,
        "url": event.url,
        "sent_at": now.isoformat(),
        "tags": tags or [],
    }


def search_sent_events(
    store: dict[str, Any],
    query: str,
    now: datetime,
    days: int = 30,
) -> list[dict[str, Any]]:
    cutoff = now - timedelta(days=days)
    q = query.strip().lower()
    matches: list[dict[str, Any]] = []
    for meta in (store.get("sent") or {}).values():
        raw_dt = meta.get("sent_at") or meta.get("start")
        if raw_dt:
            try:
                dt = date_parser.isoparse(str(raw_dt))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=now.tzinfo)
                if dt < cutoff:
                    continue
            except (ValueError, TypeError):
                pass
        haystack = " ".join(
            [
                str(meta.get("title") or ""),
                str(meta.get("source") or ""),
                " ".join(meta.get("tags") or []),
            ]
        ).lower()
        if q in haystack:
            matches.append(meta)
    matches.sort(key=lambda x: str(x.get("start") or ""), reverse=True)
    return matches


def monthly_stats(store: dict[str, Any], now: datetime, days: int = 30) -> tuple[int, str]:
    cutoff = now - timedelta(days=days)
    total = 0
    tag_counts: dict[str, int] = {}
    for meta in (store.get("sent") or {}).values():
        raw_dt = meta.get("sent_at") or meta.get("start")
        if raw_dt:
            try:
                dt = date_parser.isoparse(str(raw_dt))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=now.tzinfo)
                if dt < cutoff:
                    continue
            except (ValueError, TypeError):
                pass
        total += 1
        for t in meta.get("tags") or []:
            key = str(t).upper() if len(str(t)) <= 2 else str(t)
            tag_counts[key] = tag_counts.get(key, 0) + 1
    top_tag = max(tag_counts, key=lambda k: tag_counts[k]) if tag_counts else "нет данных"
    return total, top_tag


# ---------------- STATE ----------------
def load_state(path: Path) -> dict[str, Any]:
    data = _read_json(path, {"next_update_offset": 0, "zero_streaks": {}})
    if not isinstance(data, dict):
        return {"next_update_offset": 0, "zero_streaks": {}}
    data.setdefault("next_update_offset", 0)
    data.setdefault("zero_streaks", {})
    return data


def save_state(path: Path, state: dict[str, Any]) -> None:
    _atomic_write_json(path, state)


# ---------------- SUBSCRIBERS ----------------
def load_subscribers(path: Path) -> dict[str, dict[str, Any]]:
    data = _read_json(path, {})
    return data if isinstance(data, dict) else {}


def save_subscribers(path: Path, subscribers: dict[str, dict[str, Any]]) -> None:
    _atomic_write_json(path, subscribers)


def is_muted(sub: dict[str, Any], now: datetime, tz: ZoneInfo) -> bool:
    muted_until = sub.get("muted_until")
    if not muted_until:
        return False
    try:
        dt = date_parser.parse(str(muted_until))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return now < dt
    except (ValueError, TypeError):
        return False
