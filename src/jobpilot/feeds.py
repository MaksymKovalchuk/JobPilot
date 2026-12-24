import asyncio
import html
import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx
from defusedxml import ElementTree as ET

from .i18n import stored, tr

SITES = {"djinni": "djinni.co", "dou": "jobs.dou.ua"}
REMOTE = {
    "yc": ("https://www.ycombinator.com/jobs", 21600),
    "hn": ("https://hacker-news.firebaseio.com/v0/jobstories.json", 10800),
    "arbeitnow": ("https://www.arbeitnow.com/api/job-board-api", 10800),
    "jobicy": ("https://jobicy.com/api/jobs?count=50&industry=dev", 10800),
    "wwr": ("https://weworkremotely.com/categories/remote-programming-jobs.rss", 3600),
    "remotive": ("https://remotive.com/api/remote-jobs?category=software-dev", 21600),
}
FEEDS = {
    "djinni-flutter": "https://djinni.co/jobs/rss/?primary_keyword=Flutter",
    "dou-flutter": "https://jobs.dou.ua/vacancies/feeds/?category=Flutter",
    "djinni-all": "https://djinni.co/jobs/rss/",
    "dou-all": "https://jobs.dou.ua/vacancies/feeds/",
}


@dataclass(frozen=True)
class Post:
    source: str
    key: str
    url: str
    title: str
    company: str | None
    body: str


def clean(value):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", value or "")).split())


def parse(source, raw):
    channel = ET.fromstring(raw).find("channel")
    if channel is None:
        raise ValueError("no channel")
    posts = []
    items = channel.findall("item")
    for item in items:
        try:
            url = urlsplit((item.findtext("link") or "").strip())
        except ValueError:
            continue
        if url.scheme != "https" or url.netloc != SITES[source]:
            continue
        pattern = (
            r"/jobs/(\d+)(?:-[^/?#\s]*)?/?"
            if source == "djinni"
            else r"/companies/[^/\s]+/vacancies/(\d+)/?"
        )
        match = re.fullmatch(pattern, url.path)
        title = clean(item.findtext("title"))
        if not match or not title:
            continue
        company = None
        if source == "dou":
            title, _, tail = title.partition(" в ")
            company = tail.split(",")[0] or None
        else:
            tail = ""
        desc = clean(item.findtext("description"))
        body = " ".join(filter(None, [tail.partition(",")[2].strip(), desc]))
        posts.append(
            Post(
                source,
                match[1],
                f"https://{url.netloc}{url.path}",
                title[:260],
                company,
                body[:24000],
            )
        )
    if items and not posts:
        raise ValueError("unknown feed format")
    return posts


def rank(post, prefs):
    from .career import ALL_TRACKS, EXCLUDE, literal_role, normalize, routes

    t = post.title.lower()
    if any(literal_role(role, t) for role in prefs.exclude_titles):
        return 0
    matched = [r for r in prefs.roles if literal_role(r, t)]
    if re.search(r"\b(intern|junior|trainee|entry level|стажер|стажист|джуніор)\b", normalize(t)):
        return (
            4
            if any(
                re.search(
                    r"\b(intern|junior|trainee|entry level|стажер|стажист|джуніор)\b", normalize(r)
                )
                for r in matched
            )
            else 0
        )
    if not prefs.mobile or prefs.packs:
        found = routes(t, post.body, prefs.packs + prefs.tracks)
        if matched and (
            not EXCLUDE.search(normalize(t)) or any(EXCLUDE.search(normalize(r)) for r in matched)
        ):
            return 4
        if found or not prefs.mobile:
            return max((ALL_TRACKS[k].priority for k in found), default=0)
    if re.search(r"\b(qa|tester|designer|recruiter|тестувальник|recruitment|test automation)\b", t):
        return 0
    if re.search(
        r"\b(qa|tester|designer|recruiter|intern|junior|trainee|тестувальник)\b", t
    ) and not re.search(r"\b(senior|lead)\b", t):
        return 0

    if prefs.tracks:
        if EXCLUDE.search(normalize(t)):
            return 0
        found = routes(t, post.body, prefs.tracks)
        if found:
            return max(ALL_TRACKS[k].priority for k in found)
    from .personal import PRODUCT_TITLE, adjacent

    if re.search(PRODUCT_TITLE, t):
        return 4 if adjacent(t, post.body) else 0
    if any(literal_role(role, t) for role in prefs.roles):
        return 4
    if "flutter" in t:
        return 3
    if (
        re.search(r"\b(mobile|мобільн\w*)\b", t)
        and re.search(r"engineer|developer|lead|розробник", t)
        and not re.search(r"react native|mobile games", t)
    ):
        return 2
    return 0


def pay_check(body, prefs):
    pay = prefs.pay
    if not pay or (pay.currency, pay.basis, pay.period) != ("EUR", "net", "month"):
        return tr("feeds.check_compensation_terms")
    body = re.sub(r"(?<!\d)(\d{1,3})[ ,.\u00a0](\d{3})(?!\d)", r"\1\2", body)
    match = re.search(
        r"(?<![\d.,])(?:€\s*(\d{3,6})|(\d{3,6})\s*(?:EUR|€))\s*(?:net|чистими)\s*(?:/\s*(?:month|міс)|per month|на місяць)",
        body,
        re.IGNORECASE,
    )
    if not match:
        return tr("pay.compare", pay.minimum)
    n = int(match[1] or match[2])
    return (
        tr("pay.target", n)
        + " · "
        + (tr("feeds.below_minimum") if n < pay.minimum else tr("feeds.meets_minimum"))
    )


async def download(client, url, limit=4_000_000):
    async with client.stream("GET", url) as r:
        r.raise_for_status()
        data = bytearray()
        async for chunk in r.aiter_bytes():
            if len(data) + len(chunk) > limit:
                raise ValueError("oversize")
            data.extend(chunk)
    return bytes(data)


async def fetch(client, label, url):
    from .discovery import hacker_news, listings

    data = await download(client, url)
    if label == "hn":
        return await hacker_news(client, data)
    if label in ("yc", "arbeitnow"):
        return listings(label, data)
    if label in REMOTE:
        return remote_posts(label, bytes(data))
    if ":" in label:
        from .boards import parse_board

        return parse_board(label, bytes(data))
    return parse(label.split("-")[0], bytes(data))


async def scan(home, transport=None):

    from .app import read
    from .boards import endpoints
    from .queue import flag, ingest

    preferences = read(home)[1]
    slots = asyncio.Semaphore(5)

    async def selected(client, label, url):
        async with slots:
            posts = await asyncio.wait_for(fetch(client, label, url), 30)
        return len(posts), [p for p in posts if rank(p, preferences)]

    feeds = {**FEEDS, **endpoints()}
    skipped = []
    now = int(time.time())
    for label, (url, ttl) in REMOTE.items():
        stamp = "fetch_" + label
        previous = int(flag(home, stamp) or 0)
        if label == "jobicy" and (
            datetime.now(UTC).minute == 0 or int(flag(home, "jobicy_wait") or 0) > now
        ):
            skipped.append(stored("feeds.jobicy_cooldown"))
            continue
        if previous and 0 <= now - previous < ttl:
            skipped.append(label + " " + stored("feeds.cooldown"))
            continue
        flag(home, stamp, str(now))
        feeds[label] = url

    async with httpx.AsyncClient(
        limits=httpx.Limits(max_connections=5),
        transport=transport,
        timeout=15,
        headers={"User-Agent": "JobPilot/0.3 RSS reader"},
    ) as client:
        from xml.etree.ElementTree import ParseError

        from defusedxml.common import DefusedXmlException

        from .insights import ECB, parse_rates

        cached = flag(home, "usd")
        if not cached or not cached.startswith(datetime.now(UTC).date().isoformat()):
            try:
                response = await client.get(ECB, timeout=5)
                response.raise_for_status()
                usd = parse_rates(response.content)
                if usd:
                    flag(home, "usd", usd)
            except (httpx.HTTPError, ValueError, ParseError, DefusedXmlException):
                pass
        # Bound the number of decoded responses and discard non-matches per feed.
        results = await asyncio.gather(
            *(selected(client, k, u) for k, u in feeds.items()), return_exceptions=True
        )
    stats = skipped
    all_posts = []
    listing_count = 0
    for label, result in zip(feeds, results, strict=True):
        if isinstance(result, Exception):
            if (
                label == "jobicy"
                and isinstance(result, httpx.HTTPStatusError)
                and result.response.status_code == 429
            ):
                delay = result.response.headers.get("retry-after", "")
                if delay.isdigit() and len(delay) < 12:
                    flag(home, "jobicy_wait", str(now + int(delay)))
            stats.append(f"{label} ⚠ {type(result).__name__}")
        else:
            count, matched = result
            listing_count += count
            stats.append(f"{label} {count}")
            all_posts.extend(matched)
    n = ingest(home, all_posts)
    message = stored("scan.summary", datetime.now(UTC), n) + "\n" + " · ".join(stats)
    from .app import database

    with database(home) as c:
        c.exec_driver_sql(
            "INSERT INTO scans(sources,errors,listings,fresh) VALUES(?,?,?,?)",
            (len(feeds), sum(isinstance(x, Exception) for x in results), listing_count, n),
        )
        c.commit()
    flag(home, "scan", message)
    return message


def remote_posts(source, raw):
    from .boards import canonical

    if source == "wwr":
        channel = ET.fromstring(raw).find("channel")
        if channel is None:
            raise ValueError("missing channel")
        rows = channel.findall("item")
    else:
        rows = json.loads(raw)["jobs"]
    if not isinstance(rows, list):
        raise TypeError("invalid feed")
    posts = []
    for item in rows:
        try:
            if source == "wwr":
                company, sep, title = clean(item.findtext("title")).partition(": ")
                if not sep:
                    title, company = company, None
                url = canonical((item.findtext("link") or "").strip())
                if not url.startswith("https://weworkremotely.com/"):
                    continue
                key = url.rsplit("/", 1)[1]
                area = clean(item.findtext("region"))
                desc = clean(item.findtext("description"))
            elif source == "jobicy":
                if item.get("expiryDate") and datetime.fromisoformat(
                    item["expiryDate"]
                ) <= datetime.now(UTC):
                    continue
                title = clean(item["jobTitle"])
                company = clean(item["companyName"])
                key = str(item["id"])
                url = canonical(item["url"])
                if not key.isdigit() or not url.startswith(f"https://jobicy.com/jobs/{key}-"):
                    continue
                area = clean(item.get("jobGeo"))
                desc = clean(item["jobDescription"])
            else:
                title = clean(item["title"])
                company = clean(item.get("company_name"))
                key = str(item["id"])
                url = canonical(item["url"])
                if not (
                    url.startswith("https://remotive.com/")
                    and key.isdigit()
                    and url.endswith("-" + key)
                ):
                    continue
                area = clean(item.get("candidate_required_location"))
                desc = clean(item["description"])
            if title and desc:
                posts.append(
                    Post(
                        source,
                        key,
                        url,
                        title[:260],
                        company and company[:150],
                        ("Remote " + area[:150] + "\n" + desc)[:24000],
                    )
                )
        except (KeyError, TypeError, AttributeError, ValueError):
            continue
    if rows and not posts:
        raise ValueError("unsupported remote format")
    return posts
