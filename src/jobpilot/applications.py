"""One-use, two-stage external consent tied to an immutable approved package."""

import json
import secrets
import time
from enum import StrEnum

import httpx

from . import approvals, greenhouse
from .app import database
from .drafts import prepare

LOCKED = "('sending','received','unknown','reported')"
OPEN = "('manual','preview','ready')"


class ApplicationState(StrEnum):
    PREVIEW = "preview"
    READY = "ready"
    MANUAL = "manual"
    CANCELLED = "cancelled"
    SENDING = "sending"
    REPORTED = "reported"
    RECEIVED = "received"
    UNKNOWN = "unknown"
    REJECTED = "rejected"


STATUS = {state: f"application.status.{state.value}" for state in ApplicationState}


def credential(board):
    from keyring.backends.macOS import Keyring
    from keyring.errors import KeyringError

    try:
        return Keyring().get_password(greenhouse.SERVICE, board)
    except KeyringError:
        return None


def package(home, q, owner, token):
    row = (
        q(
            "SELECT * FROM approvals WHERE token=? AND owner=? AND state='approved'",
            (token, str(owner)),
        )
        .mappings()
        .first()
    )
    if not row or not approvals.current(home, q, row) or row["expires"] <= int(time.time()):
        raise ValueError("inactive")
    job = json.loads(row["payload"])
    if q(
        f"SELECT 1 FROM applications WHERE (job_id=? OR url=?) AND state IN {LOCKED}",
        (row["job_id"], job["url"]),
    ).first():
        raise ValueError("locked")
    return row, job


def form(home, owner, token, transport=None):
    with approvals.transaction(home, owner) as q:
        row, job = package(home, q, owner, token)
    url = job["url"]
    route = greenhouse.target(url)
    plan = {"fields": {}, "files": {}, "pending": []}
    reason = "applications.this_platform_requires_manual_submission"
    if route:
        try:
            schema = greenhouse.fetch(job, transport)
            _, pack, _, _ = prepare(home, row["job_id"], version=row["version"], verify_only=True)
            plan = greenhouse.plan(job, pack, schema)
            if plan["pending"]:
                reason = "applications.complete_additional_fields_or_consents_on_the"
            elif not credential(route[0]):
                reason = "applications.no_authorized_employer_key"
            else:
                reason = ""
        except (ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError, OSError):
            reason = "applications.could_not_verify_the_current_form_check"
    plan.update(reason=reason, digest=row["digest"])
    state = ApplicationState.MANUAL if reason else ApplicationState.PREVIEW
    key = secrets.token_hex(12)
    with approvals.transaction(home, owner) as q:
        row, job = package(home, q, owner, token)
        now = int(time.time())
        q(
            f"UPDATE applications SET state='cancelled',updated=? WHERE job_id=? AND state IN {OPEN}",
            (now, row["job_id"]),
        )
        q(
            "INSERT INTO applications(id,approval,job_id,url,plan,created,updated,state) VALUES(?,?,?,?,?,?,?,?)",
            (key, token, row["job_id"], url, json.dumps(plan, ensure_ascii=False), now, now, state),
        )
    return key, job, plan, row


def active(home, q, owner, key):
    app = q("SELECT * FROM applications WHERE id=?", (key,)).mappings().first()
    if not app:
        raise ValueError("inactive")
    row, job = package(home, q, owner, app["approval"])
    plan = json.loads(app["plan"])
    if (
        row["digest"] != plan["digest"]
        or job["url"] != app["url"]
        or row["job_id"] != app["job_id"]
    ):
        raise ValueError("mismatch")
    return app, row, job, plan


def advance(home, owner, key, verb):
    if verb == "reported":
        # Recording a past manual action never sends data, even after local consent expired.
        with approvals.transaction(home, owner) as q:
            row = (
                q(
                    """SELECT a.*,b.payload,b.expires,b.state AS approval_state FROM applications a
                JOIN approvals b ON a.approval=b.token WHERE a.id=? AND b.owner=?""",
                    (key, str(owner)),
                )
                .mappings()
                .first()
            )
            if (
                not row
                or not json.loads(row["plan"])["reason"]
                or not (
                    row["state"] == ApplicationState.MANUAL
                    or (
                        row["state"] == ApplicationState.CANCELLED
                        and row["approval_state"] == approvals.ApprovalState.EXPIRED
                    )
                )
            ):
                raise ValueError("inactive")
            if q(
                f"SELECT 1 FROM applications WHERE (job_id=? OR url=?) AND state IN {LOCKED}",
                (row["job_id"], row["url"]),
            ).first():
                raise ValueError("locked")
            q("UPDATE applications SET state='reported',updated=unixepoch() WHERE id=?", (key,))
            q(
                "UPDATE approvals SET state='cancelled' WHERE job_id=? AND state='approved'",
                (row["job_id"],),
            )
            return (
                ApplicationState.REPORTED,
                json.loads(row["payload"]),
                json.loads(row["plan"]),
                row["expires"],
            )
    state, target = {
        "grant": (ApplicationState.PREVIEW, ApplicationState.READY),
        "stop": (None, ApplicationState.CANCELLED),
    }[verb]
    with approvals.transaction(home, owner) as q:
        app, row, job, plan = active(home, q, owner, key)
        if state and app["state"] != state:
            raise ValueError("inactive")
        if not q(
            f"UPDATE applications SET state=?,updated=unixepoch() WHERE id=? AND state IN {OPEN}",
            (target, key),
        ).rowcount:
            raise ValueError("inactive")
    return target, job, plan, row["expires"]


def dispatch(home, owner, key, transport=None):
    with approvals.transaction(home, owner) as q:
        app, row, job, plan = active(home, q, owner, key)
        if app["state"] != ApplicationState.READY or plan["reason"] or plan["pending"]:
            raise ValueError("inactive")
    url = job["url"]
    board, _ = greenhouse.target(url)
    secret = credential(board)
    if not secret:
        raise ValueError("no key")
    # Read-only preflight. No cookies or candidate data sent.
    schema = greenhouse.fetch(job, transport)
    _, pack, _, _ = prepare(home, row["job_id"], version=row["version"], verify_only=True)
    fresh = greenhouse.plan(job, pack, schema)
    fresh.update(reason="", digest=row["digest"])
    if fresh != plan:
        advance(home, owner, key, "stop")
        raise ValueError("schema")
    with approvals.transaction(home, owner) as q:
        app, row, job, plan = active(home, q, owner, key)
        if (
            app["state"] != ApplicationState.READY
            or plan != fresh
            or row["expires"] <= int(time.time())
        ):
            raise ValueError("inactive")
        if (
            q(
                "UPDATE applications SET state='sending',updated=unixepoch() WHERE id=? AND state='ready'",
                (key,),
            ).rowcount
            != 1
        ):
            raise ValueError("inactive")
        # Retire the local approval in the same transaction as the one-shot intent.
        q("UPDATE approvals SET state='cancelled' WHERE token=?", (app["approval"],))
    try:
        result, status = greenhouse.submit(url, plan, row["cv"], row["letter"], secret, transport)
    except Exception:  # noqa: BLE001 - never disclose an authenticated request
        result, status = ApplicationState.UNKNOWN, None
    with database(home) as c:
        c.exec_driver_sql(
            "UPDATE applications SET state=?,updated=unixepoch(),http_status=? WHERE id=? AND state='sending'",
            (result, status, key),
        )
        c.commit()
    return result


def history(home, owner):
    with approvals.transaction(home, owner) as q:
        rows = q(
            """SELECT a.state,a.updated,a.http_status,b.payload FROM applications a
          JOIN approvals b ON a.approval=b.token WHERE b.owner=? ORDER BY a.updated DESC,a.rowid DESC LIMIT 10""",
            (str(owner),),
        ).all()
        return [
            (state, stamp, status, json.loads(payload)) for state, stamp, status, payload in rows
        ]
