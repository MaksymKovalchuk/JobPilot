from pathlib import Path

import pytest

from jobpilot.app import init, read
from jobpilot.feeds import parse, rank
from jobpilot.queue import cards, decide, flag, ingest


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "private"
    init(h)
    return h


def sample(source):
    return parse(
        source, Path(__file__).with_name("fixtures").joinpath(source + ".xml").read_bytes()
    )


def test_filter(home):
    a, b = sample("djinni")
    assert a.url.endswith("123-test/")
    prefs = read(home)[1]
    assert rank(a, prefs) > 0 and rank(b, prefs) == 0
    assert sample("dou")[0].company == "Example"


def test_repeat(home):
    jobs = sample("djinni") + sample("dou")
    assert ingest(home, jobs) == 2
    assert ingest(home, jobs) == 0
    one, two = cards(home, "new")
    assert decide(home, one["id"], "saved")
    assert not decide(home, one["id"], "saved")
    assert decide(home, two["id"], "skipped")
    init(home)
    assert ingest(home, jobs) == 0
    assert not cards(home, "new")
    assert len(cards(home, "saved")) == 1


def test_pause(home):
    flag(home, "paused", "1")
    init(home)
    assert flag(home, "paused") == "1"


def test_auth(home):
    from jobpilot.bot import Pilot

    p = Pilot(home)
    code = p.secret
    assert not p.authorized(update(1))
    assert not p.authorized(update(1, "group"), code)
    assert not p.authorized(update(1), "changed")
    assert not Pilot(home).authorized(update(1), code)
    p.expires = 0
    assert not p.authorized(update(1), code)
    p = Pilot(home)
    code = p.secret
    assert p.authorized(update(1), code)
    assert not p.authorized(update(2), code)
    assert Pilot(home).authorized(update(1))


def update(uid, mode="private"):
    from types import SimpleNamespace as NS

    return NS(effective_user=NS(id=uid, is_bot=False), effective_chat=NS(id=uid, type=mode))


def test_delivery(home, monkeypatch):
    import asyncio
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock

    from telegram.error import RetryAfter

    from jobpilot.bot import Pilot

    ingest(home, sample("dou"))
    p = Pilot(home)
    assert p.authorized(update(7), p.secret)
    monkeypatch.setenv("PTB_TIMEDELTA", "1")
    bot = AsyncMock()
    bot.send_message.side_effect = RetryAfter(2)
    with pytest.raises(RetryAfter):
        asyncio.run(p.show(bot))
    bot.send_message.side_effect = None
    asyncio.run(p.show(bot))
    asyncio.run(Pilot(home).show(bot))
    assert bot.send_message.await_count == 2
    assert bot.send_message.call_args.kwargs["chat_id"] == 7
    jid = cards(home, "new")[0]["id"]
    cb = NS(data=f"save:{jid}", answer=AsyncMock(), edit_message_reply_markup=AsyncMock())
    for uid, kind in [(9, "private"), (7, "group"), (7, "private"), (7, "private")]:
        u = update(uid, kind)
        u.callback_query = cb
        asyncio.run(p.callback(u, None))
    assert cb.answer.await_count == 2
    assert cb.edit_message_reply_markup.await_count == 1
    assert len(cards(home, "saved")) == 1


def test_cursor(home):
    from dataclasses import replace

    ingest(home, [replace(sample("dou")[0], key=str(i)) for i in range(11)])
    page = cards(home, "new")
    for row in page:
        decide(home, row["id"], "saved")
    assert len(cards(home, "new", 10, page[-1]["id"])) == 6


def test_scan_failure(home):
    import asyncio

    import httpx

    from jobpilot.feeds import scan

    def reply(req):
        if req.url.host == "djinni.co":
            return httpx.Response(200, content=b"<bad")
        return httpx.Response(
            200, content=Path(__file__).with_name("fixtures").joinpath("dou.xml").read_bytes()
        )

    assert "⚠" in asyncio.run(scan(home, httpx.MockTransport(reply)))
    assert len(cards(home, "new")) == 1


def test_money():
    from types import SimpleNamespace as NS

    from jobpilot.feeds import pay_check

    prefs = NS(pay=NS(currency="EUR", period="month", basis="net", minimum=3000))
    assert "2500" in pay_check("2,500 EUR net/month", prefs)
    assert "від мінімуму" in pay_check("€3 000 net/month", prefs)
    assert "Звірити" in pay_check("€4000 gross/month", prefs)


def test_setup_and_commands(home, monkeypatch, capsys):
    import asyncio
    import logging
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock, Mock

    from telegram.ext import Application

    from jobpilot import bot

    vault = Mock()
    token = "123456789:synthetic_test_only"
    monkeypatch.setattr(bot, "credentials", lambda *_: (token, vault, "local"))

    def polling(app, **kw):
        assert app.job_queue is not None
        mock = NS(bot=NS(set_my_commands=AsyncMock(), username="examplebot"), job_queue=Mock())
        asyncio.run(app.post_init(mock))
        assert mock.bot.set_my_commands.await_count == 1
        assert mock.job_queue.run_repeating.call_args.kwargs["interval"] == 60

    monkeypatch.setattr(Application, "run_polling", polling)
    level = logging.root.manager.disable
    try:
        bot.run(home, True)
    finally:
        logging.disable(level)
    out = capsys.readouterr().out
    assert token not in out and "examplebot?start=" in out
    vault.set_password.assert_called_once_with("JobPilot Telegram", "local", token)


def test_commands(home):
    import asyncio
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock

    from jobpilot.bot import Pilot

    p = Pilot(home)
    u = update(55)
    ctx = NS(bot=AsyncMock(), args=[p.secret])
    for cmd in ("/start", "/status", "/profile", "/pause", "/resume"):
        u.message = NS(text=cmd, reply_text=AsyncMock())
        asyncio.run(p.command(u, ctx))
        assert u.message.reply_text.await_count == 1
        if cmd == "/pause":
            assert flag(home, "paused") == "1"
    assert flag(home, "paused") == "0"


def test_schedule(home, monkeypatch):
    import asyncio
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock

    from jobpilot import bot

    flag(home, "owner", "55")
    pilot = bot.Pilot(home)
    assert bot.interval(home) == 30
    scan = AsyncMock(return_value="ok")
    monkeypatch.setattr(bot, "scan", scan)
    now = 1800000000
    monkeypatch.setattr(bot, "time", NS(time=lambda: now, monotonic=bot.time.monotonic))
    ctx = NS(bot=AsyncMock())
    u = update(55)
    u.callback_query = NS(data="schedule:720", answer=AsyncMock(), edit_message_text=AsyncMock())
    asyncio.run(pilot.callback(u, ctx))
    assert bot.interval(home) == 720
    asyncio.run(pilot.tick(ctx))
    now += 43199
    asyncio.run(bot.Pilot(home).tick(ctx))
    assert scan.await_count == 1
    now += 200000
    asyncio.run(pilot.tick(ctx))
    asyncio.run(pilot.tick(ctx))
    assert scan.await_count == 2
    flag(home, "paused", "1")
    u.callback_query.data = "schedule:1440"
    asyncio.run(pilot.callback(u, ctx))
    assert bot.interval(home) == 1440
    now += 90000
    asyncio.run(pilot.tick(ctx))
    assert scan.await_count == 2
    asyncio.run(pilot.refresh(ctx.bot, True))
    assert scan.await_count == 3
