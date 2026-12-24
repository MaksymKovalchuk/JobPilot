"""Explainable local ranking. Feedback never changes skills, eligibility or approval."""

import hashlib
import json
import re
from collections import Counter

from .career import ALL_TRACKS as TRACKS
from .career import best
from .i18n import stored

REASONS = {
    "stack": "feedback.reason.stack",
    "mode": "feedback.reason.mode",
    "geo": "feedback.reason.geo",
    "pay": "feedback.reason.pay",
    "role": "feedback.reason.role",
    "domain": "feedback.reason.domain",
    "company": "feedback.reason.company",
    "duplicate": "feedback.reason.duplicate",
    "neutral": "feedback.reason.neutral",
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
    context = stored("tag.client") if client else stored("tag.own") if own else ""
    company_fit = (
        stored("personal.product_and_industry_match")
        if fintech and own and not client
        else stored("personal.matches_your_experience")
        if fintech or (own and (cross or ownership))
        else stored("personal.verify_product_impact")
    )
    company_note = stored("score.company", context or stored("score.company_unknown"), company_fit)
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
        "company": "client" if client else "own" if own else "",
        "mode": a.mode if a.mode in ("Remote", "Hybrid", "On-site") else "",
        "geo": "relocation"
        if checks.location_rank < 0
        else "eligible_region"
        if checks.location_rank > 0
        else "",
        "pay": "undisclosed" if not a.salary_listed else "",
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
            warnings.append(stored("personal.react_native_unconfirmed"))
            penalty += 6
    if result.native_required:
        warnings.append(stored("personal.native_experience_required"))
        penalty += 7
    base = max(0, base - penalty)
    if checks.location_rank < 0:
        warnings.append(stored("personal.check_location"))
    reasons = []
    if expanded:
        reasons.append(track.name + " · " + str(focus_points) + "/8")
        warnings.extend(
            g for g in result.match.verify if not g.startswith("English ") and g not in warnings
        )
    if product:
        reasons.append("Product Engineer")
    if ownership:
        reasons.append(stored("personal.product_ownership_or_discovery"))
    if cross:
        reasons.append(stored("personal.pm_design_or_ux"))
    if fintech:
        reasons.append(stored("personal.fintech_experience"))
    if context:
        reasons.append(context)
    if not reasons:
        reasons.append(
            stored("personal.limited_product_role_details") if result.mobile else result.role
        )
    if warnings:
        reasons.append("⚠ " + ", ".join(warnings))
    level = (
        stored("personal.high")
        if growth >= 14
        else stored("personal.medium")
        if growth >= 5
        else stored("personal.unclear")
    )
    broad = expanded or not result.mobile
    cap = (0, 44, 79, 95, 100)[result.priority]
    lines = [
        stored("score.track" if broad else "score.product", level),
        ", ".join(reasons),
        stored(
            "score.track_detail" if broad else "score.product_detail",
            round((tech or 0) * 0.45),
            growth,
            geo,
            domain_points,
            4 * (a.pay_state == "match") + 3 * (a.mode == "Remote"),
        ),
        company_note,
    ]
    if penalty:
        lines.append(stored("score.unconfirmed", penalty))
    lines.extend([stored("score.base", base, cap), f"{checks.geo[:80]} · {a.mode}"])
    explanation = "\n".join(lines)
    q(
        """INSERT INTO recommendations(job_id,family,tier,base,points,tags,explanation) VALUES(?,?,?,?,?,?,?)
    ON CONFLICT(job_id) DO UPDATE SET family=excluded.family,tier=excluded.tier,base=excluded.base,tags=excluded.tags,explanation=excluded.explanation""",
        (jid, family(post), result.priority, base, 0, json.dumps(tags), explanation),
    )


TAG_LABELS = {
    ("company", "client"): "tag.client",
    ("company", "own"): "tag.own",
    ("geo", "relocation"): "tag.relocation",
    ("geo", "eligible_region"): "tag.region",
    ("pay", "undisclosed"): "tag.undisclosed",
}
OLD_TAGS = {(k, stored(label)): code for (k, code), label in TAG_LABELS.items()}


def normalized_tags(raw):
    return {k: OLD_TAGS.get((k, v), v) for k, v in json.loads(raw).items()}


def tag_label(k, v):
    return stored(TAG_LABELS[k, v]) if (k, v) in TAG_LABELS else v


def preferences(q):
    counter = Counter()
    seen = set()
    for group, raw, reason in q(
        "SELECT family,tags,reason FROM feedback ORDER BY seq DESC LIMIT 100"
    ):
        if group in seen:
            continue
        seen.add(group)
        for key, value in normalized_tags(raw).items():
            if not value:
                continue
            if reason == "saved" and key in ("stack", "role", "domain", "mode", "company"):
                counter[key, value] += 1
            elif key == reason and not (key == "geo" and value != "relocation"):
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
        tags = normalized_tags(raw)
        # User interest orders tied scores without changing skill coverage or eligibility.
        interest = next((t.priority for t in TRACKS.values() if t.name == tags.get("role")), 0)
        parts = [(tag_label(k, v), weights[k, v]) for k, v in tags.items() if (k, v) in weights]
        adjustment = max(-8, min(8, sum(x for _, x in parts)))
        cap = (0, 44, 79, 95, 100)[tier]
        points = min(cap, max(0, base + adjustment))
        delta = points - min(base, cap)
        why = (stored("score.adjustment", delta) + ", ".join(v for v, _ in parts)) if delta else ""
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
