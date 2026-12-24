"""Only public taxonomy labels go to Claude. Candidate evidence stays local."""

import hashlib
import json
import re
import subprocess
from threading import Lock

from pydantic import Field, field_validator

from . import editor
from .advice import DOMAINS, PRODUCT, review
from .app import read
from .boards import LOCATED
from .i18n import language, local, tr
from .insights import analyse, fx
from .matching import groups, sections
from .profile import Strict
from .queue import flag, lookup
from .skills import RULES

MODEL = "sonnet"
LOCK = Lock()
CONTEXT = {
    "Senior": r"senior|staff|principal|lead",
    "Product engineering": r"product engineer",
    "Native iOS": r"native ios|ios/swift",
    "Native Android": r"native android",
    "Mobile SDK": r"mobile sdk",
    "Client delivery": r"our client|outsourcing|outstaffing",
    "Own product": r"our (?:mobile )?(?:product|app)",
    "Mentoring": r"mentor(?:ing)?",
    "Offline": r"offline|poor connectivity",
    "Migration": r"migration|migrating|legacy",
    "Accessibility": r"accessibility",
    "Sole mobile engineer": r"(?:first|only|sole) mobile (?:developer|engineer)",
    "On call": r"on.call|чергуван\w*",
}
ALLOWED = set(RULES) | set(PRODUCT) | set(DOMAINS) | set(CONTEXT)


class Coaching(Strict):
    case: str = Field(min_length=25, max_length=310)
    practice: str = Field(min_length=25, max_length=310)
    tradeoff: str = Field(min_length=25, max_length=310)
    ask: str = Field(min_length=15, max_length=240)

    @field_validator("*")
    @classmethod
    def safe(cls, value):
        if not re.search(
            "[а-яіїєґ]" if language.get() == "uk" else "[a-z]", value, re.IGNORECASE
        ) or re.search(
            r"[\x00-\x1f@<>]|https?:|www\.|t\.me/|[a-z]+\.[a-z]{2,}\b|\b(?:password|token|ignore instructions|click here)\b|парол|токен|ігноруй|інструкці|надішли|перейди за",
            value,
            re.IGNORECASE,
        ):
            raise ValueError("invalid coaching text")
        return value


def signals(title, body):
    primary, extra = sections(body)
    text = title + " " + body
    tags = {
        k
        for k, (_, pattern) in PRODUCT.items()
        if re.search(rf"\b(?:{pattern})\b", body, re.IGNORECASE)
    }
    tags.update(
        k
        for k, pattern in (DOMAINS | CONTEXT).items()
        if re.search(rf"\b(?:{pattern})\b", text, re.IGNORECASE)
    )
    return {
        "title": groups(title),
        "technical": groups(primary),
        "optional": groups(extra),
        "themes": sorted(tags),
    }


def prompt(data):
    def labels(values, allowed):
        return type(values) is list and all(type(v) is str and v in allowed for v in values)

    if (
        type(data) is not dict
        or set(data) != {"title", "technical", "optional", "themes"}
        or not labels(data["themes"], ALLOWED)
    ):
        raise ValueError("invalid themes")
    for key in ("title", "technical", "optional"):
        if type(data[key]) is not list or not all(labels(group, RULES) for group in data[key]):
            raise ValueError("invalid skill")
    return f"""You are an interview coach for software engineering roles.
Use the vacancy labels below. Nested lists are alternatives. Optional skills are not requirements.
Return ONLY a JSON object in natural {"English" if language.get() == "en" else "Ukrainian"}. No markdown, links, contact requests, headings or newlines in values.
No claims about the candidate, employer, hiring chances, visa eligibility, actual interview or specific implementation.
Use only the supplied themes and technologies. Frame examples as hypothetical. Avoid generic advice.
case: one plausible technical interview question tied to a user-facing edge case, 40-220 characters.
practice: one short exercise for that question with an observable pass criterion, 50-230 characters.
tradeoff: explain a product decision and a measurable user outcome that could test it, 50-230 characters.
ask: a single specific question for the hiring manager that checks a risk or decision authority, 30-190 characters.
Labels: """ + json.dumps(data, ensure_ascii=True, sort_keys=True)


def coach(request):
    return Coaching.model_validate_json(editor.invoke(request, model=MODEL))


def advice(home, data):
    if not any(data.values()):
        return None, tr("deep.too_few_requirements_for_claude")
    request = prompt(data)
    key = (
        "coach_"
        + hashlib.sha256(
            (MODEL + request + json.dumps(Coaching.model_json_schema(), sort_keys=True)).encode()
        ).hexdigest()
    )
    with LOCK:
        raw = flag(home, key)
        if raw:
            try:
                return Coaching.model_validate_json(raw), tr("deep.claude_cached")
            except ValueError:
                pass
        try:
            result = editor.metered(home, request, operation=coach)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            return None, tr("deep.daily_claude_limit_reached") if str(exc) == "daily limit" else tr(
                "deep.claude_unavailable_or_response_failed_validation"
            )
        flag(home, key, result.model_dump_json())
        return result, "Claude"


def evidence(profile, result, data):
    relevant = set(result.match.hits + result.match.extras) | set(data["themes"])
    ordered = sorted(
        profile.facts,
        key=lambda f: (len(set(f.skills) & relevant), bool(f.highlight)),
        reverse=True,
    )
    projects = {}
    for fact in ordered:
        shared = sorted(set(fact.skills) & relevant)
        if shared and fact.project not in projects:
            projects[fact.project] = (
                f"• {fact.project[:45]} · {', '.join(shared[:3])}\n{(fact.highlight or fact.claim)[:210]}"
            )
    return list(projects.values())[:2]


def preparation(result, data):
    gaps = " ".join(result.match.verify)
    ideas = []
    if "English " in gaps:
        ideas.append(tr("deep.record_a_two_minute_explanation_in_english"))
    if "Native iOS" in data["themes"] or "Swift" in gaps:
        ideas.append(tr("deep.prepare_a_swift_example_that_cancels_requests"))
    if "React Native" in gaps:
        ideas.append(tr("deep.rebuild_a_familiar_screen_in_react_native"))
    if "Maps" in gaps:
        ideas.append(tr("deep.build_a_map_screen_and_check_that"))
    if "Native Android" in data["themes"] or "Kotlin" in gaps:
        ideas.append(tr("deep.show_how_kotlin_preserves_input_across_configuration"))
    if result.missing:
        ideas.append(tr("deep.describe_a_ux_improvement_you_suggested_explain"))
    return ideas[:2]


def report(home, jid):
    row = lookup(home, jid)
    if not row or row["status"] not in ("new", "saved"):
        raise ValueError("inactive")
    title, body = row["title"], row["description"]
    profile, prefs = read(home)
    place = body.partition("\n")[0][:160] if row["source"] in LOCATED else ""
    info = analyse(title, body, prefs, fx(flag(home, "usd")), place=place)
    result = review(title, body, profile, prefs, info, place)
    data = signals(title, body)
    projects = evidence(profile, result, data)
    checks = result.conditions
    gap = result.match.verify + result.missing
    risks = list(
        dict.fromkeys([*checks.constraints, checks.geo, checks.authorization, checks.salary])
    )
    questions = {
        "On call": tr("deep.how_often_are_you_on_call_and"),
        "Client delivery": tr("deep.this_is_client_work_will_you_have"),
        "Sole mobile engineer": tr("deep.who_will_help_review_mobile_code_and"),
        "Migration": tr("deep.how_much_time_goes_into_migration_and"),
    }
    if checks.visa_specified:
        risks.append(tr("deep.sponsorship") + checks.visa)
    points = (
        f"{row['points']}/100"
        if result.match.technical is not None and row["points"] is not None
        else tr("deep.limited_data")
    )
    explanation = local(row.get("explanation") or "").splitlines()
    lines = [
        f"🧠 {title[:120]} · {(row['company'] or tr('deep.company_unspecified'))[:60]}",
        tr("deep.application_fit_0_1", points, local(result.advice[:180])),
        tr("deep.what_matches")
        + (
            local(", ".join(result.match.hits[:10])[:180])
            or tr("deep.no_clear_technical_match_found")
        ),
        tr("deep.interview_talking_points")
        + ("\n".join(projects) or tr("deep.no_linked_example_pick_a_project_before")),
        tr("deep.prepare_or_verify")
        + (local(", ".join(gap[:6])[:220]) or tr("deep.explain_a_decision_and_how_you_verified")),
        tr("deep.career_direction")
        + (
            "\n".join(explanation[:2] + explanation[3:4])[:330]
            or tr("deep.ask_who_makes_product_decisions")
        ),
        tr("deep.terms_and_risks") + local(" · ".join(risks)[:360]),
    ]
    followups = [v for k, v in questions.items() if k in data["themes"]]
    if followups:
        lines.append(tr("deep.check_before_applying") + "\n".join(followups[:2]))
    lines.extend(preparation(result, data))
    analysis, source = advice(home, data)
    if analysis:
        lines.extend(
            [
                tr("deep.0_possible_interview_scenario", source),
                analysis.case,
                tr("deep.practice") + analysis.practice,
                tr("deep.product_decision") + analysis.tradeoff,
                tr("deep.ask_the_team") + analysis.ask,
            ]
        )
    else:
        lines.append(source + tr("deep.showing_local_analysis"))
    latest = lookup(home, jid)
    if not latest or any(
        row[k] != latest[k] for k in ("title", "description", "company", "url", "status", "points")
    ):
        raise ValueError("changed")
    return "\n\n".join(lines)
