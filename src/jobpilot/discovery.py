"""Bounded public sources. Never request a URL returned by a feed."""

import asyncio
import html
import json
import re

from .boards import canonical
from .feeds import Post, clean, download


def listings(source, raw):
    if source == "yc":
        page = re.search(rb'data-page="([^"]+)"', raw)
        if not page:
            raise ValueError("missing job list")
        rows = json.loads(html.unescape(page[1].decode()))["props"]["jobPostings"]
    else:
        rows = json.loads(raw)["data"]
    if not isinstance(rows, list):
        raise TypeError("unexpected listings")
    posts = []
    for row in rows[:500]:
        try:
            title = clean(row["title"])
            area = clean(row.get("location", "") or "")
            if source == "yc":
                key = str(row["id"])
                url = canonical("https://www.ycombinator.com" + row["url"])
                if not key.isdecimal() or not url.startswith(
                    "https://www.ycombinator.com/companies/"
                ):
                    continue
                company = clean(row["companyName"])
                visa = clean(row.get("visa") or "")
                desc = " · ".join(
                    clean(row[k])
                    for k in ("type", "salaryRange", "minExperience", "roleSpecificType")
                    if row.get(k)
                )
                desc += " · " + visa if visa else ""
                if visa.casefold() == "us citizen/visa only":
                    desc += " · US only"
            else:
                key = row["slug"]
                url = canonical(row["url"])
                if (
                    not url.startswith("https://www.arbeitnow.com/jobs/companies/")
                    or url.rsplit("/", 1)[-1] != key
                ):
                    continue
                company = clean(row["company_name"])
                desc = clean(row["description"])
                if row.get("remote") is True:
                    area = "Remote " + area
            if title and company:
                posts.append(
                    Post(
                        source,
                        key,
                        url,
                        title[:260],
                        company[:150],
                        area[:160] + "\n" + desc[:23800],
                    )
                )
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    if rows and not posts:
        raise ValueError("unsupported listings")
    return posts


async def hacker_news(client, raw):
    ids = json.loads(raw)
    if not isinstance(ids, list):
        raise TypeError("missing job ids")
    keys = list(dict.fromkeys(i for i in ids if type(i) is int and 0 < i < 10**12))[:12]
    if ids and not keys:
        raise ValueError("invalid job ids")
    limit = asyncio.Semaphore(3)

    async def item(key):
        async with limit:
            raw = await download(
                client, f"https://hacker-news.firebaseio.com/v0/item/{key}.json", 128000
            )
        row = json.loads(raw)
        if not isinstance(row, dict) or row.get("deleted") or row.get("dead"):
            return None
        if row.get("type") != "job" or row.get("id") != key:
            return None
        title = clean(row.get("title") or "")
        if not title:
            return None
        url = canonical(row.get("url") or "")
        if not url:
            url = f"https://news.ycombinator.com/item?id={key}"
        parts = re.split(
            r"\s+(?:is hiring|is looking for|hiring)\s+(?:an? )?",
            title,
            maxsplit=1,
            flags=re.IGNORECASE,
        )
        company = parts[0][:150] if len(parts) > 1 else None
        return Post(
            "hn",
            str(key),
            url,
            parts[-1][:260],
            company,
            (title + "\n" + clean(row.get("text") or ""))[:24000],
        )

    results = await asyncio.gather(*(item(i) for i in keys), return_exceptions=True)
    posts = [r for r in results if isinstance(r, Post)]
    if not posts and any(isinstance(r, Exception) for r in results):
        raise ValueError("HN unavailable")
    return posts
