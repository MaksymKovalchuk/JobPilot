import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import IntegrityError

from jobpilot import approvals as a
from jobpilot.app import database, init
from jobpilot.bot import Pilot
from jobpilot.drafts import prepare, respond
from jobpilot.feeds import Post
from jobpilot.queue import decide, flag, ingest
from jobpilot.review_ui import show

POST = Post(
    "dou",
    "42",
    "https://jobs.dou.ua/companies/example/vacancies/42/",
    "Flutter Engineer",
    "Example",
    "Flutter and Dart. English B1.",
)


@pytest.fixture
def demo(tmp_path):
    home = tmp_path / "private"
    init(home)
    f = home / "resume.json"
    f.write_bytes(Path("examples/resume.json").read_bytes())
    f.chmod(0o600)
    flag(home, "owner", "12")
    ingest(home, [POST])
    folder, _ = prepare(home, 1)
    return home, folder.name


def test_single_use(demo):
    h, v = demo
    t, s, _ = reviewed(h, v)
    assert json.loads(s.payload)["url"] == POST.url.rstrip("/")
    with pytest.raises(PermissionError):
        a.decide(h, 13, t, "approve")
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: a.decide(h, 12, t, "approve"), range(2)))
    assert sum(x[2] for x in results) == 1 and all(x[0] == "approved" for x in results)
    init(h)
    with pytest.raises(ValueError):
        reviewed(h, v)
    with database(h) as c, pytest.raises(IntegrityError):
        c.exec_driver_sql("update approvals set cv=x'00'")
    assert a.decide(h, 12, t, "cancel")[0] == "cancelled"
    assert not a.decide(h, 12, t, "approve")[2]


@pytest.mark.parametrize(
    "field",
    [
        "cv.pdf",
        "letter.pdf",
        "letter.txt",
        "package.json",
        "url",
        "company",
        "description",
        "skip",
        "answer",
        "edit",
        "new review",
    ],
)
def test_stale(demo, field):
    h, v = demo
    token, _, _ = reviewed(h, v)
    if "." in field:
        (h / "drafts" / v / field).write_bytes(b"changed")
    elif field == "skip":
        decide(h, 1, "skipped")
    elif field == "answer":
        respond(h, v, 1, "Next week")
    elif field == "edit":
        a.edit(h, 12, v, "q1", "Updated")
    elif field == "new review":
        reviewed(h, v)
    else:
        ingest(h, [replace(POST, **{field if field != "description" else "body": "changed"})])
    assert a.decide(h, 12, token, "approve")[0] == "stale"


def test_expiry(demo, monkeypatch):
    h, v = demo
    token, _, until = reviewed(h, v)
    monkeypatch.setattr(a, "time", NS(time=lambda: until))
    assert a.decide(h, 12, token, "approve")[0] == "expired"


def test_edit(demo):
    h, v = demo
    token, s, _ = reviewed(h, v)
    assert a.decide(h, 12, token, "approve")[0] == "approved"
    a.edit(h, 12, v, "letter", "Dear team,\nMy edited letter.")
    a.edit(h, 12, v, "q2", "-")
    respond(h, v, 1, "Tomorrow")
    assert a.history(h, 12)[0][1] == "stale"
    t, edited, _ = reviewed(h, v)
    assert s.digest != edited.digest and s.letter != edited.letter
    data = json.loads(edited.payload)
    assert data["fields"][-1][-1] == "Tomorrow" and all(x[0] != "q2" for x in data["fields"])
    assert a.decide(h, 12, t, "approve")[0] == "approved"
    respond(h, v, 1, "Later")
    assert a.history(h, 12)[0][1] == "stale"


def test_unknown(demo):
    h, v = demo
    bot = AsyncMock()
    bot.send_document.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        asyncio.run(show(h, bot, 12, v))
    assert bot.send_document.await_count == 1
    t, state, *_ = a.history(h, 12)[0]
    assert state == "unknown" and not a.decide(h, 12, t, "approve")[2]


def test_ui(demo):
    h, v = demo
    pilot = Pilot(h)
    bot = AsyncMock()

    def click(uid, action):
        cb = NS(data=action, answer=AsyncMock())
        u = NS(
            effective_user=NS(id=uid, is_bot=False),
            effective_chat=NS(id=uid, type="private"),
            callback_query=cb,
        )
        asyncio.run(pilot.callback(u, NS(bot=bot)))

    click(13, "final:" + v)
    assert not bot.send_message.called
    click(12, "final:" + v)
    assert bot.send_document.await_count == 2
    button = bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    click(13, button.callback_data)
    assert a.history(h, 12)[0][1] == "pending"
    click(12, button.callback_data)
    assert a.history(h, 12)[0][1] == "approved"
    for call in bot.send_document.await_args_list + bot.send_message.await_args_list:
        assert call.kwargs["chat_id"] == 12


def reviewed(h, v):
    result = a.begin(h, 12, v)
    assert a.delivered(h, 12, result[0])
    return result


def test_incomplete_review(demo):
    h, v = demo
    token, _, _ = a.begin(h, 12, v)
    assert a.decide(h, 12, token, "approve") == ("presenting", v, False)
    assert a.decide(h, 12, token, "unknown")[0] == "unknown"
    assert not a.delivered(h, 12, token)


def test_telegram_ack_failure(demo):
    from telegram.error import BadRequest

    from jobpilot.review_ui import action

    h, v = demo
    token, _, _ = reviewed(h, v)
    bot = AsyncMock()
    cb = NS(answer=AsyncMock(side_effect=BadRequest("expired")))
    asyncio.run(action(h, bot, 12, cb, "approve", token))
    assert "погоджено" in bot.send_message.await_args.kwargs["text"]
    assert a.history(h, 12)[0][1] == "approved"


def test_missing_company(demo):
    h, _ = demo
    ingest(h, [replace(POST, company=None)])
    d, _ = prepare(h, 1)
    with pytest.raises(ValueError, match="missing recipient"):
        a.begin(h, 12, d.name)
    a.edit(h, 12, d.name, "company", "Example Org")
    _, snap, _ = reviewed(h, d.name)
    assert json.loads(snap.payload)["recipient"] == "Example Org"
