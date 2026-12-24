import asyncio
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from telegram.error import TimedOut

from jobpilot import shortlist
from jobpilot.app import database, init, read
from jobpilot.feeds import Post, rank
from jobpilot.personal import preferences
from jobpilot.presentation import card
from jobpilot.queue import decide, flag, grouped, ingest, lookup, reclassify


@pytest.fixture
def h(tmp_path):
    path = tmp_path / "private"
    init(path)
    flag(path, "owner", "12")
    p, f = read(path)
    p.skills = ["Flutter", "Dart", "BLoC"]
    p.facts[0].skills = ["Ownership", "UX", "FinTech"]
    f.work_country = "ES"
    f.exclude_us_local = True
    (path / "profile.json").write_text(p.model_dump_json())
    (path / "preferences.json").write_text(f.model_dump_json())
    return path


def post(i, body="", place="Remote", title="Flutter Developer"):
    return Post(
        "greenhouse",
        f"x:{i}",
        f"https://job-boards.greenhouse.io/x/jobs/{i}",
        title,
        f"Example {i}",
        place + "\nFlutter Dart BLoC. " + body,
    )


@pytest.mark.parametrize(
    ("title", "body", "ok"),
    [
        ("Senior Product Engineer", "Build iOS apps", True),
        ("Product Engineer", "Build a backend", False),
        ("Product Engineer, Hardware", "Flutter", False),
        ("Product Engineer, Mobile", "", True),
        ("Junior Product Engineer", "Flutter", False),
        ("Product Designer", "Flutter mobile", False),
        ("Senior Product Software Engineer", "Android", True),
    ],
)
def test_adjacent(h, title, body, ok):
    assert bool(rank(Post("dou", "0", "", title, None, body), read(h)[1])) == ok


def test_fit(h):
    ingest(
        h,
        [
            post(1),
            post(
                2,
                "Own the product and improve user experience. Fintech. Our app.",
                "Remote Spain",
                "Senior Mobile Product Engineer",
            ),
        ],
    )
    r = lookup(h, 2)
    assert r["points"] > lookup(h, 1)["points"]
    p, f = read(h)
    text, _ = card(r, f, profile=p, details=True)
    assert "Доцільність" in text and "власний продукт" in text and "високий" in text
    assert grouped(h, "top")[0]["id"] == 2


def test_training(h):
    ingest(h, [post(i) for i in range(1, 9)])
    start = lookup(h, 8)["points"]
    decide(h, 1, "saved")
    assert lookup(h, 8)["points"] == start
    for i in range(2, 7):
        decide(h, i, "saved")
    assert lookup(h, 8)["points"] == start + 8
    reclassify(h)
    assert lookup(h, 8)["points"] == start + 8
    flag(h, "learning", "0")
    reclassify(h)
    assert lookup(h, 8)["points"] == start


def test_skip(h):
    ingest(h, [post(i, place="Remote UK") for i in range(1, 4)])
    start = lookup(h, 3)["points"]
    for i in (1, 2):
        decide(h, i, "skipped")
        with pytest.raises(PermissionError):
            shortlist.reason(h, 13, i, "stack")
        assert shortlist.reason(h, 12, i, "geo")
        assert not shortlist.reason(h, 12, i, "stack")
    # One pre-13.6 row and one current row must still contribute together.
    with database(h) as c:
        q = c.exec_driver_sql
        assert preferences(q) == {("geo", "relocation"): -2}
        q("""UPDATE feedback SET tags=json_set(tags,'$.geo','релокація') WHERE job_id=1""")
        q("""UPDATE recommendations SET tags=json_set(tags,'$.geo','релокація') WHERE job_id=3""")
        assert preferences(q) == {("geo", "relocation"): -2}
        from jobpilot.personal import rerank

        rerank(q)
        c.commit()
    assert lookup(h, 3)["points"] == start - 2


def test_variants(h):
    from dataclasses import replace

    ingest(
        h,
        [
            replace(post(i, "Dart " * 70, area), company="Example")
            for i, area in enumerate(["Spain", "Germany", "France"], 1)
        ],
    )
    assert len(grouped(h, "top")) == 1
    decide(h, 1, "saved")
    decide(h, 2, "saved")
    assert not lookup(h, 3)["learned"]


@pytest.mark.parametrize("fail", [True, False])
def test_daily(h, fail):
    ingest(h, [post(i) for i in range(1, 9)] + [post(9, place="Remote US only")])
    decide(h, 1, "saved")
    decide(h, 2, "skipped")
    with database(h) as c:
        c.exec_driver_sql("UPDATE source_posts SET last_seen='2000-01-01' WHERE job_id=8")
        c.commit()
    assert {r["id"] for r in grouped(h, "top")} == {3, 4, 5, 6, 7}
    bot = AsyncMock()
    if fail:
        bot.send_message.side_effect = TimedOut()

    async def run(hour):
        now = datetime(2027, 3, 28, hour, 15, tzinfo=shortlist.ZONE)
        await asyncio.gather(*(shortlist.daily(h, 12, bot, now) for _ in range(2)))

    asyncio.run(run(8))
    flag(h, "paused", "1")
    asyncio.run(run(9))
    flag(h, "paused", "0")
    bot.send_message.assert_not_called()
    asyncio.run(run(10))
    asyncio.run(run(11))
    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.kwargs["chat_id"] == 12
    assert len(bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard) == 5
    assert ("не підтверджено" in shortlist.settings(h, 12)[0]) == fail


def test_country_list_and_specialization(h):
    body = "Candidates must be living in (or willing to relocate to) either Germany, France, Italy, Serbia, Portugal, or Spain. Native iOS expertise."
    ingest(h, [post(1, body, "Paris, France Remote", "Senior Product Engineer - iOS/Swift")])
    row = lookup(h, 1)
    assert "ES · висока" in row["explanation"]
    assert "нативний досвід" in row["explanation"]


def test_language_warning(h):
    ingest(h, [post(1), post(2, "English C1 required.")])
    assert lookup(h, 1)["points"] > lookup(h, 2)["points"]
    assert "English C1" in lookup(h, 2)["explanation"]


def test_boundaries(h):
    from types import SimpleNamespace

    from jobpilot.bot import Pilot

    ingest(h, [post(1), post(2)])
    pilot = Pilot(h)
    cb = SimpleNamespace(
        answer=AsyncMock(), edit_message_reply_markup=AsyncMock(), edit_message_text=AsyncMock()
    )

    def click(action, owner=12, kind="private"):
        cb.data = action
        u = SimpleNamespace(
            effective_user=SimpleNamespace(id=owner, is_bot=False),
            effective_chat=SimpleNamespace(id=owner, type=kind),
            callback_query=cb,
        )
        asyncio.run(pilot.callback(u, None))

    click("skip:1", 13)
    click("skip:1", kind="group")
    assert lookup(h, 1)["status"] == "new"
    click("skip:1")
    click("reason:1:stack")
    click("tune:learning:0")
    click("save:2")
    with database(h, True) as c:
        assert c.exec_driver_sql("select reason from feedback").scalars().all() == ["stack"]
    click("tune:daily:0")
    assert flag(h, "daily") == "0"


def test_applications_excluded(h):
    from pathlib import Path

    from jobpilot import applications, approvals
    from jobpilot.drafts import prepare

    path = h / "resume.json"
    path.write_bytes(Path("examples/resume.json").read_bytes())
    path.chmod(0o600)
    ingest(
        h,
        [
            Post(
                "ashby",
                "test:1",
                "https://jobs.ashbyhq.com/test/1",
                "Flutter Developer",
                "Example",
                "Remote Spain\nFlutter Dart BLoC",
            )
        ],
    )
    assert grouped(h, "top")
    folder, _ = prepare(h, 1)
    token, _, _ = approvals.begin(h, 12, folder.name)
    approvals.delivered(h, 12, token)
    approvals.decide(h, 12, token, "approve")
    key = applications.form(h, 12, token)[0]
    applications.advance(h, 12, key, "reported")
    assert not grouped(h, "top")
