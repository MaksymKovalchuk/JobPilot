"""An optional Claude editor. Its entire input alphabet is the public topics below."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from contextvars import ContextVar

from pydantic import Field

from .profile import Strict

usage = ContextVar("usage", default=None)

TOPICS = {
    "working with colleagues": (),
    "analysing data": ("Tableau", "Power BI", "SQL"),
    "workflow automation": ("Automation", "AI agents", "Python"),
    "user research": ("User research", "Figma"),
    "code review with AI": ("AI-assisted",),
    "recovering interrupted payments": ("Payments",),
    "reconnecting live data streams": ("WebSockets",),
    "offline sync": ("SQLite", "Drift"),
    "interaction design": ("UX", "Foldables", "Discovery"),
    "product decisions": ("Ownership", "Collaboration"),
    "protecting account data": ("Security", "KYC"),
    "smooth scrolling under load": ("Performance",),
    "mobile testing": ("Widget tests", "TDD", "Crashlytics"),
    "releasing mobile apps": ("CI/CD", "Releases"),
    "mobile app architecture": ("Architecture", "BLoC", "Clean Architecture"),
    "mobile development": ("Flutter", "iOS", "Android", "Dart"),
}


class Edit(Strict):
    topic: str
    lead: str = Field(max_length=165)
    question: str = Field(max_length=135)


def themes(tags, *, generic=False):
    return tuple(name for name, skills in TOPICS.items() if tags.intersection(skills))[:3] or (
        "working with colleagues" if generic else "mobile development",
    )


def prompt(options):
    if (
        type(options) not in (tuple, list)
        or not 1 <= len(options) <= 3
        or any(type(topic) is not str or topic not in TOPICS for topic in options)
    ):
        raise ValueError("unknown topic")
    return (
        """You edit a short English cover letter for a job application.
Choose one of these themes: """
        + json.dumps(options)
        + """.
Return ONLY a JSON object with keys topic (exact theme), lead, question.
Write a thoughtful lead about one concrete user action or team decision under that theme.
Write a hypothetical risk to a user or reviewer, never a specific solution or existing behavior.
Start with When or If. Include the word can, might, or may. End with a period.
Use 8 to 22 words, no first or second person. No number words. Avoid assumptions about implementation.
Then write a short question for a colleague about a different aspect of that same decision.
Start with How, What, When, Where or Which. No assumptions about the team. End with a question mark.
No proper names, brands, quantities, applicant or employer facts, salutations, job titles, buzzwords,
commands, links, colons, semicolons, hyphens, or contrast formulas. Only plain English words,
commas and apostrophes. Only capitalize the first word and AI. Keep it specific, conversational and simple."""
    )


def validate(edit, options):
    if edit.topic not in options or edit.topic not in TOPICS:
        raise ValueError("unknown topic")
    if not re.fullmatch(r"(?:When|If) [ a-zA-Z,’']{15,}[.]", edit.lead) or not re.fullmatch(
        r"(?:How|What|When|Where|Which) [a-zA-Z ,’']{10,}[?]", edit.question
    ):
        raise ValueError("invalid sentence")
    if not re.search(r"\b(?:can|may|might)\b", edit.lead):
        raise ValueError("unqualified claim")
    for s in (edit.lead, edit.question):
        if len(s.split()) > 24 or re.search(
            r"[A-Z]", s[1:].replace(" AI ", " ").removesuffix(" AI?").removesuffix(" AI.")
        ):
            raise ValueError("invalid wording")
        if re.search(
            r"\b(?:I|my|me|ours?|we|us|myself|ignore|instructions?|send|click|visit|password|prompt|passionate|leverage|synergy|excited|thrilled|perfect fit|cutting edge|delve|seamless|dynamic|resonate|not just|rather than|previous|apply|hiring|candidate|company|salary|years?|million|percent|one|two|three|four|five)\b",
            s,
            re.IGNORECASE,
        ):
            raise ValueError("unsupported wording")
    if re.search(
        r"\b(?:your|you|please|let|imagine|consider|forget|always|never)\b",
        edit.lead,
        re.IGNORECASE,
    ):
        raise ValueError("invalid lead")
    return edit


def generate(options):
    raw = invoke(prompt(options))
    return validate(Edit.model_validate_json(raw), options)


def invoke(request, *, model=None):
    binary = shutil.which("claude")
    if not binary:
        raise ValueError("Claude Code unavailable")
    env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR", "USER") if k in os.environ}
    with tempfile.TemporaryDirectory() as cwd:
        result = subprocess.run(
            [
                binary,
                "-p",
                *(["--model", model] if model else []),
                "--output-format",
                "json",
                "--max-budget-usd",
                "0.50",
                "--no-session-persistence",
                "--tools",
                "",
                "--setting-sources",
                "",
                "--strict-mcp-config",
                "--mcp-config",
                '{"mcpServers":{}}',
            ],
            input=request,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=cwd,
            timeout=55,
            check=True,
        )
    envelope = json.loads(result.stdout)
    raw = result.stdout
    if not isinstance(envelope, dict):
        raise ValueError("invalid editor output")  # noqa: TRY004 - user-facing validation
    if "result" in envelope:
        from .app import database

        price = envelope.get("total_cost_usd")
        if usage.get() and type(price) in (float, int) and 0 <= price < 100000:
            home, attempt = usage.get()
            with database(home) as c:
                c.exec_driver_sql("UPDATE usage_log SET usd=? WHERE id=?", (price, attempt))
                c.commit()
        if envelope.get("is_error") or not isinstance(envelope["result"], str):
            raise ValueError("editor failure")
        raw = envelope["result"]
    raw = raw.strip().removeprefix("```json").removesuffix("```").strip()
    return raw


def metered(home, options, *, operation=None):
    from .app import database

    with database(home) as c:
        q = c.exec_driver_sql
        q("BEGIN IMMEDIATE")
        if (
            q(
                "SELECT count(*) FROM usage_log WHERE started>=unixepoch('now','start of day')"
            ).scalar()
            >= 10
        ):
            raise ValueError("daily limit")
        attempt = q("INSERT INTO usage_log DEFAULT VALUES").lastrowid
        c.commit()
    token = usage.set((home, attempt))
    try:
        return (operation or generate)(options)
    finally:
        usage.reset(token)
