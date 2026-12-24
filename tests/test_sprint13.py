import asyncio
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from telegram.error import RetryAfter, TimedOut

from jobpilot import reports, shortlist
from jobpilot.app import database, init, read
from jobpilot.bot import Pilot
from jobpilot.feeds import Post
from jobpilot.i18n import language
from jobpilot.profile import Pay
from jobpilot.queue import flag, ingest

ZONE = ZoneInfo("Europe/Madrid")
MON = datetime(2027, 3, 29, 10, 5, tzinfo=ZONE)


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "private"
    init(h)
    p, f = read(h)
    p.skills = ["Flutter", "Dart"]
    p.english = "B1"
    p.name = "PrivateCanary"
    f.tracks = ["flutter", "ai_native"]
    f.pay = Pay(minimum=3000, currency="EUR", basis="net", period="month")
    (h / "profile.json").write_text(p.model_dump_json())
    (h / "preferences.json").write_text(f.model_dump_json())
    flag(h, "owner", "12")
    token = language.set("en")
    yield h
    language.reset(token)


def post(i, extra="", title="Flutter Developer", company=None, place="Remote Spain"):
    return Post(
        "greenhouse",
        str(i),
        "",
        title,
        company or f"Example {i}",
        f"{place}\nFlutter Dart. {extra}",
    )


def at(home, stamp="2027-03-28 13:00:00"):
    with database(home) as c:
        c.exec_driver_sql("UPDATE jobs SET created_at=?", (stamp,))
        c.commit()


@pytest.mark.parametrize("day,hours", [(date(2027, 3, 28), 23), (date(2027, 10, 31), 25)])
def test_dst(day, hours):
    assert reports.boundary(day + timedelta(days=1), ZONE) - reports.boundary(
        day, ZONE
    ) == timedelta(hours=hours)


def test_period(home):
    ingest(home, [post(i) for i in range(4)])
    with database(home) as c:
        for i, stamp in enumerate(
            [
                "2027-03-27 22:59:59",
                "2027-03-27 23:00:00",
                "2027-03-28 21:59:59",
                "2027-03-28 22:00:00",
            ],
            1,
        ):
            c.exec_driver_sql("UPDATE jobs SET created_at=? WHERE id=?", (stamp, i))
            c.exec_driver_sql(
                "insert into scans(stamp,errors,listings,sources,fresh) values(unixepoch(?),1,20,3,1)",
                (stamp,),
            )
        c.commit()
    a = reports.collect(home, "daily", MON, True)
    assert (a.total.count, a.rows, a.errors, a.scans) == (2, 40, 2, 2)
    assert reports.collect(home, "daily", MON).total.count == 1
    b = reports.collect(home, "weekly", MON, True)
    assert b.total.count == 3 and b.start == date(2027, 3, 22)


def test_region_and_skills(home):
    body = "Python Python required. English B2. Nice to have: Kubernetes. " + "Details " * 55
    ingest(
        home,
        [
            post(1, body, company="Example"),
            post(2, body, company="Example", place="Remote France"),
            post(3, "Kotlin", title="AI Native Engineer"),
        ],
    )
    at(home)
    a = reports.collect(home, "skills", MON)
    assert a.total.count == 2 and sum(x.count for x in a.tracks.values()) == 2
    assert (
        a.total.gaps["Python"] == 1
        and a.total.gaps["English B2"] == 1
        and "Kubernetes" not in a.total.gaps
    )
    text = reports.render(home, "skills", MON, track_key="flutter")
    assert "Python" in text and "Kotlin" not in text and "100%" in text
    assert "B1" not in text and "PrivateCanary" not in text
    assert "/skills" in reports.render(home, "skills", MON, track_key="unknown")
    with database(home) as c:
        c.exec_driver_sql("UPDATE jobs SET created_at='2026-11-10' WHERE id=1")
        c.commit()
    assert reports.collect(home, "skills", MON).total.count == 1


def test_no_cap(home):
    ingest(home, [post(i, "Python") for i in range(101)])
    at(home)
    assert reports.collect(home, "skills", MON).total.gaps["Python"] == 101


def test_salary(home):
    amounts = [
        "€3200 net/month",
        "€4000–5000 net/month",
        "€5500 net/month",
        "€7000 gross/month",
        "€90000 net/year",
        "$5000 net/month",
        "up to €9000 net/month",
        "from €3600 net/month",
    ]
    ingest(home, [post(i, text) for i, text in enumerate(amounts)])
    at(home)
    a = reports.collect(home, "tracks", MON)
    assert sorted(a.total.salaries) == [3200, 4500, 5500]
    assert "4500 EUR" in reports.render(home, "tracks", MON)
    assert not a.total.scores


@pytest.mark.parametrize("kind", reports.DAYS)
def test_preview(home, kind):
    bot = Pilot(home)
    msg = SimpleNamespace(text="/" + kind, reply_text=AsyncMock())
    update = SimpleNamespace(
        message=msg,
        effective_user=SimpleNamespace(id=15, is_bot=False),
        effective_chat=SimpleNamespace(id=15, type="private"),
    )
    ctx = SimpleNamespace(args=[])
    asyncio.run(bot.command(update, ctx))
    msg.reply_text.assert_not_called()
    update.effective_user.id = update.effective_chat.id = 12
    asyncio.run(bot.command(update, ctx))
    msg.reply_text.assert_awaited_once()
    with database(home, True) as c:
        for table in ["digests", "applications", "approvals", "usage_log"]:
            assert not c.exec_driver_sql("select count(*) from " + table).scalar()


def test_concurrent(home):
    bot = AsyncMock()

    async def run():
        await asyncio.gather(
            *(fn(home, 12, bot, MON) for fn in [shortlist.daily, shortlist.weekly] * 2)
        )

    asyncio.run(run())
    asyncio.run(shortlist.weekly(home, 12, bot, MON + timedelta(days=1)))
    assert bot.send_message.await_count == 2
    assert all(x.kwargs["chat_id"] == 12 for x in bot.send_message.await_args_list)
    assert any("2027-03-22" in x.kwargs["text"] for x in bot.send_message.await_args_list)


def test_week_rules(home, monkeypatch):
    monkeypatch.setenv("PTB_TIMEDELTA", "1")
    bot = AsyncMock()
    for key in ["paused", "weekly"]:
        flag(home, key, "1" if key == "paused" else "0")
        asyncio.run(shortlist.weekly(home, 12, bot, MON))
        flag(home, key, "0" if key == "paused" else "1")
    asyncio.run(shortlist.weekly(home, 13, bot, MON))
    asyncio.run(shortlist.weekly(home, 12, bot, MON - timedelta(hours=1)))
    bot.send_message.assert_not_called()
    bot.send_message.side_effect = RetryAfter(75)
    asyncio.run(shortlist.weekly(home, 12, bot, MON))
    asyncio.run(shortlist.weekly(home, 12, bot, MON))
    assert bot.send_message.await_count == 1
    flag(home, "weekly_retry", "0")
    bot.send_message.side_effect = TimedOut()
    asyncio.run(shortlist.weekly(home, 12, bot, MON))
    asyncio.run(shortlist.weekly(home, 12, bot, MON))
    assert bot.send_message.await_count == 2
    assert "unconfirmed" in shortlist.settings(home, 12)[0]


def test_gap_priority_and_alternatives(home):
    ingest(
        home,
        [
            post(1, "Python. Nice to have: Terraform."),
            post(2, "Dart or Python. Nice to have: Kubernetes."),
        ],
    )
    at(home)
    text = reports.render(home, "skills", MON)
    assert "Python — 1/2 (50%)" in text
    assert "Check Python first" in text
    assert "Kubernetes" not in text


def test_message_language_and_separate_toggles(home):
    language.set("uk")
    cb = AsyncMock()
    asyncio.run(shortlist.callback(home, 12, cb, "tune", "weekly:0"))
    assert flag(home, "weekly") == "0" and flag(home, "daily") != "0"
    assert "понеділок" in cb.edit_message_text.await_args.args[0]
    assert "Аналіз навичок" in reports.render(home, "skills", MON)


def test_daily_has_report_without_top(home):
    bot = AsyncMock()
    asyncio.run(shortlist.daily(home, 12, bot, MON))
    assert "2027-03-28" in bot.send_message.await_args.kwargs["text"]
    assert not bot.send_message.await_args.kwargs["reply_markup"]


def test_catch_up(home):
    bot = AsyncMock()
    asyncio.run(shortlist.weekly(home, 12, bot, MON + timedelta(days=2)))
    bot.send_message.assert_awaited_once()
    assert "2027-03-22" in bot.send_message.await_args.kwargs["text"]
    assert "2027-03-28" in bot.send_message.await_args.kwargs["text"]


def test_pause_during_calculation(home, monkeypatch):
    def render(*args):
        flag(home, "paused", "1")
        return "blocked"

    monkeypatch.setattr(reports, "render", render)
    bot = AsyncMock()
    asyncio.run(shortlist.weekly(home, 12, bot, MON))
    bot.send_message.assert_not_called()


def test_max_units(home):
    ingest(home, [post(1, "Python")])
    at(home)
    assert len(reports.render(home, "tracks", MON).encode("utf-16-le")) <= 8000


def test_days_with_scans(home):
    with database(home) as c:
        for stamp in ["2027-03-28 22:05:00", "2027-03-29 03:00:00", "2027-03-24 09:00:00"]:
            c.exec_driver_sql(
                "insert into scans(stamp,listings,errors) values(unixepoch(?),40,1)", (stamp,)
            )
        c.commit()
    text = reports.render(home, "weekly", MON)
    assert "2/7" in text and "120" in text and "Source errors 3" in text
