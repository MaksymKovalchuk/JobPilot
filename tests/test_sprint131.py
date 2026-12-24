import asyncio
import os
import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from jobpilot import applications, approvals, backup, maintenance_ui
from jobpilot import maintenance as m
from jobpilot.app import database, init
from jobpilot.bot import Pilot
from jobpilot.drafts import prepare
from jobpilot.feeds import Post
from jobpilot.queue import decide, flag, ingest, lookup, reclassify, transition


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "private"
    init(h)
    flag(h, "owner", "12")
    f = h / "resume.json"
    f.write_bytes(Path("examples/resume.json").read_bytes())
    f.chmod(0o600)
    return h


def post(i):
    return Post(
        "ashby",
        f"test:{i}",
        f"https://jobs.ashbyhq.com/test/{i}",
        "Mobile Engineer",
        f"Example {i}",
        "Remote\nFlutter and Dart",
    )


def old(home):
    with database(home) as c:
        for table, key in [
            ("jobs", "created_at"),
            ("source_posts", "last_seen"),
            ("events", "created_at"),
        ]:
            c.exec_driver_sql(f"UPDATE {table} SET {key}=datetime('now','-100 days')")
        c.commit()


def age(path, days):
    ts = time.time() - days * m.DAY
    os.utime(path, (ts, ts))


def test_cleanup(home):
    ingest(home, [post(i) for i in range(1, 7)])
    assert decide(home, 1, "saved")
    assert decide(home, 2, "skipped")
    assert transition(home, 3, "pending", "uncertain")
    old(home)
    with database(home) as c:
        q = c.exec_driver_sql
        q("update source_posts set last_seen=current_timestamp where job_id=4")
        q("insert into events(job_id,kind) values(5,'restored')")
        q("insert into scans(stamp,sources,errors,listings,fresh) values(1,3,1,8,2)")
        c.commit()
    p = m.preview(home, 12)
    assert p.jobs == ((2, "skipped"), (6, "new"))
    assert p.scans[0] == 1
    assert lookup(home, 6)
    m.execute(home, 12, p.token)
    assert flag(home, "archived_scans_listings") == "8"
    assert not lookup(home, 6) and not lookup(home, 2)
    assert not decide(home, 6, "saved")
    assert ingest(home, [post(2)]) == 0
    assert ingest(home, [post(7)]) == 1 and lookup(home, 7)
    reclassify(home)
    assert all(lookup(home, k) for k in (1, 3, 4, 5))
    assert backup.drill(next((home / "backups").iterdir())) == 6
    with database(home, True) as c:
        assert c.exec_driver_sql("select count(*) from feedback").scalar() == 2
        assert not c.exec_driver_sql("pragma foreign_key_check").first()


def test_stale(home):
    ingest(home, [post(1)])
    old(home)
    p = m.preview(home, 12)
    assert decide(home, 1, "saved")
    with pytest.raises(ValueError):
        m.execute(home, 12, p.token)
    with pytest.raises(PermissionError):
        m.preview(home, 13)
    assert lookup(home, 1)["status"] == "saved"


def test_protect(home):
    ingest(home, [post(i) for i in range(1, 7)])
    dirs = [prepare(home, i)[0] for i in range(1, 7)]
    token, _, _ = approvals.begin(home, 12, dirs[0].name)
    approvals.delivered(home, 12, token)
    approvals.decide(home, 12, token, "approve")
    key = applications.form(home, 12, token)[0]
    applications.advance(home, 12, key, "reported")
    (dirs[1] / "answer-1.json").write_text("{}")
    (dirs[2] / "cv.pdf").write_bytes(b"changed")
    decide(home, 4, "saved")
    for d in dirs[:5]:
        for f in d.iterdir():
            age(f, 40)
        age(d, 40)
    old(home)
    p = m.preview(home, 12)
    assert p.drafts == (dirs[4],)
    assert p.jobs == ((5, "new"),)
    m.execute(home, 12, p.token)
    assert not dirs[4].exists()
    assert all(d.exists() for d in dirs[:4] + dirs[5:])
    with database(home, True) as c:
        assert c.exec_driver_sql("select state from applications").scalar() == "reported"


def test_rotation(home):
    for _ in range(7):
        backup.snapshot(home)
    backups = sorted((home / "backups").iterdir(), key=lambda p: p.stat().st_mtime_ns)
    (backups[0] / "manifest.json").write_text("{}")
    p = m.preview(home, 12)
    assert p.invalid == 1 and p.backups == (backups[1],)
    m.execute(home, 12, p.token)
    assert backups[0].exists() and not backups[1].exists()
    assert len(m.verified(home)[0]) == 5


def test_cache(home):
    folder = home / "cache"
    folder.mkdir()
    paths = [
        folder / name
        for name in [
            "ai-" + "a" * 64 + ".cache",
            "jobpilot-12345678.tmp",
            "custom.txt",
            "embedding-" + "b" * 64 + ".cache",
        ]
    ]
    for path in paths:
        path.touch()
        age(path, 31)
    age(paths[-1], 28)
    (folder / ("ai-" + "b" * 64 + ".cache")).symlink_to(paths[2])
    flag(home, "paused", "1")
    assert m.execute(home, 12, automatic=True) is None
    flag(home, "paused", "0")
    assert len(m.execute(home, 12, automatic=True).cache) == 2
    assert m.execute(home, 12, automatic=True) is None
    assert [p.exists() for p in paths] == [False, False, True, True]


def test_rollback(home, monkeypatch):
    ingest(home, [post(1)])
    old(home)
    folder = home / "cache"
    folder.mkdir()
    f = folder / "jobpilot-abcdefgh.tmp"
    f.touch()
    age(f, 5)

    def stop(*args):
        raise OSError("failure")

    p = m.preview(home, 12)
    with monkeypatch.context() as mock:
        mock.setattr(backup, "snapshot", stop)
        with pytest.raises(OSError):
            m.execute(home, 12, p.token)
    monkeypatch.setattr(m, "compact", stop)
    with pytest.raises(OSError):
        m.execute(home, 12, p.token)
    assert f.exists() and lookup(home, 1) and not flag(home, "maintenance_at")


def test_commands(home):
    ingest(home, [post(1)])
    old(home)
    pilot = Pilot(home)
    msg = AsyncMock()
    cb = AsyncMock()

    async def run():
        for cmd in ["/health", "/storage", "/cleanup"]:
            await maintenance_ui.command(pilot, msg, cmd)
        nonce = pilot.cleanup_plan[0]
        assert lookup(home, 1)
        await maintenance_ui.confirm(pilot, cb, "no:" + nonce)
        await maintenance_ui.confirm(pilot, cb, "yes:" + nonce)
        assert lookup(home, 1)
        await maintenance_ui.command(pilot, msg, "/cleanup")
        await maintenance_ui.confirm(pilot, cb, "yes:" + pilot.cleanup_plan[0])
        assert not lookup(home, 1)

    asyncio.run(run())


def test_failure_suspends_automatic(home, monkeypatch):
    ingest(home, [post(1)])
    old(home)
    pilot = Pilot(home)

    def fail(*args):
        raise OSError("failure")

    monkeypatch.setattr(m, "compact", fail)
    asyncio.run(maintenance_ui.automatic(pilot))
    asyncio.run(maintenance_ui.automatic(pilot))
    assert flag(home, "maintenance_error") == "1"
    assert len(m.verified(home)[0]) == 1
    assert not list(home.glob(".maintenance-*"))
    assert lookup(home, 1)


def test_interrupted(home):
    stage = home / ".maintenance-interrupted" / "drafts"
    stage.mkdir(parents=True)
    with pytest.raises(ValueError, match="interrupted"):
        m.execute(home, 12, automatic=True)
    assert stage.exists()


def test_compact_menu(home):
    from types import SimpleNamespace as NS

    from jobpilot import bot, menu

    assert [name for name, _ in bot.commands()] == ["start", "top", "jobs", "saved", "applications"]
    assert menu.ACTIONS - {"import"} <= bot.COMMANDS.keys()
    pilot = Pilot(home)
    cb = AsyncMock()
    update = NS(
        effective_user=NS(id=13, is_bot=False),
        effective_chat=NS(id=13, type="private"),
        callback_query=cb,
    )
    ctx = NS(bot=AsyncMock())

    async def press(key):
        cb.data = "nav:" + key
        await pilot.callback(update, ctx)

    async def run():
        await press("pause")
        cb.answer.assert_not_awaited()
        update.effective_chat.id = update.effective_user.id = 12
        for section in menu.PAGES:
            await press(section)
            assert len(cb.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard) <= 5
        await press("pause")
        assert flag(home, "paused") == "1"
        assert "nav:resume" in str(cb.edit_message_text.await_args)
        await press("resume")
        assert flag(home, "paused") == "0"
        await press("cleanup")
        assert not flag(home, "maintenance_at")
        cb.message.reply_text.assert_awaited_once()
        await press("jobs")
        ctx.bot.send_message.assert_awaited()

    asyncio.run(run())
