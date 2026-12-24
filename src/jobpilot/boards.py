"""Public company boards and opt-in single-post imports. Never fetch user links."""

import hashlib
import html
import json
import re
from urllib.parse import urlsplit

from .feeds import Post, clean, rank

NAMES = {
    "hn": "Hacker News",
    "yc": "Y Combinator",
    "arbeitnow": "Arbeitnow",
    "jobicy": "Jobicy",
    "wwr": "We Work Remotely",
    "remotive": "Remotive",
    "dou": "DOU",
    "djinni": "Djinni",
    "alert": "Імпорт",
    "greenhouse": "Greenhouse",
    "ashby": "Ashby",
    "lever": "Lever",
}
BOARDS = {
    "greenhouse": {
        "wise": "Wise",
        "adyen": "Adyen",
        "asana": "Asana",
        "block": "Block",
        "dataiku": "Dataiku",
        "discord": "Discord",
        "dropbox": "Dropbox",
        "duolingo": "Duolingo",
        "gitlab": "GitLab",
        "goodnotes": "Goodnotes",
        "jetbrains": "JetBrains",
        "mozilla": "Mozilla",
        "pinterest": "Pinterest",
        "reddit": "Reddit",
        "squarespace": "Squarespace",
        "trivago": "trivago",
        "wolt": "Wolt",
        "n26": "N26",
        "deliveroo": "Deliveroo",
        "sumup": "SumUp",
        "hellofresh": "HelloFresh",
        "grafanalabs": "Grafana Labs",
        "canonical": "Canonical",
        "affirm": "Affirm",
        "monzo": "Monzo",
        "flohealth": "Flo Health",
        "chime": "Chime",
    },
    "ashby": {
        "truelayer": "TrueLayer",
        "railway": "Railway",
        "resend": "Resend",
        "langchain": "LangChain",
        "modal": "Modal",
        "clerk": "Clerk",
        "1password": "1Password",
        "attio": "Attio",
        "backmarket": "Back Market",
        "bunch": "bunch",
        "doctolib": "Doctolib",
        "lovable": "Lovable",
        "mubi": "MUBI",
        "n8n": "n8n",
        "notion": "Notion",
        "opal": "Opal",
        "oyster": "Oyster",
        "perplexity": "Perplexity",
        "phantom": "Phantom",
        "posthog": "PostHog",
        "ramp": "Ramp",
        "replit": "Replit",
        "sentry": "Sentry",
        "supabase": "Supabase",
        "trainline": "Trainline",
        "uniswap": "Uniswap",
        "vanta": "Vanta",
        "weaviate": "Weaviate",
        "zapier": "Zapier",
        "pleo": "Pleo",
        "deepl": "DeepL",
        "linear": "Linear",
        "welltech": "Welltech",
        "alan": "Alan",
        "mollie": "Mollie",
        "qonto": "Qonto",
        "elevenlabs": "ElevenLabs",
        "photoroom": "Photoroom",
        "revenuecat": "RevenueCat",
    },
    "lever": {
        "binance": "Binance",
        "swissborg": "SwissBorg",
        "kyivstar": "Kyivstar",
        "airalo": "Airalo",
        "crypto": "Crypto.com",
        "ciandt": "CI&T",
    },
}
ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
}
LOCATED = set(BOARDS) | {"wwr", "remotive", "jobicy", "yc", "arbeitnow"}
LINKS = {
    "www.arbeitnow.com": r"/jobs/companies/[\w-]+/[\w-]+",
    "www.ycombinator.com": r"/companies/[\w-]+/jobs/[\w-]+",
    "www.workatastartup.com": r"/jobs/\d+",
    "wellfound.com": r"/jobs/\d+(?:-[\w-]+)?",
    "jobicy.com": r"/jobs/\d+-[a-zA-Z0-9_-]+",
    "weworkremotely.com": r"/remote-jobs/[a-zA-Z0-9_-]+",
    "remotive.com": r"/remote-jobs/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+-\d+",
    "job-boards.greenhouse.io": r"/[\w-]+/jobs/\d+",
    "jobs.ashbyhq.com": r"/[\w-]+/[\w-]+",
    "jobs.lever.co": r"/[\w-]+/[\w-]+",
    "jobs.eu.lever.co": r"/[\w-]+/[\w-]+",
    "jobs.dou.ua": r"/companies/[\w-]+/vacancies/\d+",
    "djinni.co": r"/jobs/\d+(?:-[\w%-]+)?",
    "www.linkedin.com": r"/jobs/view/(?:[\w%-]+-)?\d+",
}


def canonical(raw):
    try:
        url = urlsplit(raw)
    except ValueError:
        return ""
    if re.fullmatch(r"https://news\.ycombinator\.com/item\?id=[0-9]{1,12}", raw):
        return raw
    host = {
        "www.wellfound.com": "wellfound.com",
        "boards.greenhouse.io": "job-boards.greenhouse.io",
        "linkedin.com": "www.linkedin.com",
    }.get(url.netloc, url.netloc)
    path = url.path.rstrip("/")
    if host == "www.linkedin.com":
        path = path.removeprefix("/comm") if path.startswith("/comm/jobs/") else path
    if host in ("jobs.ashbyhq.com", "jobs.lever.co", "jobs.eu.lever.co"):
        path = path.removesuffix("/apply").removesuffix("/application")
    if url.scheme != "https" or host not in LINKS or not re.fullmatch(LINKS[host], path, re.ASCII):
        return ""
    if host == "www.linkedin.com":
        path = "/jobs/view/" + re.search(r"\d+$", path)[0]
    return f"https://{host}{path}"


def identity(raw):
    url = canonical(raw)
    if url.startswith("https://wellfound.com/jobs/"):
        return url.split("-", 1)[0]
    if url.startswith("https://djinni.co/jobs/"):
        return url.split("-", 1)[0]
    if url.startswith("https://jobs.ashbyhq.com/"):
        return url.casefold()
    return url


def endpoints():
    return {
        f"{source}:{slug}": ENDPOINTS[source].format(slug)
        for source, companies in BOARDS.items()
        for slug in companies
    }


def parse_board(label, raw):
    source, slug = label.split(":")
    data = json.loads(raw)
    rows = data if source == "lever" else data["jobs"]
    if not isinstance(rows, list):
        raise TypeError("unexpected board")
    posts = []
    for row in rows:
        if not isinstance(row, dict) or row.get("isListed") is False:
            continue
        try:
            title = clean(row.get("text" if source == "lever" else "title"))
            key = str(row.get("id") or "")
            if not title or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
                continue
            if source == "greenhouse":
                if not key.isdigit():
                    continue
                url = f"https://job-boards.greenhouse.io/{slug}/jobs/{key}"
                location = row["location"]["name"]
                description = html.unescape(row["content"])
            elif source == "ashby":
                url = canonical(row["jobUrl"])
                location = " ".join(
                    filter(
                        None,
                        [
                            row.get("location"),
                            row.get("workplaceType") or ("Remote" if row.get("isRemote") else ""),
                        ],
                    )
                )
                description = row["descriptionPlain"]
            else:
                url = canonical(row["hostedUrl"])
                location = " ".join(
                    filter(
                        None, [row.get("categories", {}).get("location"), row.get("workplaceType")]
                    )
                )
                description = " ".join(
                    [
                        row["descriptionPlain"],
                        *(item["content"] for item in row.get("lists", [])),
                        row.get("additionalPlain") or "",
                    ]
                )
            host = {
                "ashby": "jobs.ashbyhq.com",
                "lever": "jobs.lever.co",
                "greenhouse": "job-boards.greenhouse.io",
            }[source]
            if (
                url.lower()
                != f"https://{host}/{slug}/{'jobs/' if source == 'greenhouse' else ''}{key}".lower()
            ):
                continue
            body = (
                " ".join(dict.fromkeys(clean(location or "").split()))[:160]
                + "\n"
                + clean(description)
            )
            posts.append(
                Post(source, slug + ":" + key, url, title[:260], BOARDS[source][slug], body[:24000])
            )
        except (KeyError, TypeError, AttributeError):
            continue
    if (
        rows
        and not posts
        and any(isinstance(x, dict) and x.get("isListed") is not False for x in rows)
    ):
        raise ValueError("unrecognized board")
    return posts


URL = r"(?i)https?://\S+|\bt\.me/\S+"


def redact_phone(match):
    value = match[0]
    if re.fullmatch(r"\d{3,6}\s*-\s*\d{3,6}", value):
        return value
    return "" if sum(c.isdigit() for c in value) >= 10 else value


def alert(text, prefs, embedded=()):
    text = re.sub(
        r"(?i)(?<![\w./])((?:www\.)?(?:linkedin\.com|wellfound\.com)/)", r"https://\1", text
    )
    links = {canonical(x.rstrip(".,);]")) for x in [*re.findall(URL, text), *embedded]}
    links.discard("")
    if len(links) > 1:
        raise ValueError("Одна вакансія на повідомлення. Розділи добірку.")
    url = next(iter(links), "")
    text = re.sub(
        r"(?im)^[ \t>*]*(?:from:|to:|cc:|bcc:|reply-to:|sent:|date:|intended for |unsubscribe|від:|кому:|this email was intended for ).*$",
        "",
        text,
    )
    text = re.sub(r"(?im)^[ \t>*]*(?:subject|тема):[ \t*]*", "", text)
    text = re.sub(r"(?im)^[ \t>*]*(?:hi |hello |dear |привіт )[^,\n]{0,80}(?:,[ \t]*|$)", "", text)
    text = re.sub(r"(?im)^[ \t>*]*привіт,.*$", "", text)
    text = re.sub(URL, "", text)
    text = re.sub(r"\S+@\S+|(?<!\w)@[\w_]+", "", text)
    text = re.sub(r"\+?\d[\d ().-]{8,}\d", redact_phone, text)
    lines = list(filter(None, map(clean, text.splitlines())))
    body = " ".join(lines)[:24000]
    key = identity(url) or hashlib.sha256(body.casefold().encode()).hexdigest()
    for line in lines[:6]:
        title = re.split(r"[.!?] | [|] ", line)[0][:150]
        post = Post("alert", key, url, title, None, body)
        if rank(post, prefs) and len(body) >= 15:
            return post
    raise ValueError(
        "Додай назву позиції на початку й текст вакансії. Саме посилання я не відкриваю."
    )
