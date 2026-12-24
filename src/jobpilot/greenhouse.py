"""Job Board API. Public schema GET, separately authorized multipart POST."""

import hashlib
import json
import re

import httpx

from .boards import BOARDS, canonical

HOST = "https://boards-api.greenhouse.io/v1/boards"
SERVICE = "JobPilot Greenhouse Job Board"


def target(url):
    m = re.fullmatch(r"https://job-boards\.greenhouse\.io/([A-Za-z0-9_-]+)/jobs/([0-9]+)", url)
    return m.groups() if m and m[1] in BOARDS["greenhouse"] else None


def endpoint(url):
    board, job = target(url)
    return f"{HOST}/{board}/jobs/{job}"


def fetch(job, transport=None):
    with (
        httpx.Client(
            transport=transport, timeout=12, trust_env=False, follow_redirects=False
        ) as client,
        client.stream("GET", endpoint(job["url"]), params={"questions": "true"}) as r,
    ):
        r.raise_for_status()
        raw = bytearray()
        for part in r.iter_bytes():
            raw.extend(part)
            if len(raw) > 2_000_000:
                raise ValueError("oversize")
    form = json.loads(raw)
    board, jid = target(job["url"])
    if (
        str(form["id"]) != jid
        or canonical(form["absolute_url"]) != job["url"]
        or form["title"].strip() != job["title"]
        or job["recipient"] != BOARDS["greenhouse"][board]
        or form.get("company_name", job["recipient"]) != job["recipient"]
    ):
        raise ValueError("different listing")
    return form


def contacts(pack):
    header = pack["trace"]["cv"]
    names = header["name"]["text"].split()
    values = {}
    if len(names) == 2:
        values["first_name"], values["last_name"] = names
    for item in header["contact"]["text"].split("|"):
        item = item.strip()
        if re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", item):
            values["email"] = item
        elif re.fullmatch(r"\+?[0-9 ()-]{8,30}", item):
            values["phone"] = item
        elif re.fullmatch(r"(?:https://)?(?:www\.)?linkedin\.com/in/[\w-]+/?", item):
            values["linkedin"] = "https://" + item.removeprefix("https://")
    return values


def needs_consent(rules):
    if rules is None or rules == []:
        return False
    flags = {
        "requires_consent",
        "requires_processing_consent",
        "requires_retention_consent",
        "demographic_data_consent_applies",
    }
    if not isinstance(rules, list):
        return True
    return any(
        not isinstance(rule, dict)
        or rule.get("type") != "gdpr"
        or set(rule) - flags - {"type", "retention_period"}
        or any(rule.get(k) is not False for k in flags)
        for rule in rules
    )


def plan(job, pack, form):
    known = contacts(pack)
    answers = {label.strip().casefold(): answer for _, label, answer in job["fields"]}
    fields = {}
    files = {}
    labels = {}
    pending = []
    if needs_consent(form.get("data_compliance")) or any(
        form.get(k)
        for k in (
            "compliance",
            "demographic_questions",
            "location_questions",
            "include_ai_disclaimer",
        )
    ):
        pending.append("greenhouse.check_additional_fields_location_and_terms_on")
    if not isinstance(form["questions"], list) or len(form["questions"]) > 80:
        raise ValueError("question count")
    for question in form["questions"]:
        label = question["label"].strip()
        required = question["required"]
        options = question["fields"]
        if not isinstance(required, bool) or not options or not label or len(label) > 500:
            raise ValueError("invalid schema")
        for f in options:
            key = f["name"]
            kind = f["type"]
            if key in fields or key in files:
                raise ValueError("duplicate")
            if kind == "input_file" and key in ("resume", "cover_letter"):
                files[key] = "CV.pdf" if key == "resume" else "Cover_Letter.pdf"
            elif (
                kind in ("input_text", "textarea")
                and key in ("first_name", "last_name", "email", "phone")
                and key in known
            ):
                fields[key] = known[key]
            elif kind in ("input_text", "textarea") and re.fullmatch("question_[0-9]+", key):
                value = (
                    known.get("linkedin")
                    if label.lower() in ("linkedin profile", "linkedin url", "linkedin")
                    else answers.get(label.casefold())
                )
                if not value:
                    continue
                fields[key] = value
            else:
                continue
            labels[key] = label
            break
        else:
            if required:
                pending.append({"employer_label": label[:160]})
    if not {"first_name", "last_name", "email"} <= fields.keys() or "resume" not in files:
        pending.append("greenhouse.check_required_contact_fields_and_resume")
    return {
        "schema": hashlib.sha256(json.dumps(form, sort_keys=True).encode()).hexdigest(),
        "fields": fields,
        "files": files,
        "labels": labels,
        "pending": pending,
    }


def submit(url, plan, cv, letter, credential, transport=None):
    if not credential or plan["pending"]:
        raise ValueError("blocked")
    files = {
        key: (name, cv if key == "resume" else letter, "application/pdf")
        for key, name in plan["files"].items()
    }
    with httpx.Client(
        transport=transport, timeout=20, trust_env=False, follow_redirects=False
    ) as client:
        r = client.post(endpoint(url), auth=(credential, ""), data=plan["fields"], files=files)
    if r.status_code in (400, 401, 403, 404, 413, 422, 429):
        return "rejected", r.status_code
    if r.status_code in (200, 201):
        try:
            data = r.json()
        except ValueError:
            data = None
        if (
            isinstance(data, dict)
            and not (data.get("errors") or data.get("error"))
            and (data.get("success") is True or data.get("status") == "success")
        ):
            return "received", r.status_code
    return "unknown", r.status_code
