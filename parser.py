from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup
from dateutil import parser as date_parser
from rapidfuzz import fuzz
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from config import AppConfig

logger = logging.getLogger(__name__)

RU_MONTHS: dict[str, int] = {
    "янв": 1,
    "январ": 1,
    "фев": 2,
    "феврал": 2,
    "мар": 3,
    "март": 3,
    "апр": 4,
    "апрел": 4,
    "май": 5,
    "мая": 5,
    "июн": 6,
    "июл": 7,
    "авг": 8,
    "август": 8,
    "сен": 9,
    "сентябр": 9,
    "окт": 10,
    "октябр": 10,
    "ноя": 11,
    "ноябр": 11,
    "дек": 12,
    "декабр": 12,
}

TECH_RELEVANCE_WORDS = (
    "it",
    "ai",
    "ии",
    "ml",
    "data",
    "tech",
    "dev",
    "code",
    "coding",
    "python",
    "startup",
    "стартап",
    "pitch",
    "питч",
    "hackathon",
    "хакатон",
    "meetup",
    "митап",
    "vc",
    "инвест",
    "founder",
    "фаундер",
    "бизнес",
    "разраб",
    "программ",
    "агент",
    "робот",
    "дрон",
    "fintech",
    "web3",
    "product",
    "продакт",
    "дизайн",
    "ux",
    "ui",
    "кибер",
    "cyber",
    "cloud",
    "devops",
    "нетворкинг",
    "networking",
    "demo",
    "демо",
    "конференц",
    "форум",
    "инновац",
)


@dataclass
class Event:
    id: str
    title: str
    start: datetime
    end: datetime | None
    location: str
    description: str
    participation: str
    url: str
    source: str
    is_hybrid: bool
    priority: str


@dataclass
class SourceResult:
    source: str
    events: list[Event]
    error: str | None = None


def normalize_title(title: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", title.lower(), flags=re.UNICODE)
    return re.sub(r"\s+", " ", cleaned).strip()


def make_event_id(title: str, start: datetime) -> str:
    raw = f"{normalize_title(title)}|{start.isoformat()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    if "<" in raw and ">" in raw:
        text = BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)
    else:
        text = raw
    return re.sub(r"\s+", " ", text).strip()


def truncate_description(text: str, max_len: int = 300) -> str:
    clean = strip_html(text)
    if not clean:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", clean)
    short = " ".join(sentences[:2]).strip()
    if len(short) <= max_len:
        return short
    return short[: max_len - 1].rstrip() + "…"


def extract_participation(text: str, is_free_hint: bool | None = None) -> str:
    notes: list[str] = []
    low = text.lower()

    price_match = re.search(
        r"(\d[\d\s]{1,9})\s*(?:тенге|₸|kzt|тг\.?)",
        low,
        flags=re.IGNORECASE,
    )
    if price_match:
        amount = re.sub(r"\s+", "", price_match.group(1))
        notes.append(f"платно: {amount}₸")
    elif is_free_hint is True or re.search(r"\b(бесплатно|бесплатный|free)\b", low):
        notes.append("бесплатно")
    elif is_free_hint is False:
        notes.append("платно")

    if re.search(r"(для начинающих|опыт не требуется|no experience|beginners?)", low):
        notes.append("для начинающих")

    return ", ".join(notes)


def detect_priority(title: str, description: str, hot_keywords: list[str]) -> str:
    haystack = f"{title} {description}".lower()
    for kw in hot_keywords:
        kw_clean = kw.strip().lower()
        if not kw_clean:
            continue
        if len(kw_clean) <= 3:
            if re.search(rf"(?<![\w]){re.escape(kw_clean)}(?![\w])", haystack, flags=re.UNICODE):
                return "hot"
        elif kw_clean in haystack:
            return "hot"
    return "normal"


def extract_tags(event: Event, hot_keywords: list[str]) -> list[str]:
    haystack = f"{event.title} {event.description}".lower()
    tags: set[str] = set()
    for kw in hot_keywords:
        kw_clean = kw.strip().lower()
        if not kw_clean:
            continue
        if len(kw_clean) <= 3:
            if re.search(rf"(?<![\w]){re.escape(kw_clean)}(?![\w])", haystack, flags=re.UNICODE):
                tags.add(kw_clean)
        elif kw_clean in haystack:
            tags.add(kw_clean)
    if "ai" in tags or "ии" in tags:
        tags.update({"ai", "ии"})
    if "hackathon" in tags or "хакатон" in tags:
        tags.update({"hackathon", "хакатон"})
    if "startup" in tags or "стартап" in tags:
        tags.update({"startup", "стартап"})
    if "pitch" in tags or "питч" in tags:
        tags.update({"pitch", "питч"})
    if "meetup" in tags or "митап" in tags:
        tags.update({"meetup", "митап"})
    return sorted(tags)


def is_almaty(text: str, aliases: list[str]) -> bool:
    low = text.lower()
    return any(alias in low for alias in aliases)


def is_tech_relevant(title: str, description: str) -> bool:
    haystack = f"{title} {description}".lower()
    for kw in TECH_RELEVANCE_WORDS:
        if len(kw) <= 3:
            if re.search(rf"(?<![\w]){re.escape(kw)}(?![\w])", haystack, flags=re.UNICODE):
                return True
        elif kw in haystack:
            return True
    return False


def to_almaty_dt(dt_str: str | None, tz: ZoneInfo) -> datetime | None:
    if not dt_str:
        return None
    try:
        dt = date_parser.isoparse(dt_str)
    except ValueError:
        try:
            dt = date_parser.parse(dt_str)
        except (ValueError, TypeError):
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def parse_russian_date(text: str, now: datetime, tz: ZoneInfo) -> datetime | None:
    """Parse Russian date strings like '23 декабря · 18:30' or '23 дек, 18:30'."""
    low = text.lower()
    m = re.search(
        r"(\d{1,2})\s+([а-яё]+)(?:\s+(\d{4}))?(?:[^\d]{1,10}(\d{1,2}):(\d{2}))?",
        low,
    )
    if not m:
        return None
    day = int(m.group(1))
    month_word = m.group(2)
    year = int(m.group(3)) if m.group(3) else now.year
    hour = int(m.group(4)) if m.group(4) else 10
    minute = int(m.group(5)) if m.group(5) else 0

    month: int | None = None
    for prefix, num in RU_MONTHS.items():
        if month_word.startswith(prefix):
            month = num
            break
    if month is None:
        return None

    try:
        dt = datetime(year, month, day, hour, minute, tzinfo=tz)
    except ValueError:
        return None

    # If year was omitted and parsed date is > 60 days in the past, assume next year
    if not m.group(3) and dt < now - timedelta(days=60):
        try:
            dt = dt.replace(year=year + 1)
        except ValueError:
            return None
    return dt


class SafeHttpClient:
    """HTTP client with per-domain rate limiting, robots.txt checks, and retries."""

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self._last_request_by_domain: dict[str, float] = {}
        self._robots_cache: dict[str, RobotFileParser | None] = {}
        self._client = httpx.Client(
            headers={
                "User-Agent": cfg.user_agent,
                "Accept-Language": "ru,en;q=0.9",
            },
            timeout=cfg.http.timeout_seconds,
            follow_redirects=True,
        )

    def close(self) -> None:
        self._client.close()

    def _respect_rate_limit(self, domain: str) -> None:
        now = time.monotonic()
        last = self._last_request_by_domain.get(domain)
        min_delay = self.cfg.http.min_delay_per_domain_seconds
        if last is not None:
            elapsed = now - last
            if elapsed < min_delay:
                time.sleep(min_delay - elapsed)
        self._last_request_by_domain[domain] = time.monotonic()

    def _is_allowed_by_robots(self, url: str) -> bool:
        if not self.cfg.http.respect_robots_txt:
            return True
        parsed = urlparse(url)
        base = f"{parsed.scheme}://{parsed.netloc}"
        if base not in self._robots_cache:
            rp = RobotFileParser()
            robots_url = f"{base}/robots.txt"
            try:
                self._respect_rate_limit(parsed.netloc)
                resp = self._client.get(robots_url, timeout=8.0)
                if resp.status_code == 200:
                    rp.parse(resp.text.splitlines())
                    self._robots_cache[base] = rp
                else:
                    self._robots_cache[base] = None
            except httpx.HTTPError:
                self._robots_cache[base] = None

        cached = self._robots_cache[base]
        if cached is None:
            return True
        return cached.can_fetch(self.cfg.user_agent, url)

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
        reraise=True,
    )
    def get(self, url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> httpx.Response:
        parsed = urlparse(url)
        if not self._is_allowed_by_robots(url):
            logger.warning("Blocked by robots.txt: %s", url)
            raise PermissionError(f"Disallowed by robots.txt: {url}")
        self._respect_rate_limit(parsed.netloc)
        resp = self._client.get(url, params=params, headers=headers)
        resp.raise_for_status()
        return resp


def _filter_by_time(start: datetime | None, now: datetime, lookahead_days: int) -> bool:
    if start is None:
        return False
    if start < now:
        return False
    if lookahead_days > 0 and start > now + timedelta(days=lookahead_days):
        return False
    return True


def _pick_localized(val: Any) -> str:
    if isinstance(val, dict):
        for lang in ("ru", "en", "kk"):
            v = val.get(lang)
            if isinstance(v, str) and v.strip():
                return v.strip()
        return ""
    return str(val).strip() if val else ""


# ---------------- SOURCE 1: ASTANA HUB ----------------
def parse_astanahub_payload(
    payload: dict[str, Any],
    cfg: AppConfig,
    now: datetime,
) -> list[Event]:
    events: list[Event] = []
    results = payload.get("results") or []
    for item in results:
        if not isinstance(item, dict):
            continue
        event_format = str(item.get("event_format") or "").lower()
        if event_format == "online":
            continue
        is_hybrid = "hybrid" in event_format or "гибрид" in event_format

        city = str(item.get("city") or "")
        address = str(item.get("address") or "")
        hall = str(item.get("hall") or "")
        loc_blob = " ".join(p for p in (city, address, hall) if p)
        if not is_almaty(loc_blob, cfg.almaty_aliases):
            continue

        title = _pick_localized(item.get("title"))
        if not title:
            continue

        start = to_almaty_dt(item.get("datetime_start"), cfg.timezone)
        if not _filter_by_time(start, now, cfg.lookahead_days):
            continue
        assert start is not None
        end = to_almaty_dt(item.get("datetime_end"), cfg.timezone)

        content_raw = _pick_localized(item.get("content"))
        description = truncate_description(content_raw)
        participation = extract_participation(f"{title} {strip_html(content_raw)}")

        url = str(item.get("absolute_url") or "").strip()
        if not url and item.get("slug"):
            url = f"https://astanahub.com/ru/event/{item['slug']}/"
        if not url:
            continue

        location_parts = [p for p in (address, hall) if p]
        location = ", ".join(location_parts) if location_parts else "Алматы"
        if not is_almaty(location, cfg.almaty_aliases):
            location = f"Алматы, {location}"

        events.append(
            Event(
                id=make_event_id(title, start),
                title=title,
                start=start,
                end=end,
                location=location,
                description=description,
                participation=participation,
                url=url,
                source="astanahub",
                is_hybrid=is_hybrid,
                priority=detect_priority(title, description, cfg.hot_keywords),
            )
        )
    return events


def parse_astanahub(client: SafeHttpClient, cfg: AppConfig, now: datetime) -> list[Event]:
    src_cfg = cfg.sources.get("astanahub") or {}
    if not src_cfg.get("enabled", True):
        return []
    page_url = str(src_cfg.get("web_url", "https://astanahub.com/ru/event/"))
    if not client._is_allowed_by_robots(page_url):
        raise PermissionError(f"Disallowed by robots.txt: {page_url}")

    # Astana Hub /ru/event/ is allowed by robots.txt and loads events via SPA XHR.
    # Use headless Playwright to load the allowed page and capture the timeline JSON payload.
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.warning("Playwright is not installed; skipping astanahub SPA page.")
        return []

    captured: list[dict[str, Any]] = []

    def handle_response(response: Any) -> None:
        if "/api/event/timeline/" in response.url and response.status == 200:
            try:
                data = response.json()
                if isinstance(data, dict):
                    captured.append(data)
            except Exception:
                pass

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            context = browser.new_context(user_agent=cfg.user_agent, locale="ru-RU")
            page = context.new_page()
            page.on("response", handle_response)
            page.goto(page_url, wait_until="networkidle", timeout=int(cfg.http.timeout_seconds * 1000))
        finally:
            browser.close()

    all_events: list[Event] = []
    for payload in captured:
        all_events.extend(parse_astanahub_payload(payload, cfg, now))
    return all_events


# ---------------- SOURCE 2: RAEM.KZ ----------------
def parse_raem_html(html: str, cfg: AppConfig, now: datetime) -> list[Event]:
    soup = BeautifulSoup(html, "html.parser")
    events: list[Event] = []
    seen_urls: set[str] = set()

    for card in soup.select(".rv2-card"):
        link = card.find("a", href=True)
        if not link:
            continue
        url = urljoin("https://raem.kz/", str(link["href"]).strip())
        if url in seen_urls:
            continue
        seen_urls.add(url)

        card_text = re.sub(r"\s+", " ", card.get_text(" | ", strip=True))
        if not is_almaty(card_text, cfg.almaty_aliases):
            continue
        if "онлайн" in card_text.lower() and not is_almaty(card_text, cfg.almaty_aliases):
            continue

        title_el = card.select_one("h2, h3, h4, .rv2-card__title, [class*='title']")
        title = title_el.get_text(" ", strip=True) if title_el else ""
        if not title:
            # Fallback: pick longest link text
            title = link.get_text(" ", strip=True)
        if not title:
            continue

        desc_el = card.select_one("p, .rv2-card__desc, .rv2-card__excerpt, [class*='desc']")
        desc_raw = desc_el.get_text(" ", strip=True) if desc_el else ""
        description = truncate_description(desc_raw)

        start = parse_russian_date(card_text, now, cfg.timezone)
        if not _filter_by_time(start, now, cfg.lookahead_days):
            continue
        assert start is not None

        is_hybrid = "гибрид" in card_text.lower() or "hybrid" in card_text.lower()
        participation = extract_participation(f"{card_text} {desc_raw}")
        location = "Алматы"

        events.append(
            Event(
                id=make_event_id(title, start),
                title=title,
                start=start,
                end=None,
                location=location,
                description=description,
                participation=participation,
                url=url,
                source="raem",
                is_hybrid=is_hybrid,
                priority=detect_priority(title, description, cfg.hot_keywords),
            )
        )
    return events


def parse_raem(client: SafeHttpClient, cfg: AppConfig, now: datetime) -> list[Event]:
    src_cfg = cfg.sources.get("raem") or {}
    if not src_cfg.get("enabled", True):
        return []
    url = str(src_cfg.get("url", "https://raem.kz/events"))
    resp = client.get(url)
    return parse_raem_html(resp.text, cfg, now)


# ---------------- SOURCE 3: HACKATHON.KZ ----------------
def parse_hackathon_kz_payload(
    payload: list[dict[str, Any]],
    cfg: AppConfig,
    now: datetime,
) -> list[Event]:
    events: list[Event] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        city = str(item.get("city") or "")
        venue = str(item.get("venue") or "")
        is_online = bool(item.get("online", False))
        loc_blob = f"{city} {venue}"

        if not is_almaty(loc_blob, cfg.almaty_aliases):
            continue
        is_hybrid = is_online or "гибрид" in loc_blob.lower() or "hybrid" in loc_blob.lower()

        title = str(item.get("title") or "").strip()
        if not title:
            continue

        start = to_almaty_dt(item.get("start"), cfg.timezone)
        end = to_almaty_dt(item.get("end"), cfg.timezone)
        if not _filter_by_time(start, now, cfg.lookahead_days):
            continue
        assert start is not None
        effective_dt = start

        themes = item.get("themes") or []
        org = str(item.get("org") or "").strip()
        prize = str(item.get("prize") or "").strip()
        desc_parts = []
        if themes:
            desc_parts.append("Темы: " + ", ".join(str(t) for t in themes))
        if org:
            desc_parts.append(f"Организатор: {org}")
        if prize:
            desc_parts.append(f"Призовой фонд: {prize}")
        description = truncate_description(". ".join(desc_parts))

        participation = extract_participation(f"{title} {description} {venue}")
        url = str(item.get("url") or "").strip()
        if not url and item.get("slug"):
            url = f"https://hackathon.kz/event.html?slug={item['slug']}"
        if not url:
            continue

        location = venue if venue else city
        if not is_almaty(location, cfg.almaty_aliases):
            location = f"Алматы, {location}" if location else "Алматы"

        events.append(
            Event(
                id=make_event_id(title, effective_dt),
                title=title,
                start=effective_dt,
                end=end,
                location=location,
                description=description,
                participation=participation,
                url=url,
                source="hackathon_kz",
                is_hybrid=is_hybrid,
                priority=detect_priority(title, description, cfg.hot_keywords),
            )
        )
    return events


def parse_hackathon_kz(client: SafeHttpClient, cfg: AppConfig, now: datetime) -> list[Event]:
    src_cfg = cfg.sources.get("hackathon_kz") or {}
    if not src_cfg.get("enabled", True):
        return []
    api_url = str(src_cfg.get("api_url", "https://hackathon.kz/api/events"))
    resp = client.get(api_url, headers={"Accept": "application/json"})
    data = resp.json()
    if not isinstance(data, list):
        return []
    return parse_hackathon_kz_payload(data, cfg, now)


# ---------------- SOURCE 4: LU.MA ----------------
def parse_luma_payload(
    payload: dict[str, Any],
    cfg: AppConfig,
    now: datetime,
) -> list[Event]:
    events: list[Event] = []
    entries = payload.get("entries") or []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        ev = entry.get("event") or {}
        if not isinstance(ev, dict):
            continue

        location_type = str(ev.get("location_type") or "").lower()
        if location_type == "online":
            continue

        geo = ev.get("geo_address_info") or {}
        city = str(geo.get("city") or geo.get("city_state") or "")
        address = str(geo.get("address") or geo.get("full_address") or "")
        loc_blob = f"{city} {address}"
        if not is_almaty(loc_blob, cfg.almaty_aliases):
            continue

        title = str(ev.get("name") or "").strip()
        if not title:
            continue

        start = to_almaty_dt(ev.get("start_at"), cfg.timezone)
        if not _filter_by_time(start, now, cfg.lookahead_days):
            continue
        assert start is not None
        end = to_almaty_dt(ev.get("end_at"), cfg.timezone)

        calendar = entry.get("calendar") or {}
        cal_name = str(calendar.get("name") or "")
        desc_raw = str(ev.get("description") or cal_name)
        description = truncate_description(desc_raw)

        # Keep IT / AI / startup / hackathon / business events only
        if not is_tech_relevant(title, f"{description} {cal_name}"):
            continue

        ticket_info = entry.get("ticket_info") or {}
        is_free_hint = ticket_info.get("is_free")
        price_obj = ticket_info.get("price") or {}
        price_str = ""
        if isinstance(price_obj, dict) and price_obj.get("cents"):
            amount = int(price_obj["cents"]) // 100
            curr = str(price_obj.get("currency") or "").upper()
            price_str = f"платно: {amount} {curr}".strip()
        participation = price_str or extract_participation(
            f"{title} {description}",
            is_free_hint=is_free_hint if isinstance(is_free_hint, bool) else None,
        )

        slug = str(ev.get("url") or "").strip()
        if not slug:
            continue
        url = slug if slug.startswith("http") else f"https://lu.ma/{slug}"

        location = f"Алматы, {address}" if address and not is_almaty(address, cfg.almaty_aliases) else (address or "Алматы")

        events.append(
            Event(
                id=make_event_id(title, start),
                title=title,
                start=start,
                end=end,
                location=location,
                description=description,
                participation=participation,
                url=url,
                source="luma",
                is_hybrid=location_type == "hybrid",
                priority=detect_priority(title, description, cfg.hot_keywords),
            )
        )
    return events


def parse_luma(client: SafeHttpClient, cfg: AppConfig, now: datetime) -> list[Event]:
    src_cfg = cfg.sources.get("luma") or {}
    if not src_cfg.get("enabled", True):
        return []
    api_url = str(src_cfg.get("api_url", "https://api.lu.ma/discover/get-paginated-events"))
    params = {
        "geo_latitude": src_cfg.get("latitude", 43.238949),
        "geo_longitude": src_cfg.get("longitude", 76.889709),
        "pagination_limit": int(src_cfg.get("pagination_limit", 25)),
    }
    resp = client.get(api_url, params=params, headers={"Accept": "application/json"})
    return parse_luma_payload(resp.json(), cfg, now)


def deduplicate_events(events: list[Event], fuzzy_threshold: int = 90) -> list[Event]:
    """Deduplicate events within a single run by ID and fuzzy title similarity."""
    unique: list[Event] = []
    seen_ids: set[str] = set()
    seen_titles: list[str] = []

    for ev in events:
        if ev.id in seen_ids:
            continue
        norm = normalize_title(ev.title)
        if any(fuzz.token_sort_ratio(norm, prev) >= fuzzy_threshold for prev in seen_titles):
            continue
        seen_ids.add(ev.id)
        seen_titles.append(norm)
        unique.append(ev)
    return unique


def parse_all_sources(cfg: AppConfig, now: datetime | None = None) -> list[SourceResult]:
    current = now or datetime.now(cfg.timezone)
    client = SafeHttpClient(cfg)
    parsers = [
        ("astanahub", parse_astanahub),
        ("raem", parse_raem),
        ("hackathon_kz", parse_hackathon_kz),
        ("luma", parse_luma),
    ]
    results: list[SourceResult] = []
    try:
        for name, fn in parsers:
            try:
                found = fn(client, cfg, current)
                logger.info("Source %s returned %d events", name, len(found))
                results.append(SourceResult(source=name, events=found))
            except Exception as exc:
                logger.exception("Source %s failed: %s", name, exc)
                results.append(SourceResult(source=name, events=[], error=str(exc)))
    finally:
        client.close()
    return results
