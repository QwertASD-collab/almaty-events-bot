from __future__ import annotations

import html
import logging
import sys
from datetime import datetime
from typing import Any

from config import AppConfig, load_config
from formatter import format_event_message
from parser import Event, SourceResult, deduplicate_events, extract_tags, parse_all_sources
from storage import (
    is_duplicate_event,
    is_muted,
    load_sent_events,
    load_state,
    load_subscribers,
    monthly_stats,
    prune_sent_events,
    record_sent_event,
    save_sent_events,
    save_state,
    save_subscribers,
    search_sent_events,
)
from telegram_api import TelegramClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("almaty-events-bot")

HELP_TEXT = (
    "<b>Бот IT- и стартап-событий Алматы</b>\n\n"
    "Новые события приходят автоматически 2 раза в день (10:00 и 17:00 Алматы).\n"
    "Команды обрабатываются каждые ~10 минут:\n"
    "/start — регистрация и справка\n"
    "/events — показать ближайшие актуальные события\n"
    "/subscribe [теги] — подписаться на всё или по тегам (напр. <code>/subscribe ai hackathon</code>)\n"
    "/unsubscribe — отписаться от рассылки\n"
    "/tags — показать мои теги и приоритет\n"
    "/find &lt;слово&gt; — поиск по событиям за 30 дней\n"
    "/stats — статистика за месяц\n"
    "/mute &lt;YYYY-MM-DD&gt; — пауза уведомлений до даты"
)


def is_quiet_hours(cfg: AppConfig, now: datetime) -> bool:
    if not cfg.quiet_hours.enabled:
        return False
    h = now.hour
    start, end = cfg.quiet_hours.start, cfg.quiet_hours.end
    if start < end:
        return start <= h < end
    return h >= start or h < end


def process_commands(
    tg: TelegramClient,
    state: dict[str, Any],
    subscribers: dict[str, dict[str, Any]],
    sent_store: dict[str, Any],
    now: datetime,
) -> None:
    offset = int(state.get("next_update_offset", 0))
    updates = tg.get_updates(offset=offset)
    if not updates:
        return

    max_update_id = offset - 1
    for upd in updates:
        upd_id = int(upd.get("update_id", 0))
        if upd_id > max_update_id:
            max_update_id = upd_id

        msg = upd.get("message") or {}
        text = str(msg.get("text") or "").strip()
        chat = msg.get("chat") or {}
        chat_id = str(chat.get("id") or "")
        if not chat_id or not text.startswith("/"):
            continue

        parts = text.split()
        cmd = parts[0].split("@")[0].lower()
        args = parts[1:]

        if cmd == "/start":
            subscribers.setdefault(chat_id, {"tags": [], "min_priority": "normal"})
            tg.send_message(chat_id, HELP_TEXT)

        elif cmd == "/events":
            items = list((sent_store.get("sent") or {}).values())
            items.sort(key=lambda x: str(x.get("start") or ""))
            today_iso = now.isoformat()[:10]
            upcoming = [m for m in items if str(m.get("start") or "") >= today_iso]
            if not upcoming:
                tg.send_message(
                    chat_id,
                    "Пока нет сохранённых предстоящих событий. Ближайшая проверка — в 10:00 или 17:00 (Алматы).",
                )
            else:
                lines = [f"📅 <b>Ближайшие события Алматы ({len(upcoming)}):</b>"]
                for m in upcoming[:10]:
                    t = html.escape(str(m.get("title") or ""))
                    u = html.escape(str(m.get("url") or ""))
                    d = str(m.get("start") or "")[:10]
                    lines.append(f'• <code>{d}</code> — <a href="{u}">{t}</a>')
                tg.send_message(chat_id, "\n".join(lines))

        elif cmd == "/subscribe":
            tags = [a.lower() for a in args]
            sub = subscribers.setdefault(chat_id, {"tags": [], "min_priority": "normal"})
            sub["tags"] = tags
            sub.pop("muted_until", None)
            if tags:
                tg.send_message(chat_id, f"✅ Подписка обновлена. Теги: <b>{html.escape(', '.join(tags))}</b>")
            else:
                tg.send_message(chat_id, "✅ Подписка на все IT-события Алматы активирована.")

        elif cmd == "/unsubscribe":
            subscribers.pop(chat_id, None)
            tg.send_message(chat_id, "🔕 Ты отписан от уведомлений.")

        elif cmd == "/tags":
            existing_sub = subscribers.get(chat_id)
            if not existing_sub:
                tg.send_message(chat_id, "Ты ещё не подписан. Напиши /subscribe.")
            else:
                tags_list = existing_sub.get("tags") or []
                prio = existing_sub.get("min_priority", "normal")
                tags_txt = ", ".join(tags_list) if tags_list else "все события"
                tg.send_message(
                    chat_id,
                    f"🏷 Теги: <b>{html.escape(tags_txt)}</b>\nПриоритет: <code>{html.escape(str(prio))}</code>",
                )

        elif cmd == "/find":
            if not args:
                tg.send_message(chat_id, "Использование: <code>/find hackathon</code>")
            else:
                query = " ".join(args)
                found = search_sent_events(sent_store, query, now, days=30)
                if not found:
                    tg.send_message(chat_id, f"Ничего не найдено за 30 дней по запросу «{html.escape(query)}».")
                else:
                    lines = [f"🔎 Найдено за 30 дней ({len(found)}):"]
                    for m in found[:10]:
                        t = html.escape(str(m.get("title") or ""))
                        u = html.escape(str(m.get("url") or ""))
                        lines.append(f"• <a href=\"{u}\">{t}</a>")
                    tg.send_message(chat_id, "\n".join(lines))

        elif cmd == "/stats":
            total, top_tag = monthly_stats(sent_store, now, days=30)
            tg.send_message(
                chat_id,
                f"📊 За последние 30 дней отправлено <b>{total}</b> событий, топ-тег: <b>{html.escape(top_tag)}</b>.",
            )

        elif cmd == "/mute":
            if not args:
                tg.send_message(chat_id, "Использование: <code>/mute 2026-12-31</code>")
            else:
                sub = subscribers.setdefault(chat_id, {"tags": [], "min_priority": "normal"})
                sub["muted_until"] = args[0]
                tg.send_message(chat_id, f"🔇 Уведомления приостановлены до <b>{html.escape(args[0])}</b>.")

    state["next_update_offset"] = max_update_id + 1


def matches_subscriber(
    event: Event,
    event_tags: list[str],
    sub: dict[str, Any],
    now: datetime,
    cfg: AppConfig,
) -> bool:
    if is_muted(sub, now, cfg.timezone):
        return False
    min_priority = str(sub.get("min_priority", "normal")).lower()
    if min_priority == "hot" and event.priority != "hot":
        return False
    wanted_tags = [str(t).lower() for t in (sub.get("tags") or [])]
    if not wanted_tags:
        return True
    haystack = f"{event.title} {event.description}".lower()
    return any(t in event_tags or t in haystack for t in wanted_tags)


def write_run_summary(
    cfg: AppConfig,
    source_results: list[SourceResult],
    new_by_source: dict[str, int],
    sent_by_source: dict[str, int],
) -> None:
    lines = [
        "| Источник | Найдено | Новых | Отправлено | Ошибка |",
        "| :--- | ---: | ---: | ---: | :--- |",
    ]
    for sr in source_results:
        err = (sr.error or "—").replace("|", "/").replace("\n", " ")[:120]
        lines.append(
            f"| {sr.source} | {len(sr.events)} | {new_by_source.get(sr.source, 0)} | {sent_by_source.get(sr.source, 0)} | {err} |"
        )
    cfg.summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(cfg: AppConfig | None = None) -> dict[str, int]:
    config = cfg or load_config()
    now = datetime.now(config.timezone)

    sent_store = load_sent_events(config.sent_events_path)
    state = load_state(config.state_path)
    subscribers = load_subscribers(config.subscribers_path)

    tg: TelegramClient | None = None
    if config.bot_token and not config.dry_run:
        tg = TelegramClient(config.bot_token, timeout=config.http.timeout_seconds)

    try:
        # 1. Process Telegram commands (skipped in DRY_RUN)
        if tg is not None:
            try:
                process_commands(tg, state, subscribers, sent_store, now)
            except Exception as exc:
                logger.exception("Failed to process Telegram commands: %s", exc)

        # 2. Prune old events (>60 days)
        pruned = prune_sent_events(sent_store, now, max_age_days=config.prune_after_days)
        if pruned:
            logger.info("Pruned %d old events from sent_events.json", pruned)

        # 3. Parse all sources
        source_results = parse_all_sources(config, now=now)

        # Track zero-event streaks per source
        zero_streaks: dict[str, int] = state.setdefault("zero_streaks", {})
        for sr in source_results:
            if len(sr.events) == 0:
                zero_streaks[sr.source] = int(zero_streaks.get(sr.source, 0)) + 1
                if (
                    zero_streaks[sr.source] == config.zero_events_alert_streak
                    and tg is not None
                    and config.admin_chat_id
                ):
                    tg.send_message(
                        config.admin_chat_id,
                        f"⚠️ {sr.source}: селекторы, возможно, сломались (0 событий {config.zero_events_alert_streak} запусков подряд).",
                    )
            else:
                zero_streaks[sr.source] = 0

        # 4. Deduplicate within batch + against sent_events.json
        all_found = [ev for sr in source_results for ev in sr.events]
        batch_unique = deduplicate_events(all_found, fuzzy_threshold=config.fuzzy_dedup_threshold)

        new_events: list[Event] = []
        new_by_source: dict[str, int] = {}
        for ev in batch_unique:
            if not is_duplicate_event(ev, sent_store, fuzzy_threshold=config.fuzzy_dedup_threshold):
                new_events.append(ev)
                new_by_source[ev.source] = new_by_source.get(ev.source, 0) + 1

        # Sort: hot first, then earliest start
        new_events.sort(key=lambda e: (0 if e.priority == "hot" else 1, e.start))
        to_send = new_events[: config.max_events_per_run]

        # 5. Prepare recipients
        recipients: dict[str, dict[str, Any]] = dict(subscribers)
        if not recipients and config.admin_chat_id:
            recipients[config.admin_chat_id] = {"tags": [], "min_priority": "normal"}

        sent_by_source: dict[str, int] = {}
        quiet = is_quiet_hours(config, now)

        # 6. Dispatch notifications
        for ev in to_send:
            text, reply_markup = format_event_message(ev)
            ev_tags = extract_tags(ev, config.hot_keywords)

            if config.dry_run:
                print("=" * 60)
                print(text)
                print("Buttons:", [b["text"] for b in reply_markup["inline_keyboard"][0]])
                sent_by_source[ev.source] = sent_by_source.get(ev.source, 0) + 1
                continue

            if quiet:
                logger.info("Quiet hours active — skipping delivery of '%s'", ev.title)
                continue

            delivered_any = False
            if tg is not None:
                for chat_id, sub in recipients.items():
                    if not matches_subscriber(ev, ev_tags, sub, now, config):
                        continue
                    try:
                        tg.send_message(chat_id, text, reply_markup=reply_markup)
                        delivered_any = True
                    except Exception as exc:
                        logger.error("Failed to send to %s: %s", chat_id, exc)

            if delivered_any:
                record_sent_event(sent_store, ev, now, tags=ev_tags)
                sent_by_source[ev.source] = sent_by_source.get(ev.source, 0) + 1

        # 7. Persist state only when not DRY_RUN
        if not config.dry_run:
            save_sent_events(config.sent_events_path, sent_store)
            save_state(config.state_path, state)
            save_subscribers(config.subscribers_path, subscribers)
        else:
            logger.info("DRY_RUN=1: state files were NOT modified.")

        # 8. Write run_summary.md
        write_run_summary(config, source_results, new_by_source, sent_by_source)

        return {
            "found": len(all_found),
            "new": len(new_events),
            "sent": sum(sent_by_source.values()),
        }
    finally:
        if tg is not None:
            tg.close()


def run_commands_only(cfg: AppConfig | None = None) -> int:
    config = cfg or load_config()
    now = datetime.now(config.timezone)
    if not config.bot_token or config.dry_run:
        return 0

    sent_store = load_sent_events(config.sent_events_path)
    state = load_state(config.state_path)
    subscribers = load_subscribers(config.subscribers_path)

    prev_offset = int(state.get("next_update_offset", 0))
    tg = TelegramClient(config.bot_token, timeout=config.http.timeout_seconds)
    try:
        process_commands(tg, state, subscribers, sent_store, now)
        if int(state.get("next_update_offset", 0)) != prev_offset:
            save_state(config.state_path, state)
            save_subscribers(config.subscribers_path, subscribers)
            logger.info("Processed commands, new offset=%s", state["next_update_offset"])
            return 1
        return 0
    finally:
        tg.close()


if __name__ == "__main__":
    if "--commands-only" in sys.argv:
        changed = run_commands_only()
        logger.info("Commands-only done (changed=%s)", changed)
    else:
        stats = run()
        logger.info("Done: %s", stats)
