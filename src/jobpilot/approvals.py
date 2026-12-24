"""Local consent only. No network requests, submission worker or retry queue."""

import hashlib
import json
import re
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum

from .app import database
from .boards import canonical
from .documents import render
from .drafts import owner_answers, prepare

TTL = 30 * 60
ACTIVE = "state IN ('presenting','pending','approved')"


class ApprovalState(StrEnum):
    PRESENTING = "presenting"
    PENDING = "pending"
    APPROVED = "approved"
    EXPIRED = "expired"
    STALE = "stale"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


LABELS = {state: f"approval.status.{state.value}" for state in ApprovalState}


@dataclass(frozen=True)
class Snapshot:
    payload: str
    cv: bytes
    letter: bytes

    @property
    def digest(self):
        hashes = [hashlib.sha256(b).digest() for b in (self.payload.encode(), self.cv, self.letter)]
        return hashlib.sha256(b"".join(hashes)).hexdigest()


def job_id(version):
    if not re.fullmatch(r"[1-9]\d{0,13}-[a-f0-9]{12}", version):
        raise ValueError("invalid version")
    return int(version.split("-")[0])


@contextmanager
def transaction(home, owner):
    with database(home) as c:
        q = c.exec_driver_sql
        q("BEGIN IMMEDIATE")
        if not owner or str(owner) != q("SELECT value FROM settings WHERE name='owner'").scalar():
            raise PermissionError
        now = int(time.time())
        q(
            f"UPDATE approvals SET state='expired',updated=? WHERE {ACTIVE} AND expires<=?",
            (now, now),
        )
        yield q
        c.commit()


def snapshot(home, q, version):
    folder, pack, cv, letter = prepare(home, job_id(version), version=version, verify_only=True)
    edits = dict(q("SELECT field,value FROM package_edits WHERE version=?", (version,)).all())
    job = pack["job"]
    url = canonical(job["url"])
    if not url:
        raise ValueError("missing listing")
    recipient = job["company"] or edits.get("company")
    if not recipient:
        raise ValueError("missing recipient")
    fields = []
    for n, (question, answer) in enumerate(pack["answers"].items(), 1):
        key = f"q{n}"
        if edits.get(key) != "-":
            fields.append([key, question, edits.get(key, answer)])
    replies = owner_answers(folder, pack)
    for n, answer in sorted(replies.items()):
        fields.append([str(n), pack["questions"][n - 1], answer])
    text = edits.get("letter", pack["letter_text"])
    if "letter" in edits:
        header = [(k, v) for k, v in pack["letter"][0] if k != "letter"]
        letter = render([header + [("letter", line) for line in text.splitlines() if line.strip()]])
    data = {
        "version": version,
        "recipient": recipient,
        "title": job["title"],
        "url": url,
        "form": "local_application_v1",
        "fields": fields,
        "letter": text,
        "files": ["CV.pdf", "Cover_Letter.pdf"],
        "omitted": len(pack["questions"]) - len(replies),
        "owner_edits": sorted(edits),
    }
    return Snapshot(json.dumps(data, sort_keys=True, ensure_ascii=False), cv, letter)


def edit(home, owner, version, field, value):
    jid = job_id(version)
    value = value.strip()
    if not value or field not in {"letter", "company", "q1", "q2", "q3", "q4"}:
        raise ValueError("invalid edit")
    limit = 1800 if field == "letter" else 90 if field == "company" else 900
    if len(value) > limit or (field == "company" and "\n" in value):
        raise ValueError("invalid size")
    with transaction(home, owner) as q:
        _, pack, _, _ = prepare(home, jid, version=version, verify_only=True)
        if field == "company" and pack["job"]["company"]:
            raise ValueError("fixed company")
        if value == "reset":
            q("DELETE FROM package_edits WHERE version=? AND field=?", (version, field))
        else:
            if field == "letter":
                render(
                    [
                        pack["letter"][0][:3]
                        + [("letter", t) for t in value.splitlines() if t.strip()]
                    ]
                )
            q("INSERT OR REPLACE INTO package_edits VALUES(?,?,?)", (version, field, value))
        q(
            f"UPDATE approvals SET state='stale',updated=unixepoch() WHERE job_id=? AND {ACTIVE}",
            (jid,),
        )


def begin(home, owner, version):
    jid = job_id(version)
    with transaction(home, owner) as q:
        snap = snapshot(home, q, version)
        now = int(time.time())
        prior = q(f"SELECT state,digest FROM approvals WHERE job_id=? AND {ACTIVE}", (jid,)).first()
        if prior and prior[0] == "approved" and prior[1] == snap.digest:
            raise ValueError("already approved")
        q(f"UPDATE approvals SET state='stale',updated=? WHERE job_id=? AND {ACTIVE}", (now, jid))
        token = secrets.token_hex(12)
        q(
            """INSERT INTO approvals(token,job_id,owner,version,created,expires,updated,state,payload,cv,letter,digest)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                token,
                jid,
                str(owner),
                version,
                now,
                now + TTL,
                now,
                "presenting",
                snap.payload,
                snap.cv,
                snap.letter,
                snap.digest,
            ),
        )
        return token, snap, now + TTL


def delivered(home, owner, token):
    with transaction(home, owner) as q:
        return bool(
            q(
                "UPDATE approvals SET state='pending',updated=unixepoch() WHERE token=? AND owner=? AND state='presenting'",
                (token, str(owner)),
            ).rowcount
        )


def current(home, q, row):
    try:
        stored = Snapshot(row["payload"], row["cv"], row["letter"])
        return stored.digest == row["digest"] == snapshot(home, q, row["version"]).digest
    except (ValueError, KeyError, OSError, TypeError, IndexError):
        return False


def decide(home, owner, token, action):
    if action not in ("approve", "cancel", "revise", "unknown"):
        raise ValueError("invalid action")
    with transaction(home, owner) as q:
        row = (
            q("SELECT * FROM approvals WHERE token=? AND owner=?", (token, str(owner)))
            .mappings()
            .first()
        )
        if not row:
            raise ValueError("invalid review")
        state = ApprovalState(row["state"])
        if state == ApprovalState.PRESENTING and action == "unknown":
            q("UPDATE approvals SET state='unknown',updated=unixepoch() WHERE token=?", (token,))
            return ApprovalState.UNKNOWN, row["version"], True
        if state not in (ApprovalState.PENDING, ApprovalState.APPROVED) or (
            state == ApprovalState.APPROVED and action in ("approve", "unknown")
        ):
            return state, row["version"], False
        result = {
            "approve": ApprovalState.APPROVED,
            "cancel": ApprovalState.CANCELLED,
            "revise": ApprovalState.STALE,
            "unknown": ApprovalState.UNKNOWN,
        }[action]
        if action == "approve" and not current(home, q, row):
            result = ApprovalState.STALE
        now = int(time.time())
        if now >= row["expires"]:
            result = ApprovalState.EXPIRED
        changed = q(
            "UPDATE approvals SET state=?,updated=? WHERE token=? AND state=?",
            (result, now, token, state),
        ).rowcount
        if changed != 1:
            raise ValueError("stale action")
        return result, row["version"], True


def history(home, owner):
    with transaction(home, owner) as q:
        rows = (
            q(
                """SELECT * FROM approvals WHERE owner=? ORDER BY
        CASE WHEN state IN ('pending','approved') THEN 0 ELSE 1 END, rowid DESC LIMIT 8""",
                (str(owner),),
            )
            .mappings()
            .all()
        )
        records = []
        for row in rows:
            state = ApprovalState(row["state"])
            if state in (ApprovalState.APPROVED, ApprovalState.PENDING) and not current(
                home, q, row
            ):
                q(
                    "UPDATE approvals SET state='stale',updated=unixepoch() WHERE token=?",
                    (row["token"],),
                )
                state = ApprovalState.STALE
            data = json.loads(row["payload"])
            records.append(
                (
                    row["token"],
                    state,
                    row["version"],
                    data["recipient"],
                    data["title"],
                    row["expires"],
                    row["digest"][:12],
                )
            )
        return records
