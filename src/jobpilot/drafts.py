"""Local application drafts. The vacancy selects evidence but cannot supply candidate facts."""

import hashlib
import json
import os
import re
import tempfile

from pydantic import Field

from . import editor
from .advice import DOMAINS, PRODUCT
from .app import read
from .documents import render
from .matching import evaluate, groups, sections
from .profile import Strict
from .queue import lookup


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
    return editor.themes(tags & supported)


def compose(catalog, row, profile, edit=None):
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
            raise ValueError("Потрібен підтверджений факт · " + key)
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
                    if t in ("iOS", "Android", "Flutter", "Dart")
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
                raise ValueError("Відсутній факт досвіду · " + key)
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
    for key in ranked(["mobile", "data", "security", "testing", "ci", "ai"]):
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
        if "release" in items:
            items.remove("release")
            items.insert(0, "release")
        for key in items[:5]:
            page.append(("bullet", "- " + use(key, "cv")))
            selected.append(key)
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
        else "I’m applying for your mobile engineering role."
    )
    best = ranked(selected if edit else [key for key in selected if key != "release"])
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
        "How much mobile experience do you have?": use("years", "answers"),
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
    detected = {s for group in groups(cv_text) for s in group}
    needs = groups(title + ". " + sections(body)[0])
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


def safe_dir(folder):
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_mode & 0o077:
        raise ValueError("Перевір права доступу до каталогу.")


def write(folder, name, data):
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name, folder / name)


def prepare(home, jid, *, claude=False, version=None, verify_only=False):
    row = lookup(home, jid)
    if not row or row["status"] not in ("new", "saved"):
        raise ValueError("Відкрий актуальну або збережену вакансію.")
    path = home / "resume.json"
    if not path.exists() or path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError("Потрібне локальне джерело фактів resume.json з правами 600.")
    catalog = Catalog.model_validate_json(path.read_bytes())
    profile, _ = read(home)
    if any(
        key not in catalog.facts
        for key in (
            "name",
            "title",
            "contact",
            "english",
            "years",
            "mobile",
            "data",
            "security",
            "testing",
            "ci",
            "ai",
            "research",
            "game",
        )
    ):
        raise ValueError("Неповний каталог фактів.")
    if profile.english not in catalog.facts["english"].text:
        raise ValueError("Перевір рівень англійської.")
    if catalog.facts["name"].text != profile.name:
        raise ValueError("Ім’я у профілі й резюме відрізняється.")
    base = home / "drafts"
    if base.is_symlink():
        raise ValueError("invalid drafts folder")
    edit = None
    if version:
        if not re.fullmatch(rf"{jid}-[a-f0-9]{{12}}", version):
            raise ValueError("invalid version")
        previous = base / version
        if previous.is_symlink() or not previous.is_dir():
            raise ValueError("missing version")
        source = previous / "package.json"
        if source.is_symlink():
            raise ValueError("invalid package")
        old = source.read_bytes()
        if not version.endswith(hashlib.sha256(old).hexdigest()[:12]):
            raise ValueError("modified package")
        existing = json.loads(old).get("editor")
        if existing:
            edit = editor.Edit.model_validate(existing)
    elif claude:
        compose(catalog, row, profile)  # Validate evidence before using the model.
        edit = editor.metered(home, topics(catalog, row, profile))
    pack = compose(catalog, row, profile, edit)
    pack["job"] = {k: row[k] for k in ("id", "title", "company", "url")}
    pack["job_hash"] = hashlib.sha256(row["description"].encode()).hexdigest()
    raw = json.dumps(pack, ensure_ascii=False, indent=2).encode()
    package_id = f"{jid}-" + hashlib.sha256(raw).hexdigest()[:12]
    if version and version != package_id:
        raise ValueError("outdated version")
    folder = base / package_id
    cv = render(pack["cv"])
    letter = render(pack["letter"])
    if verify_only:
        for name, content in (
            ("cv.pdf", cv),
            ("letter.pdf", letter),
            ("package.json", raw),
            ("letter.txt", pack["letter_text"].encode()),
        ):
            path = folder / name
            if path.is_symlink() or path.read_bytes() != content:
                raise ValueError("draft changed")
        return folder, pack, cv, letter
    safe_dir(base)
    safe_dir(folder)
    write(folder, "cv.pdf", cv)
    write(folder, "letter.pdf", letter)
    write(folder, "package.json", raw)
    write(folder, "letter.txt", pack["letter_text"].encode())
    qa = "\n\n".join(f"{q}\n{a}" for q, a in pack["answers"].items())
    write(folder, "answers.txt", qa.encode())
    return folder, pack


def owner_answers(folder, pack):
    answers = {}
    for n, _ in enumerate(pack["questions"], 1):
        path = folder / f"answer-{n}.json"
        if path.exists() and not path.is_symlink():
            item = json.loads(path.read_text())
            if item["question"] == pack["questions"][n - 1] and item["source"] == folder.name:
                answers[n] = item["answer"]
    return answers


def respond(home, key, number, text):
    if not re.fullmatch(r"[1-9]\d{0,13}-[a-f0-9]{12}", key) or not text.strip() or len(text) > 900:
        raise ValueError("Некоректний номер або текст відповіді.")
    jid = int(key.split("-")[0])
    folder, pack = prepare(home, jid, version=key)
    if key != folder.name or not 1 <= number <= len(pack["questions"]):
        raise ValueError("Пакет змінився. Відкрий нову чернетку.")
    response = {
        "id": f"owner-{key}-{number}",
        "source": key,
        "question": pack["questions"][number - 1],
        "answer": text.strip(),
    }
    from .app import database

    with database(home) as c:
        q = c.exec_driver_sql
        q("BEGIN IMMEDIATE")
        q(
            "UPDATE approvals SET state='stale',updated=unixepoch() WHERE job_id=? AND state IN ('presenting','pending','approved')",
            (jid,),
        )
        write(folder, f"answer-{number}.json", json.dumps(response, ensure_ascii=False).encode())
        c.commit()


def preview(folder, pack):
    ats = pack["ats"]
    covered = len(ats["covered"])
    total = covered + len(ats["missing"])
    lines = [
        "Чернетка · " + pack["job"]["title"][:130],
        "PDF · текст і порядок читання перевірено",
        "Формат · " + ", ".join(("✓ " if v else "✗ ") + k for k, v in ats["checks"].items()),
        f"Ключові вимоги в CV · {covered}/{total}" if total else "Недостатньо вимог для порівняння",
    ]
    if ats["missing"]:
        lines.append("Не знайдено в CV · " + ", ".join(ats["missing"]))
    lines += ["", "Супровідний лист", pack["letter_text"]]
    if pack.get("editor"):
        lines[0] = "Claude · " + pack["editor"]["topic"] + "\n" + lines[0]
    lines.append("\nКод · " + folder.name)
    yield "\n".join(lines)
    yield "Варіанти відповідей\n\n" + "\n\n".join(q + "\n" + v for q, v in pack["answers"].items())
    answers = owner_answers(folder, pack)
    block = "Уточни для цієї вакансії. Текст оголошення може містити сторонні запитання. Не додавай документи чи секрети.\n"
    for i, q in enumerate(pack["questions"], 1):
        entry = f"\n{i}. {q}" + ("\n✓ " + answers[i] if i in answers else "")
        if len(block) + len(entry) > 3000:
            yield block
            block = ""
        block += entry
    yield (
        block
        + f"\n\nВідповідь для цього пакета, наприклад\n/answer {folder.name} 1 Твоя відповідь\nРоботодавцю нічого не надіслано."
    )
