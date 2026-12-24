"""Owner-only recruiting journal. Never changes delivery or sends anything to employers."""

import time
from enum import StrEnum

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram.error import TelegramError

from .applications import STATUS
from .approvals import transaction
from .i18n import tr
from .review_ui import deadline, send


class Stage(StrEnum):
    APPLIED = "applied"
    REPLY = "reply"
    INTERVIEW = "interview"
    OFFER = "offer"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"


STAGES = {state: f"tracking.stage.{state.value}" for state in Stage}
ACTIVE = {Stage.APPLIED, Stage.REPLY, Stage.INTERVIEW}
SELECT = """SELECT a.id AS app,a.state,a.updated,a.http_status,
json_extract(b.payload,'$.recipient') AS company,json_extract(b.payload,'$.title') AS title,
p.id,p.stage,p.due,p.reminder,p.changed FROM applications a JOIN approvals b ON a.approval=b.token
LEFT JOIN progress p ON p.id=(SELECT max(id) FROM progress WHERE application=a.id)
WHERE b.owner=? """


def change(home, owner, event, action):
    with transaction(home, owner) as q:
        row = (
            q(SELECT + " AND p.id=? AND a.state IN ('received','reported')", (str(owner), event))
            .mappings()
            .first()
        )
        if not row or row["reminder"] == "sending":
            raise ValueError("expired")
        current = row["stage"]
        now = int(time.time())
        stage = Stage(action) if action in STAGES else current
        due = None
        if action in ("later", "off") and current in ACTIVE:
            if action == "later":
                due = now + 3 * 86400
        elif action not in STAGES or stage == current:
            raise ValueError("invalid stage")
        elif stage == "applied":
            due = now + 7 * 86400
        q(
            "INSERT INTO progress(application,stage,changed,due,reminder) VALUES(?,?,?,?,?)",
            (row["app"], stage, now, due, "pending" if due else None),
        )
        return stage


def render(row):
    text = f"{row['company'][:45]} · {row['title'][:85]}\n{tr(STATUS[row['state']])} · {deadline(row['updated'])}"
    if row["http_status"]:
        text += f" · HTTP {row['http_status']}"
    stage = row["stage"]
    if not stage:
        return text, None
    text += tr("tracking.stage") + tr(STAGES[stage])

    def button(label, action):
        return Button(label, callback_data=f"track:{row['id']}:{action}")

    buttons = [button(tr(label), code) for code, label in STAGES.items() if code != stage]
    lines = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    if stage in ACTIVE:
        if row["reminder"] == "pending":
            text += tr("tracking.remind") + deadline(row["due"])
        elif row["reminder"] in ("unknown", "sending"):
            text += tr("tracking.reminder_delivery_unconfirmed")
        lines.append(
            [button(tr("tracking.in_3_days"), "later"), button(tr("tracking.no_reminder"), "off")]
        )
    return text, Keyboard(lines)


async def history(home, bot, owner, page=0):
    with transaction(home, owner) as q:
        rows = (
            q(
                SELECT
                + " ORDER BY coalesce(p.changed,a.updated) DESC,a.rowid DESC LIMIT 5 OFFSET ?",
                (str(owner), page * 4),
            )
            .mappings()
            .all()
        )
    if not rows:
        await send(bot, owner, tr("tracking.no_applications_start_with_jobs"))
        return
    await send(
        bot,
        owner,
        tr("tracking.my_applications_buttons_update_local_records_only"),
    )
    for row in rows[:4]:
        await send(bot, owner, *render(row))
    if len(rows) > 4:
        await send(
            bot,
            owner,
            tr("tracking.next_applications"),
            Keyboard([[Button(tr("navigation.next"), callback_data=f"journal:{page + 1}")]]),
        )


async def callback(home, bot, owner, cb, verb, key):
    number, _, action = key.partition(":")
    if not number.isascii() or not number.isdigit() or len(number) > 12:
        await cb.answer(tr("bot.invalid_action"))
        return
    if verb == "journal":
        await cb.answer()
        await history(home, bot, owner, int(number))
        return
    try:
        stage = change(home, owner, int(number), action)
    except ValueError:
        await cb.answer(tr("tracking.refresh_applications"))
        return
    await cb.answer(tr("tracking.saved") + tr(STAGES[stage]))
    with transaction(home, owner) as q:
        row = (
            q(
                SELECT + " AND a.id=(SELECT application FROM progress WHERE id=?)",
                (str(owner), int(number)),
            )
            .mappings()
            .one()
        )
    text, kb = render(row)
    await cb.edit_message_text(text, reply_markup=kb)


async def remind(home, bot, owner):
    with transaction(home, owner) as q:
        row = (
            q(
                SELECT
                + """ AND p.reminder='pending' AND p.due<=?
        AND a.state IN ('received','reported') AND p.stage IN ('applied','reply','interview')
        ORDER BY p.due LIMIT 1""",
                (str(owner), int(time.time())),
            )
            .mappings()
            .first()
        )
        if not row:
            return
        q("UPDATE progress SET reminder='sending' WHERE id=?", (row["id"],))
    state = "unknown"
    try:
        text, kb = render({**row, "reminder": None})
        await send(
            bot,
            owner,
            tr("tracking.check_whether_it_s_time_to_follow_up_with_the_") + text,
            kb,
        )
        state = "sent"
    except TelegramError:
        pass
    finally:
        with transaction(home, owner) as q:
            q("UPDATE progress SET reminder=? WHERE id=?", (state, row["id"]))


def stats(home, owner):
    with transaction(home, owner) as q:
        jobs = dict(q("SELECT status,count(*) FROM jobs GROUP BY status").all())
        recent = q("SELECT count(*) FROM jobs WHERE created_at>=datetime('now','-7 days')").scalar()
        sources = q(
            "SELECT source,count(distinct job_id) FROM source_posts GROUP BY source ORDER BY 2 DESC"
        ).all()
        apps = q(SELECT, (str(owner),)).mappings().all()
        sent = [r for r in apps if r["stage"]]
        pending = sum(r["reminder"] == "pending" for r in sent)
        stages = " · ".join(
            f"{tr(label)} {sum(r['stage'] == k for r in sent)}" for k, label in STAGES.items()
        )
        interviews = q(
            """SELECT count(DISTINCT p.application) FROM progress p JOIN applications a ON p.application=a.id
         JOIN approvals b ON b.token=a.approval WHERE b.owner=? AND p.stage='interview'""",
            (str(owner),),
        ).scalar()
        cost = q(
            "SELECT count(*),coalesce(sum(usd),0),count(*)-count(usd) FROM usage_log WHERE started>=unixepoch('now','start of day')"
        ).one()
        scan = q("SELECT sources,errors,listings,fresh FROM scans ORDER BY id DESC LIMIT 1").first()
    rate = f"{interviews / len(sent):.0%}" if sent else "—"
    lines = [
        tr("tracking.jobpilot_all_time"),
        tr("tracking.listings_0_past_7_days_1", sum(jobs.values()), recent),
        tr(
            "tracking.new_0_saved_1_skipped_2_hidden_3",
            jobs.get("new", 0),
            jobs.get("saved", 0),
            jobs.get("skipped", 0),
            jobs.get("review", 0),
        ),
        tr("tracking.sources") + (" · ".join(f"{s} {n}" for s, n in sources) or "—"),
    ]
    if scan:
        lines.append(
            tr(
                "tracking.last_scan_feeds_0_errors_1_entries_2_new_in_jo",
                scan[0],
                scan[1],
                scan[2],
                scan[3],
            )
        )
    lines.extend(
        [
            "",
            tr("tracking.applied_0_to_interview_1_2", len(sent), interviews, rate),
            stages,
            tr(
                "tracking.reminders_scheduled_0_uncertain_submissions_1",
                pending,
                sum(r["state"] == "unknown" for r in apps),
            ),
            "",
            tr(
                "tracking.claude_today_utc_0_10_attempts_cli_estimate_1_",
                cost[0],
                f"{cost[1]:.3f}",
                cost[2],
            ),
        ]
    )
    return "\n".join(lines)
