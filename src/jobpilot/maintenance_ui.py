"""Telegram storage commands. Confirmation lives only in the owner process."""

import asyncio
import secrets
import time
from datetime import UTC, datetime

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard

from . import maintenance as m
from .app import DB, database, doctor, guard
from .i18n import tr
from .queue import flag


def mb(value):
    return f"{value / 1048576:.1f}" if value is not None else "?"


def status(home, health):
    guard(home)
    lines = [tr("storage.total", mb(m.size(home)), mb(m.rss()))]
    if health:
        doctor(home)
        with database(home, True) as c:
            last = c.exec_driver_sql(
                "SELECT stamp,sources,errors FROM scans ORDER BY id DESC LIMIT 1"
            ).first()
            free = (
                c.exec_driver_sql("pragma freelist_count").scalar()
                * c.exec_driver_sql("pragma page_size").scalar()
            )
        lines.append(tr("storage.db", mb(free)))
        if last:
            lines.append(tr("storage.scan", when(last[0]), last[1], last[2]))
        if flag(home, "maintenance_error") == "1" or any(home.glob(".maintenance-*")):
            lines.append(tr("storage.suspended"))
        else:
            lines.append(tr("storage.paused" if flag(home, "paused") == "1" else "storage.running"))
    else:
        lines.append(
            tr(
                "storage.parts",
                *(mb(m.size(home / name)) for name in (DB, "drafts", "backups", "cache")),
            )
        )
    lines.append(tr("storage.last", when(flag(home, "maintenance_at"))))
    return "\n".join(lines)


def when(stamp):
    return datetime.fromtimestamp(int(stamp), UTC).strftime("%Y-%m-%d %H:%M UTC") if stamp else "—"


def details(p):
    return tr(
        "storage.counts",
        len(p.jobs),
        p.scans[0],
        len(p.drafts),
        len(p.cache),
        len(p.backups),
        p.invalid,
    )


async def command(pilot, msg, cmd):
    if cmd != "/cleanup":
        try:
            text = await asyncio.to_thread(status, pilot.home, cmd == "/health")
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            m.sqlite3.Error,
            m.SQLAlchemyError,
        ):
            text = tr("storage.error")
        await msg.reply_text(text)
        return
    pilot.cleanup_plan = None
    try:
        p = await asyncio.to_thread(m.preview, pilot.home, pilot.owner)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        m.sqlite3.Error,
        m.SQLAlchemyError,
    ):
        await msg.reply_text(tr("storage.error"))
        return
    keyboard = None
    if p.changes or flag(pilot.home, "maintenance_error") == "1":
        nonce = secrets.token_hex(10)
        pilot.cleanup_plan = (nonce, p.token, time.monotonic() + 600)
        keyboard = Keyboard(
            [
                [
                    Button(tr("storage.yes"), callback_data="maint:yes:" + nonce),
                    Button(tr("storage.no"), callback_data="maint:no:" + nonce),
                ]
            ]
        )
    await msg.reply_text(
        tr("storage.preview")
        + "\n"
        + details(p)
        + "\n"
        + tr("storage.rules" if keyboard else "storage.empty"),
        reply_markup=keyboard,
    )


async def confirm(pilot, cb, key):
    choice, _, nonce = key.partition(":")
    pending = getattr(pilot, "cleanup_plan", None)
    if (
        choice not in ("yes", "no")
        or not pending
        or pending[0] != nonce
        or time.monotonic() > pending[2]
    ):
        await cb.answer(tr("storage.stale"))
        return
    pilot.cleanup_plan = None
    await cb.answer()
    if choice == "no":
        await cb.edit_message_text(tr("storage.cancelled"))
        return
    try:
        async with pilot.lock:
            if time.monotonic() > pending[2]:
                raise ValueError("expired")
            result = await asyncio.to_thread(m.execute, pilot.home, pilot.owner, pending[1])
            flag(pilot.home, "maintenance_error", "0")
        text = tr("storage.done") + "\n" + details(result)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        m.sqlite3.Error,
        m.SQLAlchemyError,
    ):
        text = tr("storage.error")
    await cb.edit_message_text(text)


async def automatic(pilot):
    if not pilot.owner or pilot.lock.locked() or flag(pilot.home, "paused") == "1":
        return
    if flag(pilot.home, "maintenance_error") == "1":
        return
    if int(flag(pilot.home, "maintenance_at") or 0) > time.time() - 7 * m.DAY:
        return
    async with pilot.lock:
        try:
            await asyncio.to_thread(m.execute, pilot.home, pilot.owner, automatic=True)
            flag(pilot.home, "maintenance_error", "0")
        except m.Busy:
            return
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            m.sqlite3.Error,
            m.SQLAlchemyError,
        ):
            flag(pilot.home, "maintenance_error", "1")
