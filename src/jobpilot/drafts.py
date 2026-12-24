"""Local application drafts. The vacancy selects evidence but cannot supply candidate facts."""

import hashlib
import json
import os
import re
import tempfile

from . import editor
from .app import read
from .composition import Catalog, compose, topics
from .documents import render
from .i18n import tr
from .queue import lookup


def safe_dir(folder):
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_mode & 0o077:
        raise ValueError(tr("drafts.check_directory_permissions"))


def write(folder, name, data):
    with tempfile.NamedTemporaryFile(
        dir=folder, prefix="jobpilot-", suffix=".tmp", delete=False
    ) as tmp:
        tmp.write(data)
    os.replace(tmp.name, folder / name)


def prepare(home, jid, *, claude=False, version=None, verify_only=False):
    row = lookup(home, jid)
    if not row or row["status"] not in ("new", "saved"):
        raise ValueError(tr("drafts.open_an_active_or_saved_job"))
    path = home / "resume.json"
    if not path.exists() or path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError(tr("drafts.local_resume_json_required_with_permissions_600"))
    catalog = Catalog.model_validate_json(path.read_bytes())
    profile, _ = read(home)
    if any(
        key not in catalog.facts
        for key in (
            (
                "name",
                "title",
                "contact",
                "english",
                "years",
                "career",
                "intro",
                "summary",
                *catalog.skill_keys,
                *catalog.project_keys,
            )
            if catalog.skill_keys
            else (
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
        )
    ):
        raise ValueError(tr("drafts.incomplete_fact_file"))
    if profile.english not in catalog.facts["english"].text:
        raise ValueError(tr("drafts.verify_english_level"))
    if catalog.facts["name"].text != profile.name:
        raise ValueError(tr("drafts.profile_and_resume_names_differ"))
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
        raise ValueError(tr("drafts.invalid_answer_number_or_text"))
    jid = int(key.split("-")[0])
    folder, pack = prepare(home, jid, version=key)
    if key != folder.name or not 1 <= number <= len(pack["questions"]):
        raise ValueError(tr("drafts.package_changed_open_a_new_draft"))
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
        tr("drafts.draft") + pack["job"]["title"][:130],
        tr("drafts.pdf_text_and_reading_order_verified"),
        tr("drafts.format")
        + ", ".join(("✓ " if v else "✗ ") + k for k, v in ats["checks"].items()),
        tr("drafts.key_requirements_in_cv_0_1", covered, total)
        if total
        else tr("drafts.too_few_requirements_to_compare"),
    ]
    if ats["missing"]:
        lines.append(tr("drafts.missing_from_cv") + ", ".join(ats["missing"]))
    lines += ["", tr("drafts.cover_letter"), pack["letter_text"]]
    if pack.get("editor"):
        lines[0] = "Claude · " + pack["editor"]["topic"] + "\n" + lines[0]
    lines.append(tr("drafts.code") + folder.name)
    yield "\n".join(lines)
    yield tr("drafts.suggested_answers") + "\n\n".join(
        q + "\n" + v for q, v in pack["answers"].items()
    )
    answers = owner_answers(folder, pack)
    block = tr("drafts.clarify_for_this_job_listings_can_include_thir")
    for i, q in enumerate(pack["questions"], 1):
        entry = f"\n{i}. {q}" + ("\n✓ " + answers[i] if i in answers else "")
        if len(block) + len(entry) > 3000:
            yield block
            block = ""
        block += entry
    yield (block + tr("drafts.answer_for_this_package_e_g_answer_0_1_your_an", folder.name))
