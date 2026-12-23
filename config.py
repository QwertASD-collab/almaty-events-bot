from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class HttpConfig:
    timeout_seconds: float = 15.0
    min_delay_per_domain_seconds: float = 1.0
    respect_robots_txt: bool = True


@dataclass(frozen=True)
class QuietHoursConfig:
    enabled: bool = False
    start: int = 23
    end: int = 8


@dataclass(frozen=True)
class AppConfig:
    timezone: ZoneInfo
    user_agent: str
    lookahead_days: int
    prune_after_days: int
    max_events_per_run: int
    fuzzy_dedup_threshold: int
    zero_events_alert_streak: int
    quiet_hours: QuietHoursConfig
    http: HttpConfig
    sources: dict[str, dict[str, Any]]
    hot_keywords: list[str]
    almaty_aliases: list[str]
    bot_token: str = ""
    admin_chat_id: str = ""
    dry_run: bool = False
    sent_events_path: Path = field(default_factory=lambda: BASE_DIR / "sent_events.json")
    state_path: Path = field(default_factory=lambda: BASE_DIR / "state.json")
    subscribers_path: Path = field(default_factory=lambda: BASE_DIR / "subscribers.json")
    summary_path: Path = field(default_factory=lambda: BASE_DIR / "run_summary.md")


def load_config(config_path: Path | None = None) -> AppConfig:
    """Load configuration from config.yaml and environment variables (.env)."""
    load_dotenv(BASE_DIR / ".env")
    path = config_path or (BASE_DIR / "config.yaml")
    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    qh_raw = raw.get("quiet_hours") or {}
    http_raw = raw.get("http") or {}

    dry_run_env = os.getenv("DRY_RUN", "0").strip().lower()
    dry_run = dry_run_env in {"1", "true", "yes", "on"}

    return AppConfig(
        timezone=ZoneInfo(str(raw.get("timezone", "Asia/Almaty"))),
        user_agent=str(
            raw.get(
                "user_agent",
                "almaty-events-bot/1.0 (+https://github.com/almaty-events-bot/almaty-events-bot)",
            )
        ),
        lookahead_days=int(raw.get("lookahead_days", 90)),
        prune_after_days=int(raw.get("prune_after_days", 60)),
        max_events_per_run=int(raw.get("max_events_per_run", 20)),
        fuzzy_dedup_threshold=int(raw.get("fuzzy_dedup_threshold", 90)),
        zero_events_alert_streak=int(raw.get("zero_events_alert_streak", 6)),
        quiet_hours=QuietHoursConfig(
            enabled=bool(qh_raw.get("enabled", False)),
            start=int(qh_raw.get("start", 23)),
            end=int(qh_raw.get("end", 8)),
        ),
        http=HttpConfig(
            timeout_seconds=float(http_raw.get("timeout_seconds", 15.0)),
            min_delay_per_domain_seconds=float(
                http_raw.get("min_delay_per_domain_seconds", 1.0)
            ),
            respect_robots_txt=bool(http_raw.get("respect_robots_txt", True)),
        ),
        sources=dict(raw.get("sources") or {}),
        hot_keywords=[str(k).lower() for k in (raw.get("hot_keywords") or [])],
        almaty_aliases=[str(a).lower() for a in (raw.get("almaty_aliases") or ["алматы", "almaty"])],
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        admin_chat_id=os.getenv("ADMIN_CHAT_ID", "").strip(),
        dry_run=dry_run,
    )
