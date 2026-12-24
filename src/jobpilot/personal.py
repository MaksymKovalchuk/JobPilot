"""Explainable local ranking. Feedback never changes skills, eligibility or approval."""

import hashlib
import json
import re
from collections import Counter

from .career import ALL_TRACKS as TRACKS
from .career import best

REASONS = {
    "stack": "Стек",
    "mode": "Формат роботи",
    "geo": "Локація",
    "pay": "Оплату не вказано",
    "role": "Тип ролі",
    "domain": "Галузь",
    "company": "Тип компанії",
    "duplicate": "Дублікат",
    "neutral": "Без оцінки",
}
PRODUCT_TITLE = r"\bproduct (?:software )?engineer(?:ing)?\b|\bпродуктов\w+ (?:інженер|розробник)"
MOBILE = r"\b(?:flutter|dart|ios|android|react native|mobile apps?|mobile development|mobile engineer\w*|mobile product|мобільн\w+ застосунк\w*)\b"


def adjacent(title, body):
    if not re.search(PRODUCT_TITLE, title, re.IGNORECASE):
        return False
    if re.search(
        r"\b(?:backend|infrastructure|hardware|desktop|web only|data platform)\b",
        title,
        re.IGNORECASE,
    ):
        return False
    return bool(
        re.search(MOBILE, title + " " + body, re.IGNORECASE)
        or re.search(r"\bmobile\b", title, re.IGNORECASE)
    )


def family(post):
    title = re.sub(
        r"(?:\s+\|\s+(?:US|USA|Canada|UK|United States|Remote|Europe|EMEA|Germany|Spain|France|Australia|Poland|Netherlands))+$",
        "",
        post.title,
        flags=re.IGNORECASE,
    )
    _, sep, body = post.body.partition("\n")
    if not post.company or not sep or len(body) < 300:
        return post.source + ":" + post.key
    return hashlib.sha256(
        "\n".join((post.company, title, body[:1200])).casefold().encode()
    ).hexdigest()


def measure(q, jid, post, a, result):
    title = post.title
    tech = result.match.technical
    checks = result.conditions
    skills = set(result.match.hits + result.match.verify)
    track, focus_points = best(result.tracks, result.match.hits)
    product = adjacent(title, post.body)
    expanded = track and track not in (TRACKS["mobile_product"], TRACKS["flutter"])
    ownership = bool(result.requested & {"Ownership", "Discovery"})
    cross = bool(result.requested & {"Collaboration", "UX"})
    fintech = bool(result.domain)
    client = bool(
        re.search(
            r"\b(?:our client|for a client|staff augmentation|outstaffing|outsourcing|для клієнта|наш клієнт)\b",
            post.body,
            re.IGNORECASE,
        )
    )
    own = bool(
        re.search(
            r"\b(?:our (?:own )?(?:mobile )?(?:product|app|platform)|in.house product|product.led company|продуктова компанія|власний продукт)\b",
            post.body,
            re.IGNORECASE,
        )
    )
    context = "проєкт клієнта" if client else "власний продукт" if own else ""
    company_fit = (
        "збіг за продуктом і галуззю"
        if fintech and own and not client
        else "є збіг із твоїм досвідом"
        if fintech or (own and (cross or ownership))
        else "уточнити вплив на продукт"
    )
    company_note = f"Компанія · {context or 'тип не вказаний'} · {company_fit}"
    domain_points = 5 * fintech + 3 * (own and not client)

    stack = (
        "Flutter"
        if "Flutter" in skills or "flutter" in title.lower()
        else "React Native"
        if "React Native" in skills
        else "Native"
        if skills & {"Swift", "Kotlin", "SwiftUI", "Jetpack Compose"}
        else ""
    )
    if not track and not result.mobile:
        stack = next(iter(result.match.hits), "")
    if expanded:
        stack = next((s for s in track.focus if s in skills), stack)
    tags = {
        "role": track.name
        if track
        else result.role
        if not result.mobile
        else "Product Engineer"
        if product
        else "Mobile",
        "stack": stack,
        "domain": "FinTech" if fintech else "",
        "company": context,
        "mode": a.mode if a.mode in ("Remote", "Hybrid", "On-site") else "",
        "geo": "релокація"
        if checks.location_rank < 0
        else "регіон підходить"
        if checks.location_rank > 0
        else "",
        "pay": "оплата не вказана" if not a.salary_listed else "",
    }
    growth = 8 * product + 9 * ownership + 5 * cross + 3 * bool(result.product)
    if expanded or not result.mobile:
        evidenced = result.evidenced
        growth = (
            focus_points
            + 9 * bool({"Ownership", "Discovery"} & evidenced)
            + 5 * bool({"Collaboration", "UX"} & evidenced)
            + 3 * bool(result.product)
        )
    geo = {-1: 0, 0: 5, 1: 11, 2: 15}[checks.location_rank]
    base = (
        round((tech or 0) * 0.45)
        + growth
        + geo
        + domain_points
        + 4 * (a.pay_state == "match")
        + 3 * (a.mode == "Remote")
    )
    warnings = []
    penalty = 0
    for gap in result.match.verify:
        if gap.startswith("English "):
            warnings.append(gap)
            penalty += 16 if re.search(r"C[12]", gap) else 7
        if gap == "React Native" and re.search("react native", title, re.IGNORECASE):
            warnings.append("React Native не підтверджено")
            penalty += 6
    if result.native_required:
        warnings.append("потрібен нативний досвід")
        penalty += 7
    base = max(0, base - penalty)
    if checks.location_rank < 0:
        warnings.append("звірити локацію")
    reasons = []
    if expanded:
        reasons.append(track.name + " · " + str(focus_points) + "/8")
        warnings.extend(
            g for g in result.match.verify if not g.startswith("English ") and g not in warnings
        )
    if product:
        reasons.append("Product Engineer")
    if ownership:
        reasons.append("відповідальність за продукт або дослідження")
    if cross:
        reasons.append("PM, дизайн або UX")
    if fintech:
        reasons.append("фінтех із твого досвіду")
    if context:
        reasons.append(context)
    if not reasons:
        reasons.append("мало даних про продуктову роль" if result.mobile else result.role)
    if warnings:
        reasons.append("⚠ " + ", ".join(warnings))
    level = "високий" if growth >= 14 else "середній" if growth >= 5 else "неочевидний"
    explanation = (
        f"Перехід у Product Engineering · {level}\n"
        + ", ".join(reasons)
        + f"\nТехніка {round((tech or 0) * 0.45)}/45 · продукт {growth}/25 · географія {geo}/15 · компанія й галузь {domain_points}/8 · оплата й формат {4 * (a.pay_state == 'match') + 3 * (a.mode == 'Remote')}/7"
    )
    if expanded or not result.mobile:
        explanation = explanation.replace(
            "Перехід у Product Engineering", "Напрям і продукт"
        ).replace("· продукт ", "· напрям і продукт ")
    cap = (0, 44, 79, 95, 100)[result.priority]
    explanation += (
        "\n"
        + company_note
        + (f"\nНепідтверджені вимоги −{penalty}" if penalty else "")
        + f"\nБаза {base} · межа за пріоритетом {cap}"
        + f"\n{checks.geo[:80]} · {a.mode}"
    )
    q(
        """INSERT INTO recommendations(job_id,family,tier,base,points,tags,explanation) VALUES(?,?,?,?,?,?,?)
    ON CONFLICT(job_id) DO UPDATE SET family=excluded.family,tier=excluded.tier,base=excluded.base,tags=excluded.tags,explanation=excluded.explanation""",
        (jid, family(post), result.priority, base, 0, json.dumps(tags), explanation),
    )


def preferences(q):
    counter = Counter()
    seen = set()
    for group, raw, reason in q(
        "SELECT family,tags,reason FROM feedback ORDER BY seq DESC LIMIT 100"
    ):
        if group in seen:
            continue
        seen.add(group)
        for key, value in json.loads(raw).items():
            if not value:
                continue
            if reason == "saved" and key in ("stack", "role", "domain", "mode", "company"):
                counter[key, value] += 1
            elif key == reason and not (key == "geo" and value != "релокація"):
                counter[key, value] -= 1
    return {k: max(-4, min(4, v)) for k, v in counter.items() if abs(v) >= 2}


def rerank(q):
    weights = (
        preferences(q)
        if q("SELECT value FROM settings WHERE name='learning'").scalar() != "0"
        else {}
    )
    for jid, tier, base, raw in q(
        "SELECT job_id,tier,base,tags FROM recommendations JOIN delivery USING(job_id)"
    ).all():
        tags = json.loads(raw)
        # User interest orders tied scores without changing skill coverage or eligibility.
        interest = next((t.priority for t in TRACKS.values() if t.name == tags.get("role")), 0)
        parts = [(v, weights[k, v]) for k, v in tags.items() if (k, v) in weights]
        adjustment = max(-8, min(8, sum(x for _, x in parts)))
        cap = (0, 44, 79, 95, 100)[tier]
        points = min(cap, max(0, base + adjustment))
        delta = points - min(base, cap)
        why = (f"Вибір {delta:+d} · " + ", ".join(v for v, _ in parts)) if delta else ""
        q("UPDATE recommendations SET points=?,learned=? WHERE job_id=?", (points, why, jid))
        q(
            "UPDATE delivery SET priority=? WHERE job_id=?",
            (tier * 100000 + points * 500 + interest * 100 + min(base, 99), jid),
        )


def record(q, jid, reason):
    if q("SELECT value FROM settings WHERE name='learning'").scalar() == "0":
        q("DELETE FROM feedback WHERE job_id=?", (jid,))
        return
    q(
        """INSERT OR REPLACE INTO feedback(job_id,family,tags,reason,seq)
        SELECT job_id,family,tags,?,(SELECT coalesce(max(seq),0)+1 FROM feedback)
        FROM recommendations WHERE job_id=?""",
        (reason, jid),
    )
    rerank(q)
