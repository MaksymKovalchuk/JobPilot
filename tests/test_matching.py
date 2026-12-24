import pytest

from jobpilot.app import init, read
from jobpilot.feeds import Post
from jobpilot.matching import evaluate
from jobpilot.presentation import card
from jobpilot.profile import Profile
from jobpilot.queue import cards, ingest, reclassify


@pytest.fixture
def profile():
    return Profile(
        name="Example",
        title="Mobile",
        english="B1",
        skills=["Flutter", "BLoC", "Dart", "iOS", "WebSockets"],
        years={"Flutter": 5, "Mobile": 7},
        facts=[
            {
                "id": "test",
                "project": "A & B",
                "claim": "Test driven",
                "source": "interview",
                "skills": ["TDD"],
            }
        ],
    )


@pytest.mark.parametrize(
    "options",
    [
        "Bloc, Provider, Riverpod, or similar",
        "Provider, Riverpod, Bloc or similar",
        "Bloc or Riverpod",
        "WebSockets or Socket.IO",
    ],
)
def test_alternatives(profile, options):
    m = evaluate(
        "Flutter Developer", f"Requirements: Dart. {options}. Nice to have: Firebase, TDD.", profile
    )
    assert m.percent == 100 and m.extras == ["TDD"] and not m.verify and m.maximum == 5


def test_evidence(profile):
    assert evaluate("Flutter", "Remote", profile).percent is None
    m = evaluate(
        "Flutter",
        "7+ years in mobile development. 6+ years of Flutter experience. English B2. TDD. No Kotlin required.",
        profile,
    )
    assert m.points == 6 and m.maximum == 11 and m.evidence == ["A & B · TDD"]
    assert len(m.verify) == 2 and "Flutter" in m.verify[0] and "B2" in m.verify[1]


def test_order_and_card(tmp_path, profile):
    h = tmp_path / "private"
    init(h)
    (h / "profile.json").write_text(profile.model_dump_json())
    posts = [
        Post("dou", str(i), f"https://jobs.dou.ua/{i}/", "Flutter Developer", None, body)
        for i, body in enumerate(
            [
                "Dart. TDD.",
                "Flutter від 1 року. Dart. Google Maps або Mapbox. 2D/3D-тайлами.",
                "Remote",
            ]
        )
    ]
    ingest(h, posts)
    reclassify(h)
    rows = cards(h, "new")
    assert [r["description"] for r in rows] == [p.body for p in posts]
    prefs = read(h)[1]
    text, _ = card(rows[0], prefs, profile=profile, details=True)
    assert "100%" in text and "A &amp; B" in text
    text, _ = card(rows[1], prefs, profile=profile)
    assert "50%" in text and "картами" in text
    assert "Замало" in card(rows[2], prefs, profile=profile)[0]
