from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from formatter import build_2gis_url, build_google_calendar_url, format_event_message
from parser import Event, make_event_id

ALMATY_TZ = ZoneInfo("Asia/Almaty")


def test_formatter_html_escaping_and_buttons() -> None:
    start = datetime(2026, 12, 26, 18, 0, tzinfo=ALMATY_TZ)
    ev = Event(
        id=make_event_id("AI & <Startup> Pitch", start),
        title="AI & <Startup> Pitch",
        start=start,
        end=datetime(2026, 12, 26, 20, 30, tzinfo=ALMATY_TZ),
        location='Алматы, "SmArt.Point" <Байзакова 280>',
        description="Встреча <b>фаундеров</b> & инженеров.",
        participation="бесплатно, для начинающих",
        url="https://lu.ma/test-event",
        source="luma",
        is_hybrid=False,
        priority="hot",
    )

    text, markup = format_event_message(ev)

    assert "🔥 <b>AI &amp; &lt;Startup&gt; Pitch</b>" in text
    assert "&lt;b&gt;фаундеров&lt;/b&gt; &amp; инженеров." in text
    assert "26 декабря 2026, 18:00 (Сб, Almaty)" in text
    assert "💰 бесплатно, для начинающих" in text
    assert "Источник: <code>luma</code>" in text

    buttons = markup["inline_keyboard"][0]
    assert len(buttons) == 3
    assert buttons[0]["url"] == "https://lu.ma/test-event"
    assert buttons[1]["url"].startswith("https://calendar.google.com/calendar/render?action=TEMPLATE")
    assert buttons[2]["url"].startswith("https://2gis.kz/almaty/search/")


def test_calendar_and_2gis_urls() -> None:
    start = datetime(2026, 12, 26, 18, 0, tzinfo=ALMATY_TZ)
    ev = Event(
        id="abc",
        title="Hackathon Almaty",
        start=start,
        end=None,
        location="Алматы, Кабанбай батыра 112",
        description="Test",
        participation="",
        url="https://example.com",
        source="raem",
        is_hybrid=True,
        priority="normal",
    )
    cal = build_google_calendar_url(ev)
    assert "20261226T130000Z%2F20261226T150000Z" in cal
    gis = build_2gis_url(ev.location)
    assert gis.startswith("https://2gis.kz/almaty/search/")
