import asyncio
import hashlib
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from jobpilot import menu, shortlist
from jobpilot import semantic as s
from jobpilot.app import database, init, read
from jobpilot.bot import Pilot, commands
from jobpilot.feeds import Post
from jobpilot.i18n import tr
from jobpilot.queue import decide, flag, ingest, lookup


@pytest.fixture()
def home(tmp_path):
    h = tmp_path / "private"
    init(h)
    flag(h, "owner", "12")
    p, f = read(h)
    p.skills = ["Flutter", "Dart", "BLoC"]
    p.facts[0].skills = ["Ownership", "UX", "FinTech"]
    f.tracks = ["flutter"]
    f.work_country = "ES"
    f.exclude_us_local = True
    (h / "profile.json").write_text(p.model_dump_json())
    (h / "preferences.json").write_text(f.model_dump_json())
    ingest(
        h,
        [
            Post(
                "greenhouse",
                f"x:{i}",
                f"https://job-boards.greenhouse.io/x/jobs/{i}",
                "Flutter Developer",
                f"Example {i}",
                "Remote\nFlutter Dart BLoC. " + ("payments" if i in (1, 2) else "games"),
            )
            for i in range(1, 10)
        ],
    )
    with database(h) as c:
        c.exec_driver_sql("UPDATE recommendations SET points=70,tier=3")
        c.exec_driver_sql("UPDATE source_posts SET last_seen='2000-01-01' WHERE job_id=7")
        c.exec_driver_sql("UPDATE jobs SET status='review' WHERE id=8")
        c.commit()
    decide(h, 9, "skipped")
    return h


def fake(home, docs, queries):
    def v(text):
        return [1.0, 0.0] if "payments" in text or "перекази" in text else [0.0, 1.0]

    return list(map(v, docs)), list(map(v, queries))


def test_query_and_similar(home, monkeypatch):
    monkeypatch.setattr(s, "vectors", fake)
    assert {r["id"] for r in s.pool(home)} == set(range(1, 7))
    _, keys = s.search(home, "банківські перекази")
    assert [r[0].callback_data for r in keys.inline_keyboard] == ["pick:2", "pick:1"]
    decide(home, 2, "saved")
    _, keys = s.search(home, jid=2)
    assert [r[0].callback_data for r in keys.inline_keyboard] == ["pick:1"]
    assert not s.search(home, jid=9)[1]
    assert not s.search(home, jid=123)[1]
    with database(home) as c:
        c.exec_driver_sql(
            "UPDATE recommendations SET family=(SELECT family FROM recommendations WHERE job_id=2) WHERE job_id=1"
        )
        c.commit()
    assert not s.search(home, jid=2)[1]


def test_personal_reorder(home, monkeypatch):
    decide(home, 2, "saved")
    flag(home, "learning", "0")
    assert not s.recommend(home)[1]
    with database(home) as c:
        c.exec_driver_sql("UPDATE source_posts SET last_seen=current_timestamp WHERE job_id=7")
        c.commit()
    assert 1 not in [r["id"] for r in s.recommend(home)[0]]
    flag(home, "learning", "1")
    _, f = read(home)
    f.tracks = []
    f.packs = []
    (home / "preferences.json").write_text(f.model_dump_json())
    monkeypatch.setattr(s, "vectors", fake)
    before = lookup(home, 1)["points"]
    text, keys = shortlist.summary(home)
    assert keys.inline_keyboard[0][0].callback_data == "pick:1"
    assert tr("sem.saved") in text and lookup(home, 1)["points"] == before


def test_keyword_fallback(home):
    text, k = s.search(home, "payments")
    assert tr("sem.basic") in text and len(k.inline_keyboard) == 2
    assert not s.search(home, "volcanology")[1]
    assert not s.recommend(home)[1]


def test_cache_privacy(home, monkeypatch):
    monkeypatch.setattr(s, "ROOT", home.parent)
    binary = home.parent / ".venv/semantic/bin/python"
    binary.parent.mkdir(parents=True)
    binary.touch()
    seen = []

    def run(cmd, *, input, **kwargs):
        seen.append(json.loads(input))
        return NS(stdout=json.dumps([[1.0] + [0.0] * 383] * len(seen[-1])))

    monkeypatch.setattr(s.subprocess, "run", run)
    monkeypatch.setattr(s, "MAX_CACHE", 2)
    assert s.vectors(home, ["a", "b"], ["secret"])
    assert s.vectors(home, ["a", "b"], ["secret"])
    assert seen == [["secret", "a", "b"], ["secret"]]
    assert s.vectors(home, ["a", "c"], [])
    assert seen[-1] == ["c"]
    files = list((home / "cache").iterdir())
    assert len(files) == 2
    assert not any(
        hashlib.sha256((s.VERSION + "secret").encode()).hexdigest() in p.name for p in files
    )
    monkeypatch.setattr(s.subprocess, "run", lambda *a, **k: NS(stdout="[[0]]"))
    assert s.vectors(home, [], ["query"]) is None


def test_owner_search(home):
    pilot = Pilot(home)
    assert len(commands()) == 5 and "find" in menu.ACTIONS
    msg = NS(
        reply_text=AsyncMock(return_value=NS(message_id=3)),
        text="payments",
        reply_to_message=NS(message_id=3, text=""),
    )
    u = NS(
        effective_user=NS(id=12, is_bot=False),
        effective_chat=NS(type="private", id=12),
        message=msg,
    )

    async def run():
        tasks = []
        ctx = NS(application=NS(create_task=lambda task: tasks.append(asyncio.create_task(task))))
        await pilot.find(ctx, msg)
        u.effective_chat.id = u.effective_user.id = 13
        await pilot.search_reply(u, ctx)
        assert pilot.search_prompt and not tasks
        u.effective_chat.id = u.effective_user.id = 12
        msg.reply_to_message.message_id = 4
        await pilot.search_reply(u, ctx)
        assert not tasks
        msg.reply_to_message.message_id = 3
        await pilot.search_reply(u, ctx)
        await asyncio.gather(*tasks)
        assert len(tasks) == 1 and not pilot.search_busy and not pilot.search_prompt
        assert msg.reply_text.await_args.kwargs["reply_markup"]
        pilot.search_prompt = (3, 0)
        await pilot.search_reply(u, ctx)
        assert msg.reply_text.await_args.args[0] == tr("sem.expired")

    asyncio.run(run())


def test_skip_during_inference(home, monkeypatch):
    def change(h, docs, queries):
        decide(h, 1, "skipped")
        return fake(h, docs, queries)

    monkeypatch.setattr(s, "vectors", change)
    _, keys = s.search(home, "перекази")
    assert [r[0].callback_data for r in keys.inline_keyboard] == ["pick:2"]


def test_inference_failure(home, monkeypatch):
    def fail(*args):
        raise TimeoutError()

    monkeypatch.setattr(s, "encode", fail)
    assert not s.recommend(home)[1]
    assert tr("sem.basic") in s.search(home, "payments")[0]
