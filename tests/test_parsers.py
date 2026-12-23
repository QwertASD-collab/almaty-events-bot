from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from config import load_config
from parser import (
    detect_priority,
    extract_participation,
    parse_astanahub_payload,
    parse_hackathon_kz_payload,
    parse_luma_payload,
    parse_raem_html,
    truncate_description,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ALMATY_TZ = ZoneInfo("Asia/Almaty")


def test_parse_luma_fixture_filters_almaty_and_tech() -> None:
    cfg = load_config()
    payload = json.loads((FIXTURES / "luma_almaty.json").read_text(encoding="utf-8"))
    now = datetime(2026, 12, 23, 12, 0, tzinfo=ALMATY_TZ)

    events = parse_luma_payload(payload, cfg, now)
    assert len(events) >= 1
    ev = events[0]
    assert ev.source == "luma"
    assert "алматы" in ev.location.lower()
    assert ev.start >= now
    assert ev.priority == "hot"
    assert ev.url.startswith("https://lu.ma/")


def test_parse_hackathon_kz_fixture_upcoming_almaty() -> None:
    cfg = load_config()
    payload = json.loads((FIXTURES / "hackathon_kz_api.json").read_text(encoding="utf-8"))
    now = datetime(2026, 12, 23, 12, 0, tzinfo=ALMATY_TZ)

    events = parse_hackathon_kz_payload(payload, cfg, now)
    assert len(events) >= 1
    for ev in events:
        assert ev.source == "hackathon_kz"
        assert "алматы" in ev.location.lower() or "almaty" in ev.location.lower()
        assert len(ev.description) <= 300


def test_parse_raem_fixture_html() -> None:
    cfg = load_config()
    html = (FIXTURES / "raem_events.html").read_text(encoding="utf-8")
    now = datetime(2026, 12, 23, 12, 0, tzinfo=ALMATY_TZ)

    events = parse_raem_html(html, cfg, now)
    assert len(events) >= 1
    assert any("VC Party Almaty" in e.title for e in events)
    for ev in events:
        assert ev.start >= now
        assert ev.source == "raem"


def test_parse_astanahub_fixture_strict_offline_almaty() -> None:
    cfg = load_config()
    payload = json.loads((FIXTURES / "astanahub_api.json").read_text(encoding="utf-8"))
    # Inject one synthetic upcoming offline Almaty event + one online Almaty event + one past event
    synthetic = {
        "results": list(payload.get("results") or [])
        + [
            {
                "id": 999001,
                "title": {"ru": "Almaty AI Startup Pitch Night"},
                "content": {"ru": "<p>Бесплатно для начинающих! Приходите на питч.</p>"},
                "datetime_start": "2026-12-28T19:00:00+05:00",
                "datetime_end": "2026-12-28T21:00:00+05:00",
                "event_format": "astanahub",
                "city": "Almaty",
                "address": "пр. Абая 52",
                "absolute_url": "https://astanahub.com/ru/event/almaty-ai-pitch/",
            },
            {
                "id": 999002,
                "title": {"ru": "Online Webinar Almaty"},
                "content": {"ru": "Онлайн вебинар"},
                "datetime_start": "2026-12-28T19:00:00+05:00",
                "event_format": "online",
                "city": "Almaty",
                "absolute_url": "https://astanahub.com/ru/event/online-webinar/",
            },
            {
                "id": 999003,
                "title": {"ru": "Past Event Almaty"},
                "content": {"ru": "Прошедшее событие"},
                "datetime_start": "2026-12-01T19:00:00+05:00",
                "event_format": "astanahub",
                "city": "Almaty",
                "absolute_url": "https://astanahub.com/ru/event/past-event/",
            },
        ]
    }
    now = datetime(2026, 12, 23, 12, 0, tzinfo=ALMATY_TZ)
    events = parse_astanahub_payload(synthetic, cfg, now)

    titles = [e.title for e in events]
    assert "Almaty AI Startup Pitch Night" in titles
    assert "Online Webinar Almaty" not in titles
    assert "Past Event Almaty" not in titles

    pitch = next(e for e in events if e.title == "Almaty AI Startup Pitch Night")
    assert pitch.priority == "hot"
    assert "бесплатно" in pitch.participation
    assert "для начинающих" in pitch.participation


def test_participation_priority_and_truncation() -> None:
    cfg = load_config()
    assert extract_participation("Вход 5000 тг, для начинающих") == "платно: 5000₸, для начинающих"
    assert extract_participation("Free entry for students") == "бесплатно"
    assert detect_priority("Pizza Pitch Almaty", "", cfg.hot_keywords) == "hot"
    assert detect_priority("Email marketing workshop", "", cfg.hot_keywords) == "normal"

    long_text = "Первое предложение. " * 30
    assert len(truncate_description(long_text, max_len=300)) <= 300
