import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from jobpilot.app import database, init, read
from jobpilot.career import literal_role, routes
from jobpilot.drafts import prepare
from jobpilot.feeds import Post, rank
from jobpilot.insights import PayState, analyse
from jobpilot.matching import evaluate, groups
from jobpilot.presentation import card
from jobpilot.profile import Preferences
from jobpilot.profile_ui import profile_text
from jobpilot.queue import ingest, lookup


@pytest.fixture
def analyst(tmp_path):
    h = tmp_path / "private"
    init(h)
    for key in ["preferences", "profile", "resume"]:
        path = h / f"{key}.json"
        path.write_bytes(
            (Path(__file__).parents[1] / "examples" / f"analyst-{key}.json").read_bytes()
        )
        path.chmod(0o600)
    return h


def post(title):
    return Post(
        "dou",
        "1",
        "https://jobs.dou.ua/companies/example/vacancies/123/",
        title,
        "Example",
        "Remote worldwide. Requirements: SQL, Tableau and data validation.",
    )


@pytest.mark.parametrize(
    "role,title,want",
    [
        ("Python Developer", "Python Backend Engineer", True),
        ("Python Developer", "Python Full-Stack Engineer", True),
        ("Python Developer", "Flutter Developer", False),
        ("Python Developer", "Mobile Engineer", False),
        ("Python Developer", "Junior Python Developer", False),
        ("Junior Python Developer", "Junior Python Developer", True),
        ("QA Engineer", "QA Engineer", True),
        ("Civil Engineer", "Senior Civil Engineer", True),
        ("Recruiter", "Technical Recruiter", True),
        ("Product Designer", "Principal Product Designer", True),
        ("Registered Nurse", "Registered Nurse", True),
        ("C Developer", "C++ Developer", False),
    ],
)
def test_non_mobile(role, title, want):
    prefs = Preferences(roles=[role], modes=["remote"], preferred_regions=[])
    assert bool(rank(post(title), prefs)) == want


@pytest.mark.parametrize(
    "pack,title",
    [
        ("design", "UX Designer"),
        ("backend", "Backend Developer"),
        ("frontend", "Front-end Engineer"),
        ("qa", "QA Automation Engineer"),
        ("analytics", "BI Analyst"),
    ],
)
def test_packs(analyst, pack, title):
    p = read(analyst)[1]
    p.packs = [pack]
    assert rank(post(title), p) == 3
    assert not rank(post("Junior " + title), p)
    assert not rank(post("Sales " + title), p)


def test_combo(analyst):
    p = read(analyst)[1]
    p.packs = ["backend"]
    p.tracks = ["ai_native"]
    title = "AI Native Backend Engineer"
    assert set(routes(title, "", p.packs + p.tracks)) == {"ai_native", "backend"}
    assert rank(post(title), p) == 4
    assert literal_role("Developer (Flutter)", "Developer (Flutter).")
    assert groups("go to market C++ C#", ["Go", "C"]) == [["C#"]]


def test_catalog(analyst):
    p, f = read(analyst)
    job = post("Data Analyst")
    assert "Data Analyst" in profile_text(p, f)
    assert evaluate(job.title, job.body, p).technical == 100
    assert "Power BI" in evaluate(job.title, job.body + " Power BI", p).verify
    assert ingest(analyst, [job]) == 1
    assert "Data Analyst" in card(lookup(analyst, 1), f, profile=p)[0]
    folder, pack = prepare(analyst, 1)
    assert len(pack["cv"]) == 1
    assert "SQL" in pack["letter_text"]
    assert not any(x in json.dumps(pack).lower() for x in ("flutter", "mobile", "game"))
    prepare(analyst, 1, version=folder.name, verify_only=True)
    with database(analyst, True) as c:
        assert (
            json.loads(c.exec_driver_sql("select tags from recommendations").scalar())["role"]
            == "Data Analyst"
        )
        assert c.exec_driver_sql("select count(*) from applications").scalar() == 0


@pytest.mark.parametrize(
    "salary,state",
    [
        ("$65000 gross/year", PayState.MATCH),
        ("$4000 gross/month", PayState.LOW),
        ("$70 gross/hour", PayState.UNKNOWN),
        ("€70000 gross/year", PayState.UNKNOWN),
        ("$70000 net/year", PayState.UNKNOWN),
        ("$40000–75000 gross/year", PayState.RANGE),
    ],
)
def test_pay(analyst, salary, state):
    a = analyse("Data Analyst", salary, read(analyst)[1])
    assert a.pay_state == state
    assert a.salary_listed


def test_validation(analyst):
    p = read(analyst)[1]
    for key, value in [("timezone", "../x"), ("packs", ["unknown"])]:
        with pytest.raises(ValidationError):
            Preferences.model_validate({**p.model_dump(), key: value})
