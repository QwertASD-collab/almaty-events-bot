from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from parser import Event, deduplicate_events, make_event_id
from storage import (
    is_duplicate_event,
    load_sent_events,
    prune_sent_events,
    record_sent_event,
    save_sent_events,
)

ALMATY_TZ = ZoneInfo("Asia/Almaty")


def _make_event(title: str, start: datetime, source: str = "luma") -> Event:
    return Event(
        id=make_event_id(title, start),
        title=title,
        start=start,
        end=start + timedelta(hours=2),
        location="Алматы, ул. Байзакова 280",
        description="IT митап в Алматы",
        participation="бесплатно",
        url="https://example.com/event",
        source=source,
        is_hybrid=False,
        priority="hot",
    )


def test_double_dedup_exact_and_fuzzy() -> None:
    now = datetime(2026, 12, 23, 12, 0, tzinfo=ALMATY_TZ)
    ev1 = _make_event("Almaty AI Hackathon 2026", now + timedelta(days=3), source="raem")
    ev2_exact = _make_event("Almaty AI Hackathon 2026", now + timedelta(days=3), source="astanahub")
    ev3_fuzzy = _make_event("AI Hackathon Almaty 2026!", now + timedelta(days=4), source="luma")
    ev4_other = _make_event("DevOps Meetup Astana & Almaty", now + timedelta(days=5), source="luma")

    # Within-batch dedup
    unique = deduplicate_events([ev1, ev2_exact, ev3_fuzzy, ev4_other], fuzzy_threshold=90)
    assert len(unique) == 2
    assert unique[0].title == "Almaty AI Hackathon 2026"
    assert unique[1].title == "DevOps Meetup Astana & Almaty"

    # Against sent_events.json store
    store = {"version": 1, "sent": {}}
    record_sent_event(store, ev1, now, tags=["ai", "hackathon"])
    assert is_duplicate_event(ev2_exact, store, fuzzy_threshold=90) is True
    assert is_duplicate_event(ev3_fuzzy, store, fuzzy_threshold=90) is True
    assert is_duplicate_event(ev4_other, store, fuzzy_threshold=90) is False


def test_prune_and_atomic_save(tmp_path: Path) -> None:
    now = datetime(2026, 12, 23, 12, 0, tzinfo=ALMATY_TZ)
    old_ev = _make_event("Old Meetup", now - timedelta(days=75))
    fresh_ev = _make_event("Fresh Meetup", now + timedelta(days=2))

    store = {"version": 1, "sent": {}}
    record_sent_event(store, old_ev, now - timedelta(days=75))
    record_sent_event(store, fresh_ev, now)

    removed = prune_sent_events(store, now, max_age_days=60)
    assert removed == 1
    assert old_ev.id not in store["sent"]
    assert fresh_ev.id in store["sent"]

    target = tmp_path / "sent_events.json"
    save_sent_events(target, store)
    reloaded = load_sent_events(target)
    assert reloaded["version"] == 1
    assert fresh_ev.id in reloaded["sent"]
    assert not (tmp_path / "sent_events.json.tmp").exists()
