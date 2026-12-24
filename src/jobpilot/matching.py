"""Weighted coverage of recognized requirements. No inference from private prose."""

import re
from dataclasses import dataclass

from .i18n import stored
from .insights import experience_requirements, language_requirement
from .profile import Profile
from .skills import RULES

REQUIRED = r"\b(?:requirements(?![,]| of | arrive )|to thrive in this role|what we look for|great fit|must[- ]have|вимоги|що для нас важливо)\b"
OPTIONAL = r"\b(?:nice[- ]to[- ]have|bonus(?=:)|would be a plus|as a plus|буде плюсом|буде перевагою|бажано|optional)\b"
ALTERNATIVE = r"\s*(?:/|,?\s*\b(?:or|або|чи)\b)\s*"


@dataclass(frozen=True)
class Match:
    points: int
    maximum: int
    hits: list[str]
    verify: list[str]
    evidence: list[str]
    extras: list[str]
    technical: int | None
    tech_points: int
    tech_maximum: int
    experience_gaps: tuple[str, ...] = ()
    report_gaps: tuple[str, ...] = ()

    @property
    def percent(self):
        if len(self.hits) + len(self.verify) < 3:
            return None
        return round(100 * self.points / self.maximum)


def groups(text, vocabulary=()):
    rules = RULES.copy()
    labels = {k.casefold() for k in rules}
    for term in vocabulary:
        if term.casefold() not in labels:
            literal = re.escape(term)
            if len(term) <= 2:
                literal = f"(?-i:{literal})"
            rules[term] = (2, r"(?<![+#])" + literal + r"(?![+#])")
            labels.add(term.casefold())
    found = []
    for label, (_, pattern) in rules.items():
        for m in re.finditer(rf"(?<!\w)(?:{pattern})(?!\w)", text, re.IGNORECASE):
            found.append((m.start(), m.end(), label))
    state = {"BLoC", "Provider", "Riverpod"}
    alternatives = re.search(
        r"(?:bloc|provider|riverpod)(?:,\s*(?:bloc|provider|riverpod))+,?\s+(?:or|або)\s+(?:similar|bloc|provider|riverpod)\b",
        text,
        re.IGNORECASE,
    )
    result = []
    end = 0
    for start, stop, label in sorted(found):
        gap = text[end:start]
        if result and (
            (alternatives and label in state and result[-1][-1] in state and gap.strip() == ",")
            or re.fullmatch(ALTERNATIVE, gap, re.IGNORECASE)
            or (gap.strip() == "(" and label == "MVI")
            or (
                gap.strip() == "," and re.match(r"\s*,?\s*(?:or|або)\b", text[stop:], re.IGNORECASE)
            )
        ):
            result[-1].append(label)
        else:
            result.append([label])
        end = stop
    # Resolve alternatives before deduplicating. "Dart. Dart or Python"
    # requires Dart once and does not make Python a second requirement.
    unique = {frozenset(group): list(dict.fromkeys(group)) for group in reversed(result)}
    singles = {group[0] for group in unique.values() if len(group) == 1}
    return [
        group
        for group in reversed(unique.values())
        if len(group) == 1 or not singles.intersection(group)
    ]


def sections(body):
    # Keep required sections after optional ones, even in flattened RSS.
    headings = list(
        re.finditer(
            rf"(?P<required>{REQUIRED})|(?P<optional>{OPTIONAL})|(?P<stop>\b(?:your day.to.day|what we offer|ми пропонуємо|equal opportunity employer)\b)",
            body,
            re.IGNORECASE,
        )
    )
    primary = []
    secondary = []
    if not any(m.lastgroup == "required" for m in headings):
        primary.append(body[: headings[0].start()] if headings else body)
    for i, m in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(body)
        if m.lastgroup != "stop":
            (primary if m.lastgroup == "required" else secondary).append(body[m.end() : end])
    return ". ".join(primary), ". ".join(secondary)


def evaluate(title: str, body: str, profile: Profile) -> Match:
    skills = {s.casefold() for s in profile.skills}
    for fact in profile.facts:
        skills.update(s.casefold() for s in fact.skills)
    required, extra = sections(body)
    # Remove common inline preferences without losing later requirements.
    inline = r"\b(?:ideally with|preferably with)\s+([^.;\n]{1,100})"
    extra += ". " + ". ".join(re.findall(inline, required, re.IGNORECASE))
    required = re.sub(inline, "", required, flags=re.IGNORECASE)
    hits, verify, report_gaps = [], [], []
    points = maximum = 0

    def add(label, weight, ok, report_label=None):
        nonlocal points, maximum
        maximum += weight
        if ok:
            hits.append(label)
            points += weight
        else:
            verify.append(label)
            report_gaps.append(report_label or label)

    required = re.sub(
        r"\b(?:no (?:experience (?:in|with) )?\w+(?: experience)? (?:is )?(?:required|needed)|\w+(?: experience)? (?:is )?not required)\b",
        "",
        required,
        flags=re.IGNORECASE,
    )
    core = groups(title + ". " + required, profile.vocabulary)
    for group in core:
        known = next((s for s in group if s.casefold() in skills), None)
        add(known or " / ".join(group), max(RULES.get(s, (2, ""))[0] for s in group), bool(known))
    experience_gaps = []
    for area, raw_years in experience_requirements(required):
        years = raw_years.rstrip("+")
        display = stored("experience.general") if area == "development" else area
        have = profile.years.get(area, profile.years.get(display))
        if have is not None:
            label = stored("experience.required", display, have, years)
            if have < int(years):
                experience_gaps.append(label)
            add(label, 2, have >= int(years), stored("experience.duration", display, years + "+"))
        elif area not in ("Flutter", "Mobile", "development"):
            add(stored("experience.duration", area, years + "+"), 2, False)
    tech_points, tech_maximum = points, maximum
    technical = round(100 * points / maximum) if len(hits) + len(verify) >= 3 else None
    level, optional = (
        language_requirement(body)
        if re.search(r"do you speak english[^?\n]{0,95}\b[ABC][12] or higher", body, re.IGNORECASE)
        else ("", False)
    )
    if not level:
        level, optional = language_requirement(required)
    if not level:
        level, optional = language_requirement(
            re.split(OPTIONAL, body, maxsplit=1, flags=re.IGNORECASE)[0]
        )
    if level[:2] in ("A1", "A2", "B1", "B2", "C1", "C2") and not optional:
        add(
            stored("experience.english", level, profile.english),
            3,
            profile.english >= level,
            "English " + level,
        )
    extras = []
    if extra:
        extras = [
            s
            for g in groups(extra, profile.vocabulary)
            for s in g
            if s.casefold() in skills and not any(s in group for group in core)
        ]
    projects: dict[str, dict[str, None]] = {}
    for fact in profile.facts:
        for skill in fact.skills:
            if skill in hits + extras:
                projects.setdefault(fact.project, {})[skill] = None
    evidence = [project + " · " + ", ".join(tags) for project, tags in projects.items()]
    return Match(
        points,
        maximum,
        hits,
        verify,
        evidence,
        extras,
        technical,
        tech_points,
        tech_maximum,
        tuple(experience_gaps),
        tuple(report_gaps),
    )
