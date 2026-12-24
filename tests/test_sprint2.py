import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from jobpilot.app import database, init, read
from jobpilot.boards import alert, canonical, parse_board
from jobpilot.bot import Pilot
from jobpilot.presentation import card
from jobpilot.queue import cards, decide, flag, ingest, lookup, reclassify, transition


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "private"
    init(h)
    return h


def board():
    return parse_board(
        "greenhouse:affirm",
        json.dumps(
            {
                "jobs": [
                    {
                        "id": 123,
                        "title": "Senior Mobile Engineer",
                        "location": {"name": "Remote Canada"},
                        "content": "&lt;p&gt;Flutter and Dart&lt;/p&gt;",
                    }
                ]
            }
        ),
    )[0]


def test_board_parsing():
    gh = board()
    assert gh.body == "Remote Canada\nFlutter and Dart" and gh.key == "affirm:123"
    a = {
        "title": "Mobile Developer",
        "id": "abc",
        "jobUrl": "https://jobs.ashbyhq.com/Qonto/abc?x=y",
        "location": "Paris",
        "workplaceType": "Hybrid",
        "descriptionPlain": "Flutter",
    }
    posts = parse_board(
        "ashby:qonto",
        json.dumps(
            {"jobs": [a, dict(a, isListed=False), dict(a, jobUrl="https://invalid.example/abc")]}
        ),
    )
    assert len(posts) == 1 and posts[0].body == "Paris Hybrid\nFlutter"
    lever = {
        "text": "Mobile Engineer",
        "id": "xyz",
        "hostedUrl": "https://jobs.lever.co/airalo/xyz",
        "descriptionPlain": "Work",
        "lists": [{"content": "<li>Flutter</li>"}],
        "workplaceType": "remote",
    }
    assert parse_board("lever:airalo", json.dumps([lever]))[0].body == "remote\nWork Flutter"


@pytest.mark.parametrize("reverse", [False, True])
def test_canonical_then_repeat(home, reverse):
    profile, prefs = read(home)
    gh = board()
    manual = alert(
        "Flutter Developer\nhttps://boards.greenhouse.io/affirm/jobs/123?tracking=secret", prefs
    )
    a, b = (gh, manual) if reverse else (manual, gh)
    assert ingest(home, [a]) == 1
    jid = cards(home, "pending")[0]["id"]
    assert transition(home, jid, "pending", "sent")
    assert decide(home, jid, "saved")
    assert ingest(home, [b, b, a]) == 0
    reclassify(home)
    row = lookup(home, jid)
    assert row["source"] == "greenhouse" and row["description"] == gh.body
    assert not cards(home, "pending") and len(cards(home, "saved")) == 1
    text, _ = card(row, prefs, profile=profile, details=True)
    assert "Remote Canada" in text and "Імпорт" in text and "secret" not in text
    with database(home, True) as c:
        assert c.exec_driver_sql("select count(*) from source_posts").scalar() == 2


def test_conservative(home):
    a = replace(board(), body="Canada " + "Long sentence. " * 20)
    other = replace(
        a, source="dou", key="22", url="https://jobs.dou.ua/companies/test/vacancies/22/"
    )
    assert ingest(home, [a, other]) == 1
    assert ingest(home, [replace(a, key="affirm:124", url=a.url + "4", body="US " + a.body)]) == 1
    assert len(cards(home, "new")) == 2


def test_import(home):
    prefs = read(home)[1]
    base = "Senior Flutter Engineer\nRemote. @example test@example.org +123456789012"
    x = alert(base, prefs, ["https://www.linkedin.com/jobs/view/example-12345/?trk=a"])
    assert x.url.endswith("/12345") and "@" not in x.body and "123456" not in x.body
    assert not canonical("https://jobs.lever.co@invalid.example/apple/1")
    assert not canonical("https://jobs.lever.co.evil.org/apple/1")
    assert ingest(home, [alert(base, prefs), alert(base, prefs)]) == 1
    with pytest.raises(ValueError):
        alert(base + " https://jobs.lever.co/a/123 https://jobs.lever.co/b/123", prefs)


def test_telegram_import(home):
    flag(home, "owner", "12")
    pilot = Pilot(home)
    msg = NS(
        text="/add Flutter Developer\nDart and Firebase",
        entities=[],
        caption_entities=[],
        reply_text=AsyncMock(),
    )
    ctx = NS(bot=AsyncMock())

    def send(uid):
        update = NS(
            message=msg,
            effective_user=NS(id=uid, is_bot=False),
            effective_chat=NS(id=uid, type="private"),
        )
        asyncio.run(pilot.command(update, ctx))

    send(13)
    assert not cards(home, "new")
    send(12)
    send(12)
    assert len(cards(home, "new")) == 1 and not cards(home, "pending")
    ctx.bot.send_message.assert_awaited_once()
    assert "Уже" in msg.reply_text.await_args.args[0]


def test_import_salary_and_old_slug(home):
    prefs = read(home)[1]
    a = alert(
        "Flutter Developer\n€4000 - 5000 net/month\nt.me/recruiter +380.67.123.45.67 https://djinni.co/jobs/123/",
        prefs,
    )
    assert "4000 - 5000" in a.body and "recruiter" not in a.body and "+380" not in a.body
    old = replace(
        a, source="djinni", key="123", url="https://djinni.co/jobs/123-dev/?utm_source=old"
    )
    assert ingest(home, [old, a]) == 1
    assert len(cards(home, "new")) == 1
