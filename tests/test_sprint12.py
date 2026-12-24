import asyncio
import html
import json

import httpx
import pytest

from jobpilot.app import init, read
from jobpilot.boards import alert, canonical
from jobpilot.discovery import hacker_news, listings
from jobpilot.feeds import REMOTE, fetch
from jobpilot.insights import analyse
from jobpilot.queue import ingest, lookup


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "private"
    init(h)
    return h


@pytest.mark.parametrize(
    "raw,link",
    [
        (
            "www.linkedin.com/comm/jobs/view/123?midToken=PRIVATE",
            "https://www.linkedin.com/jobs/view/123",
        ),
        (
            "https://www.wellfound.com/jobs/321-example?token=PRIVATE",
            "https://wellfound.com/jobs/321-example",
        ),
    ],
)
def test_forward(home, raw, link):
    post = alert(
        f"From: Secret\nHi Secret,\nFlutter Developer\nRemote Flutter Dart\n{raw}\nThis email was intended for Secret",
        read(home)[1],
    )
    assert post.url == link
    assert "Secret" not in post.body and "PRIVATE" not in post.body
    assert ingest(home, [post, post]) == 1


def test_digest(home):
    with pytest.raises(ValueError):
        alert(
            "Flutter Developer\nhttps://wellfound.com/jobs/123-a https://wellfound.com/jobs/456-b",
            read(home)[1],
        )


@pytest.mark.parametrize(
    "url",
    [
        "https://wellfound.com.evil.test/jobs/1",
        "https://www.linkedin.com/comm/jobs/view/42/extra",
        "https://news.ycombinator.com/item?id=2&secret=abc",
        "https://www.ycombinator.com/companies/x/jobs/../other",
        "http://wellfound.com/jobs/123",
    ],
)
def test_hosts(url):
    assert not canonical(url)


@pytest.mark.parametrize("remote", [True, False, None, "false"])
def test_europe(remote):
    item = {
        "slug": "flutter-123",
        "title": "Flutter Developer",
        "company_name": "Example",
        "location": "Berlin",
        "description": "<b>Dart</b>",
        "remote": remote,
        "url": "https://www.arbeitnow.com/jobs/companies/example/flutter-123",
    }
    posts = listings("arbeitnow", json.dumps({"data": [item, dict(item, slug="bad"), None]}))
    assert len(posts) == 1
    assert posts[0].body.startswith("Remote ") == (remote is True)


def yc():
    job = {
        "id": 8,
        "title": "Flutter Developer",
        "location": "Seattle",
        "companyName": "Demo",
        "url": "/companies/demo/jobs/abc",
        "visa": "US citizen/visa only",
        "applyUrl": "https://example.org/SECRET",
    }
    data = html.escape(json.dumps({"props": {"jobPostings": [job]}}))
    return listings("yc", f'<div data-page="{data}">'.encode())[0]


def test_yc(home):
    p = yc()
    f = read(home)[1]
    f.exclude_us_local = True
    assert "SECRET" not in p.body
    assert analyse(p.title, p.body, f, place="Seattle").hidden
    with pytest.raises(ValueError):
        listings("yc", b"<html>missing</html>")


def test_hn(home):
    requested = []

    def reply(request):
        assert request.url.host == "hacker-news.firebaseio.com"
        requested.append(request.url.path)
        n = int(request.url.path.split("/")[-1].split(".")[0])
        if n == 1:
            return httpx.Response(503)
        if n == 2:
            return httpx.Response(200, content=b"null")
        return httpx.Response(
            200,
            json={
                "id": n,
                "type": "job",
                "title": "Company is hiring a Flutter Developer",
                "dead": n == 3,
                "deleted": n == 4,
                "url": yc().url if n == 5 else "https://example.org/SECRET",
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as c:
            return await hacker_news(c, json.dumps([True, "bad", 1, 1, *range(2, 20)]))

    rows = asyncio.run(run())
    assert len(requested) == 12 and len(rows) == 8
    assert rows[1].url == "https://news.ycombinator.com/item?id=6"
    assert ingest(home, [rows[0], yc()]) == 1
    assert lookup(home, 1)["source"] == "yc"


def test_bound():
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * 4000001))
        ) as client:
            await fetch(client, "yc", REMOTE["yc"][0])

    with pytest.raises(ValueError, match="oversize"):
        asyncio.run(run())


@pytest.mark.parametrize("start", ["Hi Secret, Flutter Developer", "Subject: Flutter Developer"])
def test_headers(home, start):
    msg = f"> From: Secret\n*To:* Secret\nCc: Secret\nReply-To: Secret\n{start} https://linkedin.com/jobs/view/123\nDart and Flutter required"
    result = alert(msg, read(home)[1])
    assert result.title == "Flutter Developer" and "Secret" not in result.body
    assert result.url.endswith("/123")
    with pytest.raises(ValueError):
        alert(msg + "\nSubject: https://wellfound.com/jobs/999", read(home)[1])
