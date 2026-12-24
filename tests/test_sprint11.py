import json

import pytest

from jobpilot.app import database, init, read
from jobpilot.boards import alert
from jobpilot.career import TRACKS, routes
from jobpilot.feeds import Post, rank
from jobpilot.matching import evaluate
from jobpilot.presentation import card
from jobpilot.queue import ingest, lookup, reclassify

JOB = "Senior AI-Native Engineer | Remote"
DESC = (
    "Remote worldwide. Requirements: Build product with agents across Python and TypeScript. "
    "Write and share skills, hooks and review agents. Own work end to end. "
    "Build our MCP server. Nice to have: Kubernetes and GCP. "
    "Do you speak English fluently, both in writing and speaking (C1 or higher)?"
)


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "private"
    init(h)
    p, f = read(h)
    f.tracks = list(TRACKS)
    f.exclude_us_local = True
    p.english = "B2"
    p.years = {"розробка": 8}
    p.facts[0].skills = [
        "Python",
        "AI agents",
        "Agent skills",
        "Agent hooks",
        "MCP tools",
        "Claude Code",
        "Ownership",
    ]
    (h / "preferences.json").write_text(f.model_dump_json())
    (h / "profile.json").write_text(p.model_dump_json())
    return h


@pytest.mark.parametrize(
    "title,body,key",
    [
        ("Senior Mobile Product Engineer", "", "mobile_product"),
        (JOB, DESC, "ai_native"),
        ("AI Automation Engineer", "", "ai_automation"),
        ("Product Engineer", "Ship features with Python and React", "product"),
        ("Senior Flutter Developer", "", "flutter"),
        ("AI Agent Developer", "", "agents"),
        ("Founding Engineer", "Build customer apps with Flutter", "founding"),
        ("Python Automation Developer", "", "python"),
        ("Technical Lead", "Lead a team building software with Python", "lead"),
        ("AI Solutions Engineer", "", "solutions"),
        ("Інженер з автоматизації ШІ", "", "ai_automation"),
        ("Розробник ШІ-агентів", "", "agents"),
        ("Senior Software Engineer", "Build AI agents with Python and LLM APIs", "agents"),
        ("Senior Python Developer", "Automate workflows via APIs", "python"),
        ("Founding Product Engineer", "Build a fintech product using Python", "founding"),
    ],
)
def test_tracks(home, title, body, key):
    f = read(home)[1]
    assert rank(Post("dou", "0", "", title, None, body), f)
    assert key in routes(title, body, f.tracks)


@pytest.mark.parametrize(
    "title,body",
    [
        ("Product Engineering Manager", "Mobile Python"),
        ("Product Engineer, Hardware", "Flutter"),
        ("Junior AI Agent Developer", "Python"),
        ("AI Solutions Sales Engineer", "Python"),
        ("QA Automation Engineer", "Python and Claude Code"),
        ("Python Test Automation Developer", "API"),
        ("Accountant", "We build AI agents using Python"),
        ("Founding Engineer", "Robotics and hardware"),
        ("Senior Software Engineer", "We are an AI company. Use Claude Code to write Go."),
        ("Technical Lead", "Civil engineering"),
        ("Product Engineer", "Build mechanical parts"),
        ("ML Research Scientist", "AI agents in Python"),
        ("PLC Automation Engineer", "Python"),
        ("Python Developer", "Build backend systems using Django"),
        ("AI Engineer", "train models using pytorch"),
    ],
)
def test_noise(home, title, body):
    assert not rank(Post("dou", "0", "", title, None, body), read(home)[1])


def test_reference(home):
    post = alert(JOB + "\n" + DESC, read(home)[1])
    ingest(home, [post, post])
    reclassify(home)
    p, f = read(home)
    r = lookup(home, 1)
    m = evaluate(post.title, post.body, p)
    assert "Python" in m.hits and "AI agents" in m.hits
    assert {"TypeScript", "MCP server"} <= set(m.verify)
    assert "Kubernetes" not in m.verify and "GCP" not in m.verify
    assert any("C1" in x for x in m.verify)
    assert "MCP tools" not in m.hits
    text, _ = card(r, f, profile=p, details=True)
    assert "AI-Native Engineer" in text and "C1" in text and "TypeScript" in text
    with database(home, True) as c:
        rows = c.exec_driver_sql("SELECT tier,tags FROM recommendations").all()
        assert (
            len(rows) == 1
            and rows[0][0] <= 2
            and json.loads(rows[0][1])["role"] == "AI-Native Engineer"
        )
        assert not c.exec_driver_sql("select count(*) from applications").scalar()


def test_expertise(home):
    p, f = read(home)
    m = evaluate(
        "Python Automation Engineer", "5+ years of experience with Python. REST and pytest", p
    )
    assert not any("8+" in s for s in m.hits)
    assert any("Python" in s and "5" in s for s in m.verify)
    assert not rank(Post("dou", "1", "", JOB, None, DESC), f.model_copy(update={"tracks": []}))
    assert not rank(
        Post("dou", "1", "", JOB, None, DESC), f.model_copy(update={"tracks": ["lead"]})
    )


def test_location(home):
    ingest(
        home,
        [
            Post(
                "dou",
                "5",
                "",
                JOB,
                None,
                "US only. No sponsorship. Requirements: Python, AI agents and Claude Code.",
            )
        ],
    )
    assert lookup(home, 1)["status"] == "review"


@pytest.mark.parametrize(
    "title,body,want",
    [
        ("Senior Flutter Engineer, Sales Platform", "", ("flutter",)),
        ("Engineering Lead", "Python", ("lead",)),
        ("Product Engineer", "Python REST. Customers use mobile apps.", ("product",)),
        ("Automation Engineer", "Python test automation", ()),
        ("Senior Software Engineer", "Build release notes\nOur company sells AI agents", ()),
        ("Product Engineer", "CAD software", ()),
        ("AI/LLM Engineer", "Build AI agents", ("agents",)),
    ],
)
def test_track_boundaries(title, body, want):
    assert routes(title, body, TRACKS) == want
