import asyncio
from pathlib import Path

import pytest
from playwright.async_api import BrowserContext, BrowserType

from jobpilot import applications, approvals
from jobpilot.app import init, read
from jobpilot.browser import Assistant, destination, permitted
from jobpilot.drafts import prepare
from jobpilot.feeds import Post
from jobpilot.insights import analyse
from jobpilot.profile import Preferences
from jobpilot.queue import cards, decide, flag, ingest, reclassify

P = Preferences(
    roles=["Flutter"], modes=["remote", "hybrid"], preferred_regions=[], exclude_us_local=True
)


@pytest.mark.parametrize(
    "body",
    [
        "Remote (US only)",
        "Hybrid, NYC",
        "Hybrid in San Francisco",
        "US only",
        "Remote within the United States",
        "On-site in Seattle",
        "NYC - hybrid",
        "Must be based in USA",
        "Remote (US)",
        "гібрид у США",
        "Remote US",
        "Remote only in the US",
        "US Remote",
    ],
)
def test_us(body):
    assert analyse("Flutter", body, P).hidden


@pytest.mark.parametrize(
    "body",
    [
        "Remote worldwide. US company.",
        "Remote from the US or Spain",
        "Hybrid in Barcelona",
        "Hybrid in NYC or remote worldwide",
        "Email us only if interested",
        "US company seeking engineers in London",
        "Remote with US hours",
        "Hybrid US team based in London",
        "Only from Canada",
        "Remote US timezone",
        "US or Canada only",
        "Hybrid applications for a US client",
    ],
)
def test_keep(body):
    assert not analyse("Flutter", body, P).hidden


def test_reversible(tmp_path):
    h = tmp_path / "private"
    init(h)
    prefs = read(h)[1]
    prefs.exclude_us_local = True
    (h / "preferences.json").write_text(prefs.model_dump_json())
    ingest(h, [Post("greenhouse", "a", "", "Flutter Developer", "Example", "Remote US\nFlutter")])
    assert not cards(h, "new")
    jid = cards(h, "review")[0]["id"]
    assert decide(h, jid, "new", "review")
    reclassify(h)
    assert cards(h, "new")[0]["id"] == jid


URL = "https://jobs.ashbyhq.com/Example/abc"


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/jobs/view/123",
        "https://jobs.ashbyhq.com.evil.com/foo/abc",
        URL + "?redirect=bad",
        URL + "#frag",
        "https://jobs.ashbyhq.com@evil.com/foo/123",
        "http://jobs.lever.co/example/id",
    ],
)
def test_restricted(url):
    assert not destination(url)
    assert not permitted(url, destination(URL))


HTML = """<h1>Mobile Engineer</h1><form>
<label>Full name<input id="n"></label>
<label>Email<input type="email" id="e"></label>
<label>Phone<input value="existing"></label>
<label>Resume/CV<input id="cv" type="file"></label>
<label>Cover letter<textarea id="l"></textarea></label>
<label>Visa sponsorship<input></label>
<label>Consent<input type="checkbox"></label>
<label>First name<input hidden></label>
<label>Salary<input></label>
<button type="submit">Submit</button></form>"""


@pytest.mark.parametrize("case", ["ok", "changed", "revoked", "expired", "cancel"])
def test_real_chrome(tmp_path, monkeypatch, case):
    h = tmp_path / "private"
    init(h)
    f = h / "resume.json"
    f.write_bytes(Path("examples/resume.json").read_bytes())
    f.chmod(0o600)
    flag(h, "owner", "12")
    ingest(h, [Post("ashby", "abc", URL, "Mobile Engineer", "Example", "Remote\nFlutter and Dart")])
    folder, _ = prepare(h, 1)
    token, snap, _ = approvals.begin(h, 12, folder.name)
    approvals.delivered(h, 12, token)
    approvals.decide(h, 12, token, "approve")
    key = applications.form(h, 12, token)[0]
    original_launch = BrowserType.launch
    original_page = BrowserContext.new_page
    calls = []

    async def launch(self, **kwargs):
        kwargs["headless"] = True
        return await original_launch(self, **kwargs)

    async def new_page(self):
        await self.set_offline(True)
        page = await original_page(self)

        async def mock(route):
            calls.append((route.request.method, route.request.url))
            await route.fulfill(content_type="text/html", body=HTML)

        await page.route("**/*", mock)
        return page

    monkeypatch.setattr(BrowserType, "launch", launch)
    monkeypatch.setattr(BrowserContext, "new_page", new_page)

    async def exercise():
        assistant = Assistant()
        try:
            nonce, _, items, _ = await assistant.inspect(h, 12, key)
            assert {x.name for x in items} == {"name", "email", "resume", "letter"}
            page = assistant.session[3]
            assert not await page.locator("#n").input_value()
            with pytest.raises(ValueError):
                await assistant.apply(h, 12, "invalid")
            if case == "cancel":
                assert await assistant.apply(h, 12, nonce, cancel=True) is None
                assert page.is_closed()
                return
            if case != "ok":
                if case == "changed":
                    await page.locator("#n").evaluate("el=>el.name='different'")
                elif case == "expired":
                    assistant.session = (*assistant.session[:-1], 0)
                else:
                    approvals.decide(h, 12, token, "cancel")
                with pytest.raises(ValueError):
                    await assistant.apply(h, 12, nonce)
                assert not await page.locator("#n").input_value()
                return
            count, _ = await assistant.apply(h, 12, nonce)
            assert count == 4
            assert await page.locator("#n").input_value() == "Example Candidate"
            assert await page.locator("#e").input_value() == "example@example.org"
            assert await page.locator("#cv").evaluate("el=>el.files[0].size") == len(snap.cv)
            assert not await page.locator("input[type=checkbox]").is_checked()
            assert await page.locator("input[value=existing]").input_value() == "existing"
            assert await page.locator("#l").input_value()
            with pytest.raises(ValueError):
                await assistant.apply(h, 12, nonce)
            assert calls == [("GET", URL + "/application")]
        finally:
            await assistant.close()

    asyncio.run(exercise())
