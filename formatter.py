from __future__ import annotations

import html
from datetime import timedelta
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from parser import Event

WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
MONTHS_GEN_RU = [
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]


def build_google_calendar_url(event: Event) -> str:
    start_utc = event.start.astimezone(ZoneInfo("UTC"))
    end_dt = event.end or (event.start + timedelta(hours=2))
    end_utc = end_dt.astimezone(ZoneInfo("UTC"))
    dates = f"{start_utc.strftime('%Y%m%dT%H%M%SZ')}/{end_utc.strftime('%Y%m%dT%H%M%SZ')}"
    params = {
        "action": "TEMPLATE",
        "text": event.title,
        "dates": dates,
        "details": f"{event.description}\n\nРегистрация: {event.url}".strip(),
        "location": event.location,
    }
    return "https://calendar.google.com/calendar/render?" + urlencode(params)


def build_2gis_url(location: str) -> str:
    return f"https://2gis.kz/almaty/search/{quote(location.strip())}"


def format_event_message(event: Event) -> tuple[str, dict[str, Any]]:
    """Return (html_text, inline_keyboard_reply_markup) for Telegram sendMessage."""
    icon = "🔥" if event.priority == "hot" else "📌"
    weekday = WEEKDAYS_RU[event.start.weekday()]
    month_name = MONTHS_GEN_RU[event.start.month]
    date_human = f"{event.start.day} {month_name} {event.start.year}, {event.start.strftime('%H:%M')}"

    title_esc = html.escape(event.title)
    loc_esc = html.escape(event.location or "Алматы")
    desc_esc = html.escape(event.description) if event.description else ""
    part_esc = html.escape(event.participation) if event.participation else ""
    src_esc = html.escape(event.source)

    lines = [
        f"{icon} <b>{title_esc}</b>",
        f"📅 {date_human} ({weekday}, Almaty)",
        f"📍 {loc_esc}" + (" (гибрид)" if event.is_hybrid else ""),
    ]
    if desc_esc:
        lines.append(f"📝 {desc_esc}")
    if part_esc:
        lines.append(f"💰 {part_esc}")
    lines.append(f"Источник: <code>{src_esc}</code>")

    buttons: list[dict[str, str]] = [
        {"text": "Зарегистрироваться", "url": event.url},
        {"text": "📅 В календарь", "url": build_google_calendar_url(event)},
    ]
    if event.location.strip():
        buttons.append({"text": "🗺 Карта", "url": build_2gis_url(event.location)})

    reply_markup: dict[str, Any] = {"inline_keyboard": [buttons]}
    return "\n".join(lines), reply_markup
