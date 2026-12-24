import pytest

from jobpilot.advice import review
from jobpilot.app import init
from jobpilot.feeds import Post
from jobpilot.insights import analyse
from jobpilot.profile import Pay, Preferences, Profile
from jobpilot.queue import cards, gaps, ingest

P = Preferences(
    roles=["Mobile"],
    modes=["remote", "hybrid"],
    preferred_regions=[],
    work_country="ES",
    relocation_worldwide=True,
    pay=Pay(minimum=3000, currency="EUR", basis="net", period="month"),
)
C = Profile(
    name="Example",
    title="Mobile",
    skills=["Flutter", "Dart", "BLoC", "Swift", "Kotlin", "Android", "iOS"],
    english="B1",
    facts=[
        {
            "id": "demo",
            "source": "example",
            "claim": "Example",
            "project": "Example",
            "skills": ["UX", "Ownership", "FinTech"],
        }
    ],
)


def assess(body, p=P, place=""):
    title = "Mobile Engineer"
    return review(title, body, C, p, analyse(title, body, p), place)


@pytest.mark.parametrize(
    "body,expected",
    [
        ("€3000 net/month", "match"),
        ("€36,000 net/year", "match"),
        ("€2500-3600 net/month", "range"),
        ("up to €4500 net/month", "range"),
        ("€5200 gross/month", "unknown"),
        ("€5000", "unknown"),
        ("€2200 net/month", "low"),
        ("CAD $4000 per month", "unknown"),
    ],
)
def test_net(body, expected):
    assert analyse("Mobile", body, P, 1.2).pay_state == expected


def test_cad():
    a = analyse("Mobile", "Base pay range per year: CAD $180,000 - $240,000", P, 1.2)
    assert "CAD" in a.money and "рік" in a.money and not a.hidden and "ЄЦБ" not in a.pay_note


def test_geo():
    x = assess("Remote. No visa sponsorship.")
    assert "не вказані" in x.conditions.geo and not x.conditions.conflict
    for text in ("Spain only", "EU only", "Remote from Spain"):
        c = assess(text).conditions
        assert not c.authorized and "не підтверджено" in c.authorization
    assert "релокацію" in assess("Remote", place="Remote Canada").conditions.geo
    assert (
        "графік GMT-5 to GMT+1"
        in assess("Anywhere in Europe. GMT-5 to GMT+1").conditions.constraints
    )
    assert "Кілька" in assess("remote from Canada or Spain").conditions.geo


def test_work_permit():
    text = "Spain only. Must have right to work in Spain. No visa sponsorship. Flutter Dart BLoC."
    for flag in (True, False, None):
        q = P.model_copy(update={"work_authorization": {} if flag is None else {"ES": flag}})
        x = assess(text, q)
        assert x.conditions.conflict is (flag is False)
        assert x.conditions.authorized is (flag is True)
        assert x.match.technical == 100
        assert x.priority == {True: 4, False: 0, None: 2}[flag]


def test_product_and_tech_independent():
    x = assess(
        "Own the product. Product taste. User interviews. Banking. Requirements: Swift UI or Kotlin Jetpack Compose. Python, iOS, Android."
    )
    assert x.product_score == "2/3" and x.domain == ["FinTech — Example"]
    assert x.match.technical == 33 and x.match.verify == ["SwiftUI / Jetpack Compose", "Python"]
    assert "Example" in x.product[0]
    assert assess("Fintech. Dart").product_score == "—"


def test_sections_and_noise():
    x = assess(
        "Nice to have: BLE. Requirements: Flutter Dart BLoC. Work with the rest of the team and a payment provider. English C1."
    )
    assert x.match.technical == 100 and x.match.hits == ["Flutter", "Dart", "BLoC"]
    assert x.priority == 2 and "C1" in x.advice
    assert assess("Remote. Flutter only.").match.technical is None


def test_priority_and_gaps(tmp_path):
    h = tmp_path / "private"
    init(h)
    (h / "profile.json").write_text(C.model_dump_json())
    (h / "preferences.json").write_text(P.model_dump_json())
    ingest(
        h,
        [
            Post("dou", str(i), "", "Mobile Engineer", None, "Flutter Dart BLoC. " + b)
            for i, b in enumerate(
                ["Product taste.", "English B2. User interviews.", "English B2. US only."]
            )
        ],
    )
    assert "Product taste" in cards(h, "new")[0]["description"]
    text = gaps(h)
    assert "B2 (профіль B1) — 2" in text and "Інтерв’ю" in text


def test_review_regressions():
    assert "не вказані" in assess("Email us only if you have questions.").conditions.geo
    q = P.model_copy(update={"work_authorization": {"GB": False, "ES": True}})
    c = assess("Right to work in the UK or Spain", q).conditions
    assert c.authorized and not c.conflict
    x = assess("Requirements: Dart. We handle the rest. We are a healthcare provider.")
    assert x.match.hits == ["Dart"] and not x.match.verify
    assert assess("Kotlin. Flutter experience is not required.").match.hits == ["Kotlin"]


def test_personal_example_is_grounded():
    candidate = C.model_copy(deep=True)
    candidate.facts[0].highlight = "Illustrative UX case"

    def check(text):
        return review("Mobile", text, candidate, P, analyse("Mobile", text, P))

    assert "Illustrative UX case" in check("Product taste").highlight
    assert not check("Flutter and Dart").highlight
