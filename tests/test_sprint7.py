import asyncio
import json

import httpx
import pytest

from jobpilot.advice import conditions, review
from jobpilot.app import init, read
from jobpilot.boards import canonical
from jobpilot.feeds import remote_posts, scan
from jobpilot.insights import analyse
from jobpilot.presentation import card
from jobpilot.profile import Preferences
from jobpilot.queue import cards, ingest

P = Preferences(
    roles=["Flutter"],
    modes=["remote", "hybrid"],
    work_country="ES",
    preferred_regions=[],
    relocation_worldwide=True,
    exclude_us_local=True,
)


def check(body, p=P, place=""):
    return conditions(body, analyse("Flutter", body, p, place=place), p, place)


@pytest.mark.parametrize(
    ("body", "score"),
    [
        ("Remote from Spain, Germany or Poland", 2),
        ("Remote (Spain)", 2),
        ("Spain-only", 2),
        ("EU-only", 1),
        ("Remote within the EU", 1),
        ("Remote EMEA", 1),
        ("Remote Europe", 1),
        ("Remote Worldwide", 2),
        ("Remote worldwide except Spain", -1),
        ("Remote Worldwide excluding Brazil", 0),
        ("US or Canada only", -1),
        ("Remote from Poland", -1),
        ("Remote LATAM", -1),
        ("Remote US hours", 0),
        ("Email us only for questions", 0),
        ("Remote", 0),
        ("EU only except Spain", -1),
    ],
)
def test_geo(body, score):
    assert check(body).location_rank == score


@pytest.mark.parametrize(
    ("body", "visa"),
    [
        ("No visa sponsorship available", "немає"),
        ("Visa sponsorship is available", "пропонують"),
        ("We sponsor work visas", "пропонують"),
        ("We cannot provide visa sponsorship", "немає"),
        ("No sponsorship. Visa sponsorship offered.", "суперечливі умови"),
        ("Не надаємо візову підтримку", "немає"),
        ("Do you require visa sponsorship?", "не вказано"),
    ],
)
def test_visa(body, visa):
    c = check(body)
    assert c.visa == visa and not c.authorized and not c.conflict


def test_auth():
    p = P.model_copy(update={"work_authorization": {"ES": True, "GB": False}})
    assert not check("Remote Spain", p).authorized
    assert check("Right to work in Spain", p).authorized
    assert not check("Right to work in EU", p).authorized
    assert not check("Work permit in UK is not required", p).conflict
    assert check("Must be authorized to work in the UK", p).conflict
    assert check("Hybrid", place="Barcelona Hybrid").location_rank == 2
    assert analyse("Mobile", "Remote US only. Work from anywhere", P).hidden
    assert not analyse("Mobile", "US or Canada only", P).hidden


WWR = b"""<rss><channel><item><title>Example: Senior Flutter Engineer</title><region>Anywhere in the World</region><link>https://weworkremotely.com/remote-jobs/example-123</link><description>Flutter Dart</description></item></channel></rss>"""
REM = json.dumps(
    {
        "jobs": [
            {
                "id": 23,
                "title": "Senior Flutter Engineer",
                "company_name": "Example",
                "candidate_required_location": "Spain",
                "url": "https://remotive.com/remote-jobs/software-dev/flutter-23",
                "description": "Flutter Dart",
            }
        ]
    }
).encode()


def test_sources(tmp_path):
    home = tmp_path / "private"
    init(home)
    profile, _ = read(home)
    for name, data in (("wwr", WWR), ("remotive", REM)):
        rows = remote_posts(name, data)
        assert len(rows) == 1 and canonical(rows[0].url)
        assert ingest(home, rows + rows) == 1
        row = cards(home, "new")[0]
        text, kb = card(row, P, profile=profile)
        assert "Пріоритет" in text and "🛂" in text and "висока" in text
        assert kb.inline_keyboard[0][0].url == row["url"]
    body = "Flutter Dart and BLoC"
    scores = [
        review("Flutter", body, profile, P, analyse("Flutter", body, P), place).match.technical
        for place in ("Remote Spain", "Remote US", "")
    ]
    assert len(set(scores)) == 1 and scores[0] is not None
    with pytest.raises(ValueError):
        remote_posts("remotive", REM.replace(b"remotive.com", b"remotive.com.evil.org"))
    with pytest.raises(ValueError):
        remote_posts("wwr", WWR.replace(b"weworkremotely.com", b"remotive.com"))


def test_limits(tmp_path):
    home = tmp_path / "private"
    init(home)
    calls = []

    def reply(request):
        calls.append(request.url.host)
        return httpx.Response(503)

    for _ in range(2):
        asyncio.run(scan(home, httpx.MockTransport(reply)))
    for name in ("weworkremotely.com", "remotive.com"):
        assert calls.count(name) == 1


def test_live_patterns(tmp_path):
    home = tmp_path / "private"
    init(home)
    profile, _ = read(home)
    body = "Home based - Worldwide\nFlutter and Dart"
    title = "Web Engineer - Flutter"
    info = analyse(title, body, P)
    result = review(title, body, profile, P, info, "Home based - Worldwide")
    assert info.mode == "Remote" and result.conditions.location_rank == 2
    assert result.priority == 1 and "Суміжна" in result.advice
    area = "United States (Remote)"
    body = (
        area
        + "\nCandidates based in the US and Canada only, within the Eastern or Central time zones."
    )
    c = check(body, place=area)
    assert "US / CA" in c.geo and c.location_rank == -1
    assert any("Eastern" in item for item in c.constraints)
    assert "релокацію" not in check("Remote US only").geo
