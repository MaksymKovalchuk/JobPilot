import re
from html import escape

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard

from .advice import review
from .boards import LOCATED, NAMES, canonical
from .insights import analyse


def excerpt(body):
    start = re.search(
        r"requirements\b|great fit\b|must have\b|вимоги\b|what you.ll need|що ми очікуємо",
        body,
        re.IGNORECASE,
    )
    cut = body[start.start() :] if start else body
    return cut[:500] + ("…" if len(cut) > 500 else "")


def card(row, prefs, english="B1", rate=None, details=False, *, profile=None):
    jid = row["id"]
    status = row["status"]
    body = row["description"]
    place = body.partition("\n")[0][:160] if row["source"] in LOCATED else ""
    a = analyse(row["title"], body, prefs, rate, place=place)
    source = NAMES[row["source"]]
    company = escape((row["company"] or "")[:90])
    lines = [
        f"<b>{escape(row['title'][:150])}</b>",
        (company + "  ·  " if company else "") + source + "  ·  " + a.mode,
    ]
    result = review(row["title"], body, profile, prefs, a, place) if profile else None
    if result:
        english = profile.english
        fit = result.match
        score = f"{fit.technical}%" if fit.technical is not None else "Замало даних"
        lines.append(f"🎯 <b>Техніка · {score}   |   Продукт · {result.product_score}</b>")
        if row.get("points") is not None and fit.technical is not None:
            lines.append(f"📊 Доцільність відгуку · <b>{row['points']}/100</b>")
            if row.get("learned"):
                lines.append(escape(row["learned"]))
        lines.append("→ " + escape(result.advice))
        if not details and result.product:
            lines.append("✓ " + escape(result.product[0][:90]))
        if not details and "Maps" in fit.verify and "картами" not in result.advice:
            lines.append("🔎 Уточнити досвід із картами")
    if status == "review":
        lines.append("🗂 <b>" + escape(a.hidden or "Перевірити фільтр") + "</b>")
    if row["source"] in LOCATED:
        place = body.partition("\n")[0].strip()
        if place and place.casefold() != a.mode.casefold():
            lines.append("📍 " + escape(place[:160]))
    if result:
        checks = result.conditions
        priority = ["низький", "низький", "уточнити", "середній", "високий"][result.priority]
        lines.append("🌍 " + escape(checks.geo))
        lines.append("🛂 " + escape(checks.authorization))
        lines.append("Візове спонсорство · " + checks.visa + "  |  Пріоритет · " + priority)
    elif a.geo:
        lines.append("🌍 " + escape(a.geo))
    lines.append("💶 " + escape(a.money))
    if a.english and (not result or "English " not in result.advice):
        level = a.english[:2]
        alert = (
            level in ("A1", "A2", "B1", "B2", "C1", "C2")
            and level > english
            and "бажано" not in a.english
        )
        lines.append(
            ("⚠️ " if alert else "")
            + "English "
            + escape(a.english)
            + (" · у CV " + escape(english) if alert else "")
        )
    if a.experience:
        lines.append("Досвід · " + escape(a.experience))
    if a.stack:
        lines.extend(["", "<b>" + escape(a.stack) + "</b>"])
    if details:
        if result:
            checks = result.conditions
            if row.get("explanation"):
                lines.extend(
                    [
                        "",
                        "<b>Кар’єрна відповідність</b>",
                        escape(row["explanation"]),
                        "Оцінка за описом вакансії. Пріоритет обмежує бал.",
                    ]
                )
            if result.highlight:
                lines.extend(["", "<b>Що згадати на співбесіді</b>", escape(result.highlight)])
            lines.extend(
                [
                    "",
                    "<b>Умови найму</b>",
                    escape(checks.salary),
                ]
            )
            if checks.constraints:
                lines.append("Звірити · " + escape(" · ".join(checks.constraints)))
            if checks.evidence:
                lines.append("З опису · " + escape(" · ".join(checks.evidence)[:160]))
            lines.extend(["", "<b>Продукт і галузь</b>"])
            if not result.product and not result.missing:
                lines.append("Явних продуктових критеріїв не знайдено.")
            lines.extend("✓ " + escape(x[:95]) for x in result.product)
            if result.missing:
                lines.append("Немає підтвердження · " + escape(", ".join(result.missing)))
            if result.domain:
                lines.append("Галузь · " + escape(", ".join(result.domain)[:140]))
            lines.extend(
                ["", f"<b>Технічні вимоги · {fit.tech_points}/{fit.tech_maximum} балів</b>"]
            )
            for label, items in [
                ("Збігається", [s for s in fit.hits if not s.startswith("English")]),
                (
                    "У профілі не підтверджено",
                    [s for s in fit.verify if not s.startswith("English")],
                ),
                ("Додаткові плюси без балів", fit.extras),
                ("З проєктів", fit.evidence[:3]),
            ]:
                if items:
                    lines.append(label + " · " + escape(", ".join(items)[:230]))
            lines.append("")
        if "sources" in row and "," in row["sources"]:
            lines.append(
                "Джерела · " + ", ".join(dict.fromkeys(NAMES[x] for x in row["sources"].split(",")))
            )
        if a.pay_note:
            lines.append(escape(a.pay_note))
        if a.evidence:
            lines.append("Збіг у тексті · " + escape(a.evidence))
        if not result and not a.geo and row["source"] not in LOCATED:
            lines.append("Країни найму не визначені.")
        if len("\n".join(lines)) < 3300:
            lines.extend(["", "<b>З оголошення</b>", escape(excerpt(body))])

    def button(label, action):
        return Button(label, callback_data=f"{action}:{jid}")

    url = canonical(row["url"])
    links = [button("Згорнути" if details else "Деталі", "brief" if details else "detail")]
    if url:
        links.insert(0, Button("Відкрити ↗", url=url))
    actions = {
        "new": [button("⭐ Зберегти", "save"), button("Пропустити", "skip")],
        "review": [button("↩ Повернути", "restore")],
        "saved": [button("Прибрати зі збережених", "remove")],
        "skipped": [],
    }[status]
    rows = [links, actions] if actions else [links]
    if status in ("new", "saved"):
        rows.append([button("🧠 Глибокий аналіз · Claude", "deep")])
        rows.append(
            [button("📄 Підготувати відгук", "draft"), button("✨ Версія Claude", "rewrite")]
        )
    return "\n".join(lines), Keyboard(rows)
