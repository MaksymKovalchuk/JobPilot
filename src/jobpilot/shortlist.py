"""One owner-only summary per local date. Manual previews never consume it."""

from datetime import datetime
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram.error import TelegramError

from .app import read
from .approvals import transaction
from .i18n import local, tr
from .personal import REASONS, preferences, record, rerank
from .queue import flag, grouped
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
        latest = q("SELECT day,state FROM digests ORDER BY day DESC LIMIT 1").first()
    lines = [
        tr("shortlist.your_preferences_0_roles", count),
        tr("Дві схожі оцінки дають першу поправку. Загальний вплив до ±8 балів."),
    ]
    lines.extend(f"{local(value)} · {weight:+d}" for (_, value), weight in sorted(weights.items()))
    if latest and latest[1] != "sent":
        lines.append(tr("shortlist.delivery_for_0_unconfirmed_check_top", latest[0]))
    rows = []
    for key, title in (("learning", tr("Навчання")), ("daily", tr("Добірка о 09:00 за Мадридом"))):
        on = flag(home, key) != "0"
        lines.append(title + " · " + (tr("увімкнено") if on else tr("вимкнено")))
        rows.append(
            [
                Button(
                    (tr("shortlist.disable") if on else tr("shortlist.enable"))
                    + (tr("навчання") if key == "learning" else tr("добірку")),
                    callback_data=f"tune:{key}:{int(not on)}",
                )
            ]
        )
    lines.append(tr("Пауза /pause зупиняє автоматичні повідомлення. Перегляд зараз — /top."))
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
            await cb.answer(tr("Дія вже неактуальна"))
            return
        await cb.answer(tr("shortlist.saved") + tr(REASONS[value]))
        await cb.edit_message_reply_markup(reply_markup=None)
        return
    if name not in ("learning", "daily") or value not in ("0", "1"):
        await cb.answer(tr("Некоректна дія"))
        return
    with transaction(home, owner) as q:
        q("INSERT OR REPLACE INTO settings VALUES(?,?)", (name, value))
        if name == "learning":
            rerank(q)
    await cb.answer(tr("Збережено"))
    text, keyboard = settings(home, owner)
    await cb.edit_message_text(text, reply_markup=keyboard)


def summary(home):
    rows = grouped(home, "top", 5)
    lines = [tr("⭐ Персональна добірка · до 5 вакансій")]
    buttons = []
    for i, row in enumerate(rows, 1):
        title = " ".join(row["title"].split())[:72]
        company = " ".join((row["company"] or tr("Компанію не вказано")).split())[:42]
        lines.append(
            f"{i}. {company} · {row['points']}/100\n{title}\n{local(row['explanation']).splitlines()[1]}\n{local(row['explanation']).splitlines()[-1]}"
        )
        buttons.append([Button(f"{i} · {company}", callback_data=f"pick:{row['id']}")])
    if not buttons:
        return tr(
            "Поки немає достатньо даних для добірки. Усі нерозглянуті вакансії — /jobs."
        ), None
    lines.append(
        tr("Бали показують доцільність відгуку. Відкрий картку, щоб звірити вимоги та умови.")
    )
    return "\n\n".join(lines), Keyboard(buttons)


async def daily(home, owner, bot, now=None):
    zone = ZoneInfo(read(home)[1].timezone)
    now = (now or datetime.now(zone)).astimezone(zone)
    if not owner or not 9 <= now.hour < 21:
        return
    day = now.date().isoformat()
    with transaction(home, owner) as q:
        if q(
            """SELECT 1 FROM settings WHERE (name='paused' AND value='1') OR
          (name='daily' AND value='0') OR (name='first_day' AND value>=?)""",
            (day,),
        ).scalar():
            return
        if q("SELECT 1 FROM digests WHERE day=?", (day,)).scalar():
            return
    text, keyboard = summary(home)
    if not keyboard:
        return
    with transaction(home, owner) as q:
        if not q("INSERT OR IGNORE INTO digests VALUES(?,'sending')", (day,)).rowcount:
            return
    state = "unknown"
    try:
        await send(bot, owner, text, keyboard)
        state = "sent"
    except TelegramError:
        pass
    finally:
        with transaction(home, owner) as q:
            q("UPDATE digests SET state=? WHERE day=?", (state, day))


def today(home=None):
    return datetime.now(ZoneInfo(read(home)[1].timezone) if home else ZONE).date().isoformat()
