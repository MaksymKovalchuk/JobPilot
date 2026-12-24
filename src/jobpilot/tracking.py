"""Owner-only recruiting journal. Never changes delivery or sends anything to employers."""

import time

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram.error import TelegramError

from .applications import STATUS
from .approvals import transaction
from .review_ui import deadline, send

STAGES = {
    "applied": "Подано",
    "reply": "Відповідь",
    "interview": "Співбесіда",
    "offer": "Офер",
    "declined": "Відмова",
    "withdrawn": "Відкликано",
}
ACTIVE = {"applied", "reply", "interview"}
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
        stage = action if action in STAGES else current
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
    text = f"{row['company'][:45]} · {row['title'][:85]}\n{STATUS[row['state']]} · {deadline(row['updated'])}"
    if row["http_status"]:
        text += f" · HTTP {row['http_status']}"
    stage = row["stage"]
    if not stage:
        return text, None
    text += "\nЕтап · " + STAGES[stage]

    def button(label, action):
        return Button(label, callback_data=f"track:{row['id']}:{action}")

    buttons = [button(label, code) for code, label in STAGES.items() if code != stage]
    lines = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    if stage in ACTIVE:
        if row["reminder"] == "pending":
            text += "\nНагадати · " + deadline(row["due"])
        elif row["reminder"] in ("unknown", "sending"):
            text += "\nДоставка нагадування не підтверджена."
        lines.append([button("⏰ Через 3 дні", "later"), button("Без нагадування", "off")])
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
        await send(bot, owner, "Заявок немає. Почни з /jobs.")
        return
    await send(
        bot,
        owner,
        "Мої заявки · кнопки змінюють лише локальні позначки. Роботодавці не отримують повідомлень.",
    )
    for row in rows[:4]:
        await send(bot, owner, *render(row))
    if len(rows) > 4:
        await send(
            bot,
            owner,
            "Наступні заявки",
            Keyboard([[Button("Далі", callback_data=f"journal:{page + 1}")]]),
        )


async def callback(home, bot, owner, cb, verb, key):
    number, _, action = key.partition(":")
    if not number.isascii() or not number.isdigit() or len(number) > 12:
        await cb.answer("Некоректна дія")
        return
    if verb == "journal":
        await cb.answer()
        await history(home, bot, owner, int(number))
        return
    try:
        stage = change(home, owner, int(number), action)
    except ValueError:
        await cb.answer("Онови /applications")
        return
    await cb.answer("Збережено · " + STAGES[stage])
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
            "⏰ Перевір, чи час написати рекрутеру. Це нагадування лише для тебе.\n" + text,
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
            f"{label} {sum(r['stage'] == k for r in sent)}" for k, label in STAGES.items()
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
        "📊 JobPilot · за весь час",
        f"Оголошень {sum(jobs.values())} · за 7 днів +{recent}",
        f"Нові {jobs.get('new', 0)} · збережені {jobs.get('saved', 0)} · пропущені {jobs.get('skipped', 0)} · приховані {jobs.get('review', 0)}",
        "Джерела · " + (" · ".join(f"{s} {n}" for s, n in sources) or "—"),
    ]
    if scan:
        lines.append(
            f"Останній пошук · стрічок {scan[0]}, помилок {scan[1]}, записів {scan[2]}, нових у /jobs {scan[3]}"
        )
    lines.extend(
        [
            "",
            f"Подано {len(sent)} · до співбесіди {interviews} ({rate})",
            stages,
            f"Нагадувань заплановано {pending} · невизначених подач {sum(r['state'] == 'unknown' for r in apps)}",
            "",
            f"Claude сьогодні (UTC) · {cost[0]}/10 спроб · оцінка CLI ${cost[1]:.3f} · без оцінки {cost[2]}",
        ]
    )
    return "\n".join(lines)
