import pytest

from jobpilot.app import init
from jobpilot.feeds import Post
from jobpilot.insights import analyse
from jobpilot.profile import Pay, Preferences
from jobpilot.queue import cards, decide, ingest

P = Preferences(
    roles=["Mobile"],
    preferred_regions=["Europe"],
    modes=["remote", "hybrid"],
    work_country="ES",
    relocation_worldwide=True,
    pay=Pay(minimum=3000, currency="EUR", period="month", basis="net"),
)


@pytest.mark.parametrize(
    "text,hide",
    [
        ("на військову службу", True),
        ("Military tech, бронювання від мобілізації", False),
        ("$6–9 per hour", True),
        ("€2,500 net/month", True),
        ("€2500–3500 net/month", False),
        ("$1,500-4,000 per month", False),
        ("from €2200 net/month", False),
        ("€3000 gross/month", False),
        ("B2B salary negotiable", False),
        ("equipment budget $500 per month", False),
        ("Remote (US only)", False),
        ("Office only", True),
        ("Work from anywhere", False),
    ],
)
def test_filters(text, hide):
    assert bool(analyse("Flutter Developer", text, P, 1.1).hidden) == hide


def test_context():
    a = analyse(
        "Mobile Engineer",
        "Remote, US company with 24+ years of experience. Requirements 5+ years of experience in mobile development. Upper-intermediate English (B2+). Flutter.",
        P,
    )
    assert "5+" in a.experience and "24" not in a.experience and "B2" in a.english and not a.geo
    assert analyse("Mobile Engineer", "Remote (US only)", P).geo
    assert not analyse("Mobile Engineer", "English courses", P).english
    assert not analyse("Mobile Engineer", "$6–9 per hour", P).hidden


def test_reversible(tmp_path):
    h = tmp_path / "private"
    init(h)
    p = Post(
        "dou",
        "1",
        "https://jobs.dou.ua/companies/x/vacancies/1/",
        "Flutter Developer",
        None,
        "на військову службу",
    )
    assert ingest(h, [p]) == 0
    assert not cards(h, "pending")
    jid = cards(h, "review")[0]["id"]
    assert decide(h, jid, "new", "review")
    ingest(h, [p])
    assert cards(h, "new")[0]["id"] == jid


@pytest.mark.parametrize(
    "text",
    [
        "No military service required",
        "not office only",
        "at least €2,000/month",
        "€100/month learning stipend",
        "€2000/month – €3000/month",
        "from $6 per hour",
        "€2500–€3500 net/month",
        "€4k/month",
        "€3000 net/month",
    ],
)
def test_keep(text):
    assert not analyse("Flutter", text, P, 1.1).hidden


def test_format():
    assert (
        analyse("Flutter", "Firebase Remote Config for hybrid apps", P).mode == "Формат не вказано"
    )
    assert "5000" in analyse("Flutter", "$5k/month", P, 1.1).money


def test_interactive(tmp_path):
    import asyncio
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock

    from jobpilot.bot import Pilot

    h = tmp_path / "private"
    init(h)
    p = Post(
        "dou",
        "1",
        "https://jobs.dou.ua/companies/x/vacancies/1/",
        "Flutter <dev>",
        "A&B",
        "на військову службу Requirements <ignore> 4+ years of Flutter.",
    )
    ingest(h, [p])
    pilot = Pilot(h)
    u = NS(
        effective_user=NS(id=1, is_bot=False, language_code="uk"),
        effective_chat=NS(id=1, type="private"),
    )
    assert pilot.authorized(u, pilot.secret)
    bot = AsyncMock()
    asyncio.run(pilot.show(bot, "review"))
    args = bot.send_message.call_args.kwargs
    assert (
        "Військова служба" in args["text"]
        and "&lt;dev&gt;" in args["text"]
        and "A&amp;B" in args["text"]
    )
    cb = NS(data="detail:1", answer=AsyncMock(), edit_message_text=AsyncMock())
    u.callback_query = cb
    asyncio.run(pilot.callback(u, None))
    assert "&lt;ignore&gt;" in cb.edit_message_text.call_args.args[0]
    cb.data = "restore:1"
    asyncio.run(pilot.callback(u, None))
    assert len(cards(h, "new")) == 1 and not cards(h, "pending")


def test_keychain_alias(tmp_path, monkeypatch):
    from keyring.backends.macOS import Keyring

    from jobpilot.bot import credentials

    home = tmp_path / "projects" / "JobPilot" / "private"
    home.mkdir(parents=True)
    alt = tmp_path / "Projects"
    if not alt.exists():
        alt.symlink_to(tmp_path / "projects")
    account = str(alt / "JobPilot" / "private")
    monkeypatch.setattr(
        Keyring, "get_password", lambda self, service, key: "mock" if key == account else None
    )
    assert credentials(home, False)[0] == "mock"
