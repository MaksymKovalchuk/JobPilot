"""Opt-in routing for configured occupations. One vacancy can qualify for several tracks."""

import json
import re
from pathlib import Path
from typing import NamedTuple


class Track(NamedTuple):
    name: str
    priority: int
    focus: tuple[str, ...]
    titles: tuple[str, ...]


def load_tracks() -> dict[str, Track]:
    raw = json.loads(Path(__file__).with_name("careers.json").read_text(encoding="utf-8"))
    return {
        key: Track(v["name"], v["priority"], tuple(v["focus"]), tuple(v["titles"]))
        for key, v in raw.items()
    }


ALL_TRACKS = load_tracks()
TRACKS = {k: v for k, v in ALL_TRACKS.items() if not v.titles}
PACKS = {k: v for k, v in ALL_TRACKS.items() if v.titles}
EXCLUDE = re.compile(
    r"\b(?:intern|junior|trainee|entry level|стажер|стажист|джуніор|qa|sdet|tester|testing|test automation|quality assurance|designer|recruiter|recruitment|manager|sales engineer|pre sales|accountant|cad|process engineer|hardware|electrical|mechanical|civil|manufacturing|industrial|plc|тестувальник|дизайнер|менеджер)\b"
)
SOFTWARE = re.compile(
    r"\b(?:flutter|dart|mobile|ios|android|full ?stack|software engineering|software development|python|typescript|javascript|react|llms?|ai agents?|agentic|web apps?|backend|frontend|saas|build (?:a |our )?(?:product|features)|ship features|програмн\w*|застосунк\w*)\b"
)
DEV = re.compile(r"\b(?:engineers?|developers?|інженер\w*|розробник\w*|програміст\w*)\b")
AGENTS = re.compile(
    r"\b(?:agentic|(?:ai|llm|ші) agents?|агент\w* (?:ші|ai)|ші агент\w*|mcp servers?|multi agent)\b"
)
DUTY = re.compile(
    r"\b(?:build\w*|develop\w*|orchestrat\w*|implement\w*|ship\w*|design\w*|створ\w*|розроб\w*)\b[^.!?\n]{0,55}\b(?:ai agents?|llm agents?|agentic workflows?|mcp servers?|ші агент\w*)\b"
)
NATIVE = re.compile(r"\b(?:ai native|ai first|agent native|ai driven software)\b")
AUTOMATION = re.compile(r"\b(?:automation|automate|automating|автоматизац\w*|автоматиз\w*)\b")
PRODUCT = re.compile(r"\bproduct (?:software )?engineer\b|\bпродуктов\w+ (?:інженер|розробник)")
LEAD = re.compile(
    r"\b(?:tech(?:nical)? lead|team lead|engineering lead|тімлід|lead (?:software |mobile |flutter |python |ai |backend |full stack )?(?:developer|engineer)|техлід|технічний лідер)\b"
)


def normalize(s: str) -> str:
    return re.sub(r"[-_‑–—/ \t]+", " ", s.casefold())


def literal_role(role: str, title: str) -> bool:
    # Whole tokens, allowing an inserted specialty in e.g. Python Backend Engineer.
    def tokenize(text: str) -> list[str]:
        text = re.sub(r"\bfull stack\b", "fullstack", normalize(text))
        return [w.rstrip(".").strip("(),:|[]") for w in text.split()]

    words, tokens = tokenize(role), tokenize(title)
    if not words:
        return False
    if any(tokens[i : i + len(words)] == words for i in range(len(tokens))):
        return True
    return (
        len(words) == 2
        and words[1] in {"developer", "engineer"}
        and any(
            tokens[i] == words[0]
            and tokens[i + 1] in {"backend", "frontend", "software", "fullstack"}
            and tokens[i + 2] in {"engineer", "developer"}
            for i in range(len(tokens) - 2)
        )
    )


def routes(title: str, body: str, enabled: list[str]) -> tuple[str, ...]:
    if not enabled:
        return ()
    t = normalize(title)
    explicit = tuple(
        k for k, v in PACKS.items() if k in enabled and any(literal_role(r, t) for r in v.titles)
    )
    if EXCLUDE.search(t):
        return explicit
    dev = DEV.search(t)
    lead = LEAD.search(t)
    if not (dev or lead):
        return explicit
    b = normalize(body[:24000])
    software = bool(
        SOFTWARE.search(t)
        or SOFTWARE.search(b)
        or re.search(r"\b(?:software|ai|mobile|llm|web|agentic|android|ios)\b", t)
    )
    if (
        re.search(r"\b(?:automation engineer|automation developer)\b", t)
        and re.search(
            r"\b(?:qa automation|automated (?:ui |regression )?tests|test automation|automate tests|selenium tests)\b",
            b,
        )
        and not re.search(r"workflow automation|automate workflows", b)
    ):
        return explicit
    mobile = bool(
        re.search(r"\b(?:mobile|flutter|ios|android|dart|мобільн\w*)\b", t)
        or re.search(
            r"\b(?:flutter|(?:build|ship|develop|own|maintain) (?:our |a |an )?(?:mobile|ios|android) apps?)\b",
            b,
        )
    )
    product = PRODUCT.search(t)
    ai = bool(re.search(r"\b(?:ai|llms?|ші|agentic)\b", t))
    auto = AUTOMATION.search(t)
    matches = {
        "mobile_product": product and mobile,
        "ai_native": dev and NATIVE.search(t),
        "ai_automation": dev and auto and (ai or AGENTS.search(b)),
        "product": product and not mobile and software,
        "flutter": dev and re.search(r"\bflutter\b", t),
        "agents": dev and (AGENTS.search(t) or (ai or software) and DUTY.search(b)),
        "founding": dev
        and re.search(r"\b(?:founding|first engineer|інженер засновник)\b", t)
        and software,
        "python": dev
        and (
            (auto and re.search(r"\bpython\b", t + " " + b))
            or (
                "python" in t
                and re.search(r"\b(?:automate|automating|workflow automation|автоматиз\w*)\b", b)
            )
        ),
        "lead": lead and software,
        "solutions": dev and ai and re.search(r"\bsolutions?\b|\bрішень\b", t),
    }
    return explicit + tuple(k for k in TRACKS if k in enabled and matches.get(k))


def best(keys: tuple[str, ...], hits: list[str]) -> tuple[Track | None, int]:
    """Only demonstrated core skills earn focus points. Priority breaks ties."""

    def score(key: str) -> int:
        return min(8, 4 * len(set(ALL_TRACKS[key].focus).intersection(hits)))

    if not keys:
        return None, 0
    key = max(keys, key=lambda k: (score(k), ALL_TRACKS[k].priority))
    return ALL_TRACKS[key], score(key)
