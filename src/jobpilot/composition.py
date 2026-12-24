"""Pure document composition from local evidence. No file or network access."""

import re

from pydantic import Field

from . import editor
from .advice import DOMAINS, PRODUCT
from .i18n import tr
from .matching import evaluate, groups, sections
from .profile import Strict


class Evidence(Strict):
    story: str | None = Field(default=None, max_length=530)
    answer: str | None = Field(default=None, max_length=430)
    pitch: str | None = Field(default=None, max_length=330)
    themes: list[str] = Field(default_factory=list)
    text: str
    tags: list[str]
    source: str


class Role(Strict):
    heading: str
    items: list[str] = Field(min_length=1)
    page: int = Field(ge=1, le=2)


class Catalog(Strict):
    skill_keys: list[str] | None = Field(default=None, min_length=1)
    project_keys: list[str] = Field(default_factory=list)

    facts: dict[str, Evidence]
    roles: list[Role] = Field(min_length=1)


def focus(body, match):
    tags = set(match.hits + match.extras)
    for tag, pattern in {**DOMAINS, **{k: v[1] for k, v in PRODUCT.items()}}.items():
        if re.search(rf"\b(?:{pattern})\b", body, re.IGNORECASE):
            tags.add(tag)
    if re.search(r"security|authentication|secure storage", body, re.IGNORECASE):
        tags.add("Security")
    return tags


def topics(catalog, row, profile):
    tags = focus(row["description"], evaluate(row["title"], row["description"], profile))
    supported = {
        tag for role in catalog.roles for key in role.items for tag in catalog.facts[key].tags
    }
    return editor.themes(tags & supported, generic=catalog.skill_keys is not None)


def compose(catalog, row, profile, edit=None):
    generic = catalog.skill_keys is not None
    facts = catalog.facts
    title = row["title"]
    body = row["description"]
    match = evaluate(title, body, profile)
    tags = focus(body, match)
    trace = {}
    emphasis = set()
    if edit:
        editor.validate(edit, topics(catalog, row, profile))
        emphasis = tags.intersection(editor.TOPICS[edit.topic])

    def use(key, section, variant="text"):
        if key not in facts:
            raise ValueError(tr("composition.verified_fact_needed") + " " + key)
        fact = facts[key]
        variant = variant if getattr(fact, variant) else "text"
        text = getattr(fact, variant)
        trace.setdefault(section, {})[key + "@pitch" if variant == "pitch" else key] = {
            "source": fact.source,
            "tags": fact.tags,
            "text": text,
            "variant": variant,
        }
        return text

    def ranked(keys):
        def weight(key):
            common = tags.intersection(facts[key].tags)
            bonus = (
                70
                if edit and edit.topic in facts[key].themes and emphasis.intersection(common)
                else 0
            )
            return (
                bonus
                + 25 * len(emphasis.intersection(common))
                + sum(
                    1
                    if not generic and t in ("iOS", "Android", "Flutter", "Dart")
                    else 2
                    if t in match.extras
                    else 4
                    for t in common
                )
            )

        return sorted(keys, key=weight, reverse=True)

    for role in catalog.roles:
        for key in [role.heading, *role.items]:
            if key not in facts:
                raise ValueError(tr("composition.missing_experience_evidence") + " " + key)
    summaries = [k for k in facts if k == "summary" or k.startswith("summary_")]
    chosen = ranked(summaries)[0] if summaries else "summary"
    leads = ranked(
        [
            k
            for role in catalog.roles
            for k in role.items
            if facts[k].pitch and tags.intersection(facts[k].tags)
        ]
    )
    pitch = leads[0] if leads else None
    header = [(kind, use(kind, "cv")) for kind in ("name", "title", "contact")]
    first = [
        *header,
        ("section", "SUMMARY"),
        ("body", use("career", "cv")),
        ("body", use(chosen, "cv")),
        ("section", "TECHNICAL SKILLS"),
    ]
    for key in ranked(catalog.skill_keys or ["mobile", "data", "security", "testing", "ci", "ai"]):
        first.append(("body", use(key, "cv")))
    first.append(("section", "PROFESSIONAL EXPERIENCE"))
    second = [("section", "PROFESSIONAL EXPERIENCE (CONTINUED)")]
    selected = []
    for role in catalog.roles:
        page = first if role.page == 1 else second
        heading = use(role.heading, "cv")
        name, sep, date = heading.rpartition(" | ")
        if sep and re.search(r"\d{4}", date):
            page.extend([("role", name), ("date", date)])
        else:
            page.append(("role", heading))
        items = ranked(role.items)
        if not generic and "release" in items:
            items.remove("release")
            items.insert(0, "release")
        for key in items[:5]:
            page.append(("bullet", "- " + use(key, "cv")))
            selected.append(key)
    if generic:
        tail = second if len(second) > 1 else first
        if catalog.project_keys:
            tail.append(("section", "SELECTED PROJECT"))
            tail.append(("body", use(ranked(catalog.project_keys)[0], "cv")))
        for key in ("education", "languages"):
            if key in facts:
                tail.extend([("section", key.upper()), ("body", use(key, "cv"))])
        pages = [first] if tail is first else [first, second]
    else:
        second.append(("section", "SELECTED PROJECT"))
        project = ranked(["research", "game"])[0]
        second.append(("body", use(project, "cv")))
        second.extend(
            [
                ("section", "EDUCATION"),
                ("body", use("education", "cv")),
                ("section", "LANGUAGES"),
                ("body", use("languages", "cv")),
            ]
        )
        pages = [first, second]

    # The only employer text in the letter is the short role / addressee.
    def label(value):
        return value if value and re.fullmatch(r"[\w .,&()/'’+#–-]{1,95}", value) else ""

    company = label(row["company"])
    target = label(title)
    salutation = f"Dear {company} hiring team," if company else "Dear hiring team,"
    intro = (
        f"I’m applying for the {target} role."
        if target
        else "I’m interested in this position."
        if generic
        else "I’m applying for your engineering role."
    )
    best = ranked(selected if edit or generic else [key for key in selected if key != "release"])
    # Prefer concrete engineering examples to general platform overlap.
    if not edit and "AI-assisted" in tags:
        best.sort(key=lambda k: "AI-assisted" not in facts[k].tags)
    picks = []
    for k in best:
        if not tags.intersection(facts[k].tags):
            continue
        if not picks or not tags.intersection(facts[picks[0]].tags, facts[k].tags):
            picks.append(k)
        if len(picks) == 2:
            break
    if not picks:
        picks = [selected[0]]
    story = next(
        (k for k in best if facts[k].story and (emphasis or tags).intersection(facts[k].tags)), None
    )
    if story:
        picks = [story]
    evidence = [use(k, "letter", "story") for k in picks]
    if not edit and not story and "AI-assisted" in tags and "AI-assisted" in facts[picks[0]].tags:
        evidence[0] = "Your mention of AI-assisted development caught my attention. " + evidence[0]
    opening = "I’d welcome the chance to talk about how your team takes a mobile feature from a first sketch to release."
    for tag, line in [
        (
            "AI-assisted",
            "I’d be interested to hear how your team reviews AI-assisted changes before a release.",
        ),
        (
            "Payments",
            "I’d like to hear how your team tests interrupted payments and what customers see when the outcome of a transfer is uncertain.",
        ),
        (
            "WebSockets",
            "I’d like to hear how your team handles reconnects and which parts of the interface need to stay live during an interruption.",
        ),
        (
            "Ownership",
            "I’d like to hear how mobile engineers on your team shape the product before implementation begins.",
        ),
    ]:
        if tag in tags:
            opening = line
            break
    if generic:
        opening = (
            "What would you like the person in this role to accomplish in the first few months?"
        )
    if edit:
        opening = edit.question
        if company:
            opening = f"I’d like to hear how the team at {company} approaches this. " + opening
        # Use only literal, confirmed technology names from our vocabulary.
        context = [
            s
            for s in (
                "BLoC",
                "WebSockets",
                "SQLite",
                "Flutter",
                "Dart",
                "Firebase",
                "Swift",
                "Android",
                "iOS",
            )
            if s in match.hits
            and s in facts[picks[0]].tags
            and re.search(r"\b" + s + r"\b", body, re.IGNORECASE)
        ]
        lead = edit.lead
        if context:
            lead = "I noticed " + " and ".join(context[:2]) + " in the job description. " + lead
    paragraphs = [
        salutation,
        lead if edit else intro + " " + use("years", "letter"),
        *evidence,
        opening,
        "Best regards,",
        use("name", "letter"),
    ]
    letter = [(kind, use(kind, "letter")) for kind in ("name", "title", "contact")]
    if edit and target:
        paragraphs.insert(0, "Re: " + target)
    letter.extend(("letter", s) for s in paragraphs)
    intro_id = pitch or "intro"
    questions = {
        "Tell us about yourself.": use(intro_id, "answers", "pitch"),
        (
            "How much relevant experience do you have?"
            if generic
            else "How much mobile experience do you have?"
        ): use("years", "answers"),
        "Describe a relevant project.": use(picks[0], "answers", "answer"),
        "What is your English level?": use("english", "answers"),
    }
    unknown = [
        "When can you start?",
        "What compensation do you expect for this contract?",
        "Are you authorized to work in the hiring country? Do you need sponsorship?",
    ]
    for item in match.verify:
        if not item.startswith("English"):
            unknown.append(f"What experience can you document with {item}?")
    for m in re.finditer(
        r"\b(?:Do you|Are you|Have you|Can you|How many|What is your|Why do you|Чи маєте|Чи є у вас)[^.!?\n]{4,145}\?",
        body,
        re.IGNORECASE,
    ):
        if m[0] not in questions:
            unknown.append(m[0])
    cv_text = "\n".join(t for page in pages for _, t in page)
    detected = {
        s for group in groups(cv_text, profile.vocabulary if generic else ()) for s in group
    }
    needs = groups(title + ". " + sections(body)[0], profile.vocabulary if generic else ())
    covered = [" / ".join(g) for g in needs if detected.intersection(g)]
    missing = [" / ".join(g) for g in needs if not detected.intersection(g)]
    checks = {
        "email": bool(re.search(r"\S+@\S+", facts["contact"].text)),
        "phone": bool(re.search(r"\+?\d[\d ()-]{8,}", facts["contact"].text)),
        "linkedin": "linkedin.com/in/" in facts["contact"].text.lower(),
        "dates": any(k == "date" for k, t in first),
    }
    return {
        "editor": edit.model_dump() if edit else None,
        "cv": pages,
        "letter": [letter],
        "letter_text": "\n\n".join(paragraphs),
        "answers": questions,
        "questions": list(dict.fromkeys(unknown)),
        "answer_ids": dict(
            zip(
                questions,
                [intro_id + "@pitch" if pitch else intro_id, "years", picks[0], "english"],
                strict=True,
            )
        ),
        "trace": trace,
        "ats": {"checks": checks, "covered": covered, "missing": missing},
    }
