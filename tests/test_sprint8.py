import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.error import TimedOut

from jobpilot import applications, approvals, backup, editor, tracking
from jobpilot.app import database, init
from jobpilot.bot import Pilot
from jobpilot.drafts import prepare
from jobpilot.feeds import Post, remote_posts
from jobpilot.queue import cards, flag, grouped, ingest


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "private"
    init(h)
    flag(h, "owner", "12")
    f = h / "resume.json"
    f.write_bytes(Path("examples/resume.json").read_bytes())
    f.chmod(0o600)
    return h


@pytest.fixture
def submitted(home):
    ingest(
        home,
        [
            Post(
                "ashby",
                "test:1",
                "https://jobs.ashbyhq.com/test/1",
                "Mobile Engineer",
                "Example",
                "Remote\nFlutter and Dart",
            )
        ],
    )
    folder, _ = prepare(home, 1)
    t, _, _ = approvals.begin(home, 12, folder.name)
    approvals.delivered(home, 12, t)
    approvals.decide(home, 12, t, "approve")
    key = applications.form(home, 12, t)[0]
    assert "Подано 0" in tracking.stats(home, 12)
    applications.advance(home, 12, key, "reported")
    return home


def test_progress(submitted):
    h = submitted
    with pytest.raises(PermissionError):
        tracking.change(h, 11, 1, "offer")
    assert tracking.change(h, 12, 1, "interview") == "interview"
    with pytest.raises(ValueError):
        tracking.change(h, 12, 1, "declined")
    tracking.change(h, 12, 2, "offer")
    assert "співбесіди 1 (100%)" in tracking.stats(h, 12)
    assert applications.history(h, 12)[0][0] == "reported"
    bot = AsyncMock()
    asyncio.run(tracking.history(h, bot, 12))
    assert "Офер" in bot.send_message.await_args.kwargs["text"]
    assert "заплановано 0" in tracking.stats(h, 12)


@pytest.mark.parametrize("failed", [True, False])
def test_reminders(submitted, failed):
    h = submitted
    bot = AsyncMock()
    asyncio.run(tracking.remind(h, bot, 12))
    bot.send_message.assert_not_called()
    tracking.change(h, 12, 1, "later")
    with database(h) as c:
        c.exec_driver_sql("UPDATE progress SET due=0")
        c.commit()
    if failed:
        bot.send_message.side_effect = TimedOut()

    async def parallel():
        await asyncio.gather(tracking.remind(h, bot, 12), tracking.remind(h, bot, 12))

    asyncio.run(parallel())
    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.kwargs["chat_id"] == 12
    with database(h, True) as c:
        assert c.exec_driver_sql("select reminder from progress where id=2").scalar() == (
            "unknown" if failed else "sent"
        )
    tracking.change(h, 12, 2, "off")
    assert "заплановано 0" in tracking.stats(h, 12)


def test_backup(submitted):
    h = submitted
    assert backup.snapshot(h) == 1
    folder = next((h / "backups").iterdir())
    assert backup.drill(folder) == 1
    assert flag(h, "paused") is None
    assert "заплановано 1" in tracking.stats(h, 12)
    (folder / "resume.json").write_bytes(b"bad")
    with pytest.raises(ValueError):
        backup.drill(folder)


def test_meter(home, monkeypatch):
    def run(args, **kwargs):
        assert "--max-budget-usd" in args
        return SimpleNamespace(stdout=json.dumps({"result": "invalid", "total_cost_usd": 0.02}))

    monkeypatch.setattr(editor.shutil, "which", lambda _: "claude")
    monkeypatch.setattr(editor.subprocess, "run", run)
    for _ in range(10):
        with pytest.raises(ValueError):
            editor.metered(home, ("mobile development",))
    with pytest.raises(ValueError, match="daily limit"):
        editor.metered(home, ("mobile development",))
    assert "$0.200" in tracking.stats(home, 12)


def test_regions(home):
    ingest(
        home,
        [
            Post(
                "greenhouse",
                f"demo:{n}",
                f"https://job-boards.greenhouse.io/demo/jobs/{n}",
                "Senior Mobile Engineer | " + area + " | Remote",
                "Demo",
                area + " Remote\n" + "Flutter and Dart. " * 80,
            )
            for n, area in enumerate(["Spain", "Canada"], 1)
        ],
    )
    assert len(cards(home, "new")) == 2 and len(grouped(home, "new")) == 1
    bot = AsyncMock()
    asyncio.run(Pilot(home).show(bot))
    bot.send_message.assert_awaited_once()
    assert not cards(home, "pending")
    assert (
        bot.send_message.await_args.kwargs["reply_markup"]
        .inline_keyboard[-1][0]
        .callback_data.startswith("variant:")
    )


def test_jobicy():
    data = {
        "id": 123,
        "url": "https://jobicy.com/jobs/123-mobile",
        "jobTitle": "Mobile Engineer",
        "companyName": "Test",
        "jobGeo": "Europe",
        "jobDescription": "Flutter",
    }
    assert remote_posts("jobicy", json.dumps({"jobs": [data]}))[0].body == "Remote Europe\nFlutter"
    data["url"] = "https://evil.invalid/jobs/123-mobile"
    with pytest.raises(ValueError):
        remote_posts("jobicy", json.dumps({"jobs": [data]}))


def test_local_permit_and_onsite(home):
    from jobpilot.advice import conditions
    from jobpilot.app import read
    from jobpilot.insights import analyse

    prefs = read(home)[1].model_copy(update={"exclude_us_local": True, "work_country": "ES"})
    body = "You must be work authorized in the United States without the need for new visa sponsorship."
    info = analyse("Mobile", body, prefs, place="Chicago")
    assert "дозвіл" in info.hidden
    assert not analyse("Mobile", "No sponsorship", prefs, place="Chicago").hidden
    info = analyse("Mobile", "Flutter", prefs, place="Stockholm OnSite")
    assert info.mode == "On-site"
    assert conditions("Flutter", info, prefs, "Stockholm OnSite").location_rank == -1
