import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import httpx
import pytest

from jobpilot import applications as app
from jobpilot import approvals as a
from jobpilot.app import init
from jobpilot.bot import Pilot
from jobpilot.drafts import prepare
from jobpilot.feeds import Post
from jobpilot.queue import flag, ingest

URL = "https://job-boards.greenhouse.io/affirm/jobs/42"
TITLE = "Mobile Developer"


def question(key, kind="input_text"):
    return {"required": True, "label": key, "fields": [{"type": kind, "name": key}]}


@pytest.fixture
def demo(tmp_path, monkeypatch):
    home = tmp_path / "private"
    init(home)
    f = home / "resume.json"
    f.write_bytes(Path("examples/resume.json").read_bytes())
    f.chmod(0o600)
    flag(home, "owner", "12")
    ingest(home, [Post("greenhouse", "affirm:42", URL, TITLE, "Affirm", "Remote\nFlutter Dart")])
    folder, _ = prepare(home, 1)
    token, snap, _ = a.begin(home, 12, folder.name)
    a.delivered(home, 12, token)
    assert a.decide(home, 12, token, "approve")[0] == "approved"
    d = NS(home=home, token=token, posts=[], status=201, body={"success": True}, snap=snap)
    d.schema = {
        "id": 42,
        "absolute_url": URL,
        "title": TITLE,
        "company_name": "Affirm",
        "questions": [question(k) for k in ["first_name", "last_name", "email", "phone"]]
        + [question("resume", "input_file"), question("cover_letter", "input_file")],
    }

    def mock(request):
        assert request.url.host == "boards-api.greenhouse.io"
        if request.method == "GET":
            assert not request.content and "authorization" not in request.headers
            assert request.url.query == b"questions=true"
            return httpx.Response(200, json=d.schema)
        assert request.method == "POST"
        d.posts.append(request)
        if d.status == 0:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(d.status, json=d.body)

    d.transport = httpx.MockTransport(mock)
    monkeypatch.setattr(app, "credential", lambda board: "synthetic" if board == "affirm" else None)
    d.open = lambda: app.form(home, 12, token, d.transport)
    return d


def test_double_consent(demo):
    d = demo
    k, _, plan, _ = d.open()
    assert not plan["reason"] and not d.posts
    with pytest.raises(ValueError):
        app.dispatch(d.home, 12, k, d.transport)
    with pytest.raises(PermissionError):
        app.advance(d.home, 19, k, "grant")
    app.advance(d.home, 12, k, "grant")
    assert not d.posts

    def dispatch(_):
        try:
            return app.dispatch(d.home, 12, k, d.transport)
        except ValueError:
            return "blocked"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(dispatch, range(2))) == ["blocked", "received"]
    assert len(d.posts) == 1
    r = d.posts[0]
    assert r.headers["authorization"].startswith("Basic ")
    assert d.snap.cv in r.content and d.snap.letter in r.content
    assert b"example@example.org" in r.content
    assert b"Tomorrow" not in r.content
    assert app.history(d.home, 12)[0][0] == "received"


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (0, {}, "unknown"),
        (500, {}, "unknown"),
        (302, {}, "unknown"),
        (429, {}, "rejected"),
        (401, {}, "rejected"),
        (200, {}, "unknown"),
        (200, {"status": "success"}, "received"),
    ],
)
def test_results(demo, status, body, expected):
    d = demo
    d.status, d.body = status, body
    k = d.open()[0]
    app.advance(d.home, 12, k, "grant")
    assert app.dispatch(d.home, 12, k, d.transport) == expected
    init(d.home)
    with pytest.raises(ValueError):
        app.dispatch(d.home, 12, k, d.transport)
    assert len(d.posts) == 1
    if expected == "unknown":
        t, _, _ = a.begin(d.home, 12, a.history(d.home, 12)[0][2])
        a.delivered(d.home, 12, t)
        a.decide(d.home, 12, t, "approve")
        with pytest.raises(ValueError, match="locked"):
            app.form(d.home, 12, t, d.transport)


@pytest.mark.parametrize("change", ["edit", "form", "cancel", "revoke"])
def test_changed(demo, change):
    d = demo
    k = d.open()[0]
    app.advance(d.home, 12, k, "grant")
    if change == "edit":
        a.edit(d.home, 12, a.history(d.home, 12)[0][2], "q1", "New answer")
    if change == "form":
        d.schema["questions"].append(question("question_44"))
    if change == "cancel":
        app.advance(d.home, 12, k, "stop")
    if change == "revoke":
        a.decide(d.home, 12, d.token, "cancel")
    with pytest.raises(ValueError):
        app.dispatch(d.home, 12, k, d.transport)
    assert not d.posts


@pytest.mark.parametrize("reason", ["key", "custom", "consent"])
def test_manual(demo, monkeypatch, reason):
    d = demo
    if reason == "key":
        monkeypatch.setattr(app, "credential", lambda board: None)
    if reason == "custom":
        d.schema["questions"].append(question("question_123", "multi_value_single_select"))
    if reason == "consent":
        d.schema["data_compliance"] = [{"requires_consent": True}]
    k, _, plan, _ = d.open()
    assert plan["reason"]
    with pytest.raises(ValueError):
        app.advance(d.home, 12, k, "grant")
    assert app.advance(d.home, 12, k, "reported")[0] == "reported"
    assert not d.posts


def test_telegram(demo, monkeypatch):
    d = demo
    bot = AsyncMock()
    pilot = Pilot(d.home)
    form = app.form
    dispatch = app.dispatch
    monkeypatch.setattr(app, "form", lambda *args: form(*args, d.transport))
    monkeypatch.setattr(app, "dispatch", lambda *args: dispatch(*args, d.transport))

    def click(data, uid=12):
        cb = NS(data=data, answer=AsyncMock())
        u = NS(
            effective_user=NS(id=uid, is_bot=False),
            effective_chat=NS(id=uid, type="private"),
            callback_query=cb,
        )
        asyncio.run(pilot.callback(u, NS(bot=bot)))

    click("form:" + d.token)
    grant = bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    click(grant)
    submit = bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    click(submit, 19)
    assert not d.posts
    click(submit)
    assert len(d.posts) == 1
    assert "API" in bot.send_message.await_args.kwargs["text"]


def test_manual_after_expiry(demo, monkeypatch):
    d = demo
    monkeypatch.setattr(app, "credential", lambda board: None)
    k, _, _, row = d.open()
    monkeypatch.setattr(a, "time", NS(time=lambda: row["expires"] + 1))
    assert app.advance(d.home, 12, k, "reported")[0] == "reported"
    assert not d.posts


def test_expired_grant(demo, monkeypatch):
    k, _, _, row = demo.open()
    app.advance(demo.home, 12, k, "grant")
    monkeypatch.setattr(a, "time", NS(time=lambda: row["expires"] + 1))
    with pytest.raises(ValueError):
        app.dispatch(demo.home, 12, k, demo.transport)
    assert not demo.posts


def test_privacy_flags(demo):
    rule = {
        "type": "gdpr",
        "requires_consent": False,
        "requires_processing_consent": False,
        "requires_retention_consent": False,
        "demographic_data_consent_applies": False,
        "retention_period": None,
    }
    demo.schema["data_compliance"] = [rule]
    assert not demo.open()[2]["reason"]
    rule["requires_processing_consent"] = True
    assert demo.open()[2]["pending"]


def test_non_greenhouse(demo, monkeypatch):
    d = demo
    ingest(
        d.home,
        [
            Post(
                "dou",
                "88",
                "https://jobs.dou.ua/companies/example/vacancies/88/",
                TITLE,
                "Example",
                "Flutter",
            )
        ],
    )
    folder, _ = prepare(d.home, 2)
    token, _, _ = a.begin(d.home, 12, folder.name)
    a.delivered(d.home, 12, token)
    a.decide(d.home, 12, token, "approve")

    def block(*args):
        pytest.fail("unexpected request")

    k, _, p, _ = app.form(d.home, 12, token, httpx.MockTransport(block))
    assert p["reason"]
    assert app.advance(d.home, 12, k, "reported")[0] == "reported"


def test_interrupted_delivery(demo):
    from jobpilot.app import database

    d = demo
    k = d.open()[0]
    app.advance(d.home, 12, k, "grant")
    with database(d.home) as c:
        c.exec_driver_sql("UPDATE applications SET state='sending' WHERE id=?", (k,))
        c.commit()
    with pytest.raises(ValueError, match="locked"):
        app.dispatch(d.home, 12, k, d.transport)
    assert not d.posts


def test_locale_change_preserves_consent(demo):
    from jobpilot.i18n import language

    previous = language.set("en")
    try:
        key, _, plan, _ = demo.open()
        language.set("uk")
        state, _, original, _ = app.advance(demo.home, 12, key, "grant")
        assert original == plan and state is app.ApplicationState.READY
        assert not demo.posts
        language.set("en")
        assert app.dispatch(demo.home, 12, key, demo.transport) == "received"
        assert len(demo.posts) == 1
    finally:
        language.reset(previous)
