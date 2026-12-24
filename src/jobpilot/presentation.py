import re
from html import escape

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard

from .advice import review
from .boards import LOCATED, NAMES, canonical
from .career import ALL_TRACKS as TRACKS
from .career import best
from .i18n import local, tr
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
    source = tr(NAMES[row["source"]])
    company = escape((row["company"] or "")[:90])
    lines = [
        f"<b>{escape(row['title'][:150])}</b>",
        (company + "  ·  " if company else "") + source + "  ·  " + local(a.mode),
    ]
    result = review(row["title"], body, profile, prefs, a, place) if profile else None
    if result:
        english = profile.english
        fit = result.match
        if profile.vocabulary:
            custom = [s for s in fit.hits + fit.verify if s in profile.vocabulary]
            a.stack = " · ".join(dict.fromkeys(custom + a.stack.split(" · "))).strip(" ·")[:220]
        track, _ = best(result.tracks, fit.hits)
        if track:
            lines.append("🧭 " + track.name + " · " + tr("career.priority." + str(track.priority)))
            if details and len(result.tracks) > 1:
                lines.append(
                    tr("career.also")
                    + ", ".join(TRACKS[k].name for k in result.tracks if TRACKS[k] != track)
                )
        score = f"{fit.technical}%" if fit.technical is not None else tr("Замало даних")
        lines.append(tr("presentation.b_technical_fit_0_product_1_b", score, result.product_score))
        if row.get("points") is not None and fit.technical is not None:
            lines.append(tr("presentation.application_score_b_0_100_b", row["points"]))
            if row.get("learned"):
                lines.append(escape(local(row["learned"])))
        lines.append("→ " + escape(local(result.advice)))
        if track and not details:
            gaps = [s for s in fit.verify if not s.startswith("English") and s not in result.advice]
            if gaps:
                lines.append("🔎 " + escape(local(", ".join(gaps[:3]))))
        if not details and result.product:
            lines.append("✓ " + escape(local(result.product[0][:90])))
        if not details and "Maps" in fit.verify and "картами" not in result.advice:
            lines.append(tr("🔎 Уточнити досвід із картами"))
    if status == "review":
        lines.append("🗂 <b>" + escape(local(a.hidden or "") or tr("Перевірити фільтр")) + "</b>")
    if row["source"] in LOCATED:
        place = body.partition("\n")[0].strip()
        if place and place.casefold() != a.mode.casefold():
            lines.append("📍 " + escape(place[:160]))
    if result:
        checks = result.conditions
        priority = [tr("низький"), tr("низький"), tr("уточнити"), tr("середній"), tr("високий")][
            result.priority
        ]
        lines.append("🌍 " + escape(local(checks.geo)))
        lines.append("🛂 " + escape(local(checks.authorization)))
        lines.append(
            tr("presentation.visa_sponsorship")
            + local(checks.visa)
            + tr("presentation.priority")
            + priority
        )
    elif a.geo:
        lines.append("🌍 " + escape(local(a.geo)))
    lines.append("💶 " + escape(local(a.money)))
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
            + escape(local(a.english))
            + (tr("presentation.cv") + escape(english) if alert else "")
        )
    if a.experience:
        lines.append(tr("presentation.experience") + escape(local(a.experience)))
    if a.stack:
        lines.extend(["", "<b>" + escape(a.stack) + "</b>"])
    if details:
        if result:
            checks = result.conditions
            if row.get("explanation"):
                lines.extend(
                    [
                        "",
                        tr("<b>Кар’єрна відповідність</b>"),
                        escape(local(row["explanation"])),
                        tr("Оцінка за описом вакансії. Пріоритет обмежує бал."),
                    ]
                )
            if result.highlight:
                lines.extend(["", tr("<b>Що згадати на співбесіді</b>"), escape(result.highlight)])
            lines.extend(
                [
                    "",
                    tr("<b>Умови найму</b>"),
                    escape(local(checks.salary)),
                ]
            )
            if checks.constraints:
                lines.append(
                    tr("presentation.verify") + escape(local(" · ".join(checks.constraints)))
                )
            if checks.evidence:
                lines.append(
                    tr("presentation.from_listing") + escape(" · ".join(checks.evidence)[:160])
                )
            lines.extend(["", tr("<b>Продукт і галузь</b>")])
            if not result.product and not result.missing:
                lines.append(tr("Явних продуктових критеріїв не знайдено."))
            lines.extend("✓ " + escape(local(x[:95])) for x in result.product)
            if result.missing:
                lines.append(
                    tr("presentation.unconfirmed") + escape(local(", ".join(result.missing)))
                )
            if result.domain:
                lines.append(tr("presentation.industry") + escape(", ".join(result.domain)[:140]))
            lines.extend(
                [
                    "",
                    tr(
                        "presentation.b_technical_requirements_0_1_points_b",
                        fit.tech_points,
                        fit.tech_maximum,
                    ),
                ]
            )
            for label, items in [
                (tr("Збігається"), [s for s in fit.hits if not s.startswith("English")]),
                (
                    tr("У профілі не підтверджено"),
                    [s for s in fit.verify if not s.startswith("English")],
                ),
                (tr("Додаткові плюси без балів"), fit.extras),
                (tr("З проєктів"), fit.evidence[:3]),
            ]:
                if items:
                    lines.append(
                        label
                        + " · "
                        + escape(
                            local(", ".join(items)[:230])
                            if items != fit.evidence[:3]
                            else ", ".join(items)[:230]
                        )
                    )
            lines.append("")
        if "sources" in row and "," in row["sources"]:
            lines.append(
                tr("presentation.sources")
                + ", ".join(dict.fromkeys(NAMES[x] for x in row["sources"].split(",")))
            )
        if a.pay_note:
            lines.append(escape(local(a.pay_note)))
        if a.evidence:
            lines.append(tr("presentation.text_match") + escape(a.evidence))
        if not result and not a.geo and row["source"] not in LOCATED:
            lines.append(tr("Країни найму не визначені."))
        if len("\n".join(lines)) < 3300:
            lines.extend(["", tr("<b>З оголошення</b>"), escape(excerpt(body))])

    def button(label, action):
        return Button(label, callback_data=f"{action}:{jid}")

    url = canonical(row["url"])
    links = [button(tr("Згорнути") if details else tr("Деталі"), "brief" if details else "detail")]
    if url:
        links.insert(0, Button(tr("Відкрити ↗"), url=url))
    actions = {
        "new": [button(tr("⭐ Зберегти"), "save"), button(tr("Пропустити"), "skip")],
        "review": [button(tr("↩ Повернути"), "restore")],
        "saved": [button(tr("Прибрати зі збережених"), "remove")],
        "skipped": [],
    }[status]
    rows = [links, actions] if actions else [links]
    if status in ("new", "saved"):
        rows.append([button(tr("sem.deep"), "deep"), button(tr("sem.similar"), "similar")])
        rows.append(
            [
                button(tr("📄 Підготувати відгук"), "draft"),
                button(tr("✨ Версія Claude"), "rewrite"),
            ]
        )
    return "\n".join(lines), Keyboard(rows)
