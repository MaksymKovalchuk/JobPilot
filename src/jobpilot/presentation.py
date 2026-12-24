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
        score = (
            f"{fit.technical}%" if fit.technical is not None else tr("presentation.limited_data")
        )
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
        if (
            not details
            and "Maps" in fit.verify
            and tr("advice.maps_experience") not in result.advice
        ):
            lines.append(tr("presentation.verify_maps_experience"))
    if status == "review":
        lines.append(
            "🗂 <b>" + escape(local(a.hidden or "") or tr("presentation.check_filter")) + "</b>"
        )
    if row["source"] in LOCATED:
        place = body.partition("\n")[0].strip()
        if place and place.casefold() != a.mode.casefold():
            lines.append("📍 " + escape(place[:160]))
    if result:
        checks = result.conditions
        priority = [
            tr("presentation.low"),
            tr("presentation.low"),
            tr("presentation.verify_2"),
            tr("personal.medium"),
            tr("personal.high"),
        ][result.priority]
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
            and not a.english_optional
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
                        tr("presentation.b_career_fit_b"),
                        escape(local(row["explanation"])),
                        tr("presentation.based_on_the_listing_priority_caps_the"),
                    ]
                )
            if result.highlight:
                lines.extend(
                    ["", tr("presentation.b_interview_talking_points_b"), escape(result.highlight)]
                )
            lines.extend(
                [
                    "",
                    tr("presentation.b_hiring_terms_b"),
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
            lines.extend(["", tr("presentation.b_product_and_industry_b")])
            if not result.product and not result.missing:
                lines.append(tr("presentation.no_clear_product_criteria_found"))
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
                (tr("presentation.matches"), [s for s in fit.hits if not s.startswith("English")]),
                (
                    tr("presentation.unconfirmed_in_profile"),
                    [s for s in fit.verify if not s.startswith("English")],
                ),
                (tr("presentation.optional_unscored"), fit.extras),
                (tr("presentation.project_evidence"), fit.evidence[:3]),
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
                + ", ".join(dict.fromkeys(tr(NAMES[x]) for x in row["sources"].split(",")))
            )
        if a.pay_note:
            lines.append(escape(local(a.pay_note)))
        if a.evidence:
            lines.append(tr("presentation.text_match") + escape(a.evidence))
        if not result and not a.geo and row["source"] not in LOCATED:
            lines.append(tr("presentation.hiring_countries_unknown"))
        if len("\n".join(lines)) < 3300:
            lines.extend(["", tr("presentation.b_from_the_posting_b"), escape(excerpt(body))])

    def button(label, action):
        return Button(label, callback_data=f"{action}:{jid}")

    url = canonical(row["url"])
    links = [
        button(
            tr("presentation.collapse") if details else tr("presentation.details"),
            "brief" if details else "detail",
        )
    ]
    if url:
        links.insert(0, Button(tr("presentation.open"), url=url))
    actions = {
        "new": [button(tr("presentation.save"), "save"), button(tr("presentation.skip"), "skip")],
        "review": [button(tr("presentation.restore"), "restore")],
        "saved": [button(tr("presentation.remove_from_saved"), "remove")],
        "skipped": [],
    }[status]
    rows = [links, actions] if actions else [links]
    if status in ("new", "saved"):
        rows.append([button(tr("sem.deep"), "deep"), button(tr("sem.similar"), "similar")])
        rows.append(
            [
                button(tr("presentation.prepare_application"), "draft"),
                button(tr("presentation.claude_draft"), "rewrite"),
            ]
        )
    return "\n".join(lines), Keyboard(rows)
