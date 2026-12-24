"""Scheduled owner reports. Manual previews never consume a delivery slot."""

import asyncio
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError

from . import reports, semantic
from .app import database, read
from .approvals import transaction
from .i18n import local, tr
from .personal import REASONS, preferences, record, rerank, tag_label
from .queue import flag
from .review_ui import send

ZONE = ZoneInfo("Europe/Madrid")


def skip_buttons(jid):
    buttons = [
        Button(tr(label), callback_data=f"reason:{jid}:{key}") for key, label in REASONS.items()
    ]
    return Keyboard([buttons[i : i + 2] for i in range(0, len(buttons), 2)])


def reason(home, owner, jid, why):
    if why not in REASONS:
        return False
    with transaction(home, owner) as q:
        if not q(
            """SELECT 1 FROM feedback f JOIN jobs j ON f.job_id=j.id
            WHERE j.id=? AND j.status='skipped' AND f.reason='pending'""",
            (jid,),
        ).scalar():
            return False
        record(q, jid, why)
        return True


def settings(home, owner):
    with transaction(home, owner) as q:
        weights = preferences(q)
        count = q(
            "SELECT count(DISTINCT family) FROM feedback WHERE reason NOT IN ('pending','neutral','duplicate')"
        ).scalar()
        latest = q(
            """SELECT day,state FROM digests WHERE day NOT LIKE 'weekly:%' ORDER BY day DESC LIMIT 1"""
        ).first()
        last_week = q(
            """SELECT day,state FROM digests WHERE day LIKE 'weekly:%' ORDER BY day DESC LIMIT 1"""
        ).first()
    lines = [
        tr("shortlist.your_preferences_0_roles", count),
        tr("shortlist.two_similar_ratings_trigger_the_first_adjustment"),
    ]
    lines.extend(
        f"{local(tag_label(key, value))} · {weight:+d}"
        for (key, value), weight in sorted(weights.items())
    )
    if latest and latest[1] != "sent":
        lines.append(tr("shortlist.delivery_for_0_unconfirmed_check_top", latest[0]))
    if last_week and last_week[1] != "sent":
        lines.append(tr("reports.failed", last_week[0][7:]))
    zone = read(home)[1].timezone
    rows = []
    for key, title in (
        ("learning", tr("shortlist.learning")),
        ("daily", tr("reports.schedule_day", zone)),
        ("weekly", tr("reports.schedule_week", zone)),
    ):
        on = flag(home, key) != "0"
        lines.append(title + " · " + (tr("shortlist.enabled") if on else tr("shortlist.disabled")))
        rows.append(
            [
                Button(
                    (tr("shortlist.disable") if on else tr("shortlist.enable"))
                    + {
                        "learning": tr("shortlist.learning_2"),
                        "daily": tr("reports.day_button"),
                        "weekly": tr("reports.week_button"),
                    }[key],
                    callback_data=f"tune:{key}:{int(not on)}",
                )
            ]
        )
    lines.append(tr("shortlist.pause_stops_automatic_messages_view_now_via"))
    return "\n".join(lines), Keyboard(rows)


async def callback(home, owner, cb, action, key):
    name, _, value = key.partition(":")
    if action == "reason":
        if not (
            name.isascii()
            and name.isdigit()
            and len(name) < 16
            and reason(home, owner, int(name), value)
        ):
            await cb.answer(tr("shortlist.action_expired"))
            return
        await cb.answer(tr("shortlist.saved") + tr(REASONS[value]))
        await cb.edit_message_reply_markup(reply_markup=None)
        return
    if name not in ("learning", "daily", "weekly") or value not in ("0", "1"):
        await cb.answer(tr("bot.invalid_action"))
        return
    with transaction(home, owner) as q:
        q("INSERT OR REPLACE INTO settings VALUES(?,?)", (name, value))
        if name == "learning":
            rerank(q)
    await cb.answer(tr("bot.saved_2"))
    text, keyboard = settings(home, owner)
    await cb.edit_message_text(text, reply_markup=keyboard)


def summary(home):
    rows, ai = semantic.recommend(home)
    lines = [tr("shortlist.personal_shortlist_up_to_5_jobs")]
    if ai:
        lines.append(tr("sem.order"))
    buttons = []
    for i, row in enumerate(rows, 1):
        title = " ".join(row["title"].split())[:72]
        company = " ".join((row["company"] or tr("shortlist.company_unspecified")).split())[:42]
        detail = local(row["explanation"] or "").splitlines()
        reason = detail[1][:150] if len(detail) > 1 else ""
        location = detail[-1][:120] if len(detail) > 2 else ""
        lines.append(f"{i}. {company} · {row['points']}/100\n{title}\n{reason}\n{location}")
        if row.get("signal"):
            lines[-1] += "\n" + tr("sem.signal", row["signal"])
        buttons.append([Button(f"{i} · {company}", callback_data=f"pick:{row['id']}")])
    if not buttons:
        return tr("shortlist.not_enough_data_for_a_shortlist_yet"), None
    lines.append(tr("shortlist.scores_help_prioritize_applications_open_a_card"))
    return "\n\n".join(lines), Keyboard(buttons)


def eligible(q, kind, day, key):
    return not q(
        """SELECT 1 FROM settings WHERE (name='paused' AND value='1') OR
          (name=? AND value='0') OR (name='first_day' AND value>=?)
          OR (name=? AND CAST(value AS INTEGER)>?)
          UNION ALL SELECT 1 FROM digests WHERE day=? LIMIT 1""",
        (kind, day, kind + "_retry", int(time.time()), key),
    ).scalar()


async def scheduled(home, owner, bot, kind, now):
    zone = ZoneInfo(read(home)[1].timezone)
    now = (now or datetime.now(zone)).astimezone(zone)
    week = kind == "weekly"
    if not owner or not (10 if week else 9) <= now.hour < 21:
        return
    day = now.date().isoformat()
    monday = now.date() - timedelta(days=now.weekday())
    key = "weekly:" + monday.isoformat() if week else day
    with database(home, True) as c:
        q = c.exec_driver_sql
        if str(owner) != q("SELECT value FROM settings WHERE name='owner'").scalar():
            return
        if (
            week
            and q(
                "SELECT 1 FROM settings WHERE name='first_day' AND value>=?", (monday.isoformat(),)
            ).scalar()
        ):
            return
        if not eligible(q, kind, day, key):
            return
    text = await asyncio.to_thread(reports.render, home, kind, now, True)
    keyboard = None
    if not week:
        top, keyboard = await asyncio.to_thread(summary, home)
        if keyboard:
            text += "\n\n" + tr("reports.current") + "\n" + top
    if len(text.encode("utf-16-le")) > 8000:
        text = text.split("\n\n" + tr("reports.current"))[0][:1900] + "\n/top"
        keyboard = None
    with transaction(home, owner) as q:
        if not eligible(q, kind, day, key):
            return
        if not q("INSERT OR IGNORE INTO digests VALUES(?,'sending')", (key,)).rowcount:
            return
    state = "unknown"
    retry = None
    try:
        await send(bot, owner, text, keyboard)
        state = "sent"
    except RetryAfter as exc:
        delay = exc.retry_after
        retry = int(time.time()) + max(
            60, int(delay.total_seconds() if isinstance(delay, timedelta) else delay) + 1
        )
    except (BadRequest, Forbidden):
        retry = int(time.time()) + 3600
    except TelegramError:
        pass
    finally:
        with transaction(home, owner) as q:
            if retry is not None:
                q("DELETE FROM digests WHERE day=? AND state='sending'", (key,))
                q("INSERT OR REPLACE INTO settings VALUES(?,?)", (kind + "_retry", str(retry)))
            else:
                q("UPDATE digests SET state=? WHERE day=?", (state, key))


async def daily(home, owner, bot, now=None):
    await scheduled(home, owner, bot, "daily", now)


async def weekly(home, owner, bot, now=None):
    await scheduled(home, owner, bot, "weekly", now)


def today(home=None):
    return datetime.now(ZoneInfo(read(home)[1].timezone) if home else ZONE).date().isoformat()
