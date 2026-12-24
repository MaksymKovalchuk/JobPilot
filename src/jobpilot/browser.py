"""Single owner, single visible window. Only fill explicitly reviewed controls."""

import asyncio
import re
import secrets
import time
from dataclasses import dataclass

from playwright.async_api import async_playwright

from . import applications, approvals
from .drafts import prepare
from .greenhouse import contacts

SITES = {
    "job-boards.greenhouse.io": (r"/[a-zA-Z0-9_-]+/jobs/[0-9]+", ""),
    "jobs.ashbyhq.com": (r"/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+", "/application"),
    "jobs.lever.co": (r"/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+", "/apply"),
    "jobs.eu.lever.co": (r"/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+", "/apply"),
}
FIELDS = {
    "first_name": ("first name", "firstname", "given name"),
    "last_name": ("last name", "lastname", "family name", "surname"),
    "name": ("full name", "name", "your name"),
    "phone": ("phone", "phone number", "mobile phone", "mobile number"),
    "email": ("email", "e mail", "email address", "your email"),
    "linkedin": ("linkedin", "linkedin url", "linkedin profile", "linkedin profile url"),
    "resume": ("resume", "cv", "resume cv", "upload resume", "attach resume", "resume upload"),
    "cover_letter": (
        "cover letter",
        "coverletter",
        "upload cover letter",
        "attach cover letter",
        "cover letter text",
    ),
}


def destination(url):
    for host, (pattern, suffix) in SITES.items():
        if re.fullmatch("https://" + re.escape(host) + pattern, url):
            return url + suffix
    return None


def permitted(url, target):
    return url == target or url == target + "/"


def material(home, owner, key):
    with approvals.transaction(home, owner) as q:
        app, row, job, plan = applications.active(home, q, owner, key)
        target = destination(job["url"])
        if app["state"] != "manual" or not target or not plan["reason"]:
            raise ValueError("manual only")
        _, pack, _, _ = prepare(home, row["job_id"], version=row["version"], verify_only=True)
        values = contacts(pack)
        values.update(name=pack["trace"]["cv"]["name"]["text"], letter=job["letter"])
        return target, job, row, values


def normalized(s):
    return " ".join(re.sub(r"[_*/:-]+", " ", s.casefold()).split()).removesuffix(" (required)")


def identify(field, job, values):
    label = normalized(field["label"])
    key = next((name for name, aliases in FIELDS.items() if label in aliases), None)
    if field["type"] == "file":
        if key in ("cover_letter", "resume"):
            return key, "Cover_Letter.pdf" if key == "cover_letter" else "CV.pdf"
        return None
    if key == "cover_letter" and field["type"] == "textarea":
        return "letter", values["letter"]
    if key in ("name", "first_name", "last_name", "email", "phone", "linkedin") and key in values:
        return key, values[key]
    if field["type"] in ("text", "textarea") and not re.search(
        r"consent|visa|sponsor|authori[sz]|disabil|gender|race|salary|compensation|password|location|citizen",
        label,
    ):
        for number, question, answer in job["fields"]:
            if normalized(question) == label and not number.isdigit():
                return number, answer
    return None


SCAN = """el => {
 const form=el.form;
 const label=Array.from(el.labels || []).map(x=>x.innerText).join(' ').trim() || el.getAttribute('aria-label') || '';
 if (!form || !label || label.length>180 || el.disabled || el.readOnly || el.value ||
     el.closest('[hidden],[inert],[aria-hidden=true]') || el.autocomplete==='one-time-code' ||
     !['text','tel','email','url','textarea','file'].includes(el.type)) return null;
 const rect=el.getBoundingClientRect(), style=getComputedStyle(el);
 const visible=rect.width>1 && rect.height>1 && style.visibility==='visible' && style.opacity!=='0';
 if (!visible && !(el.type==='file' && Array.from(el.labels||[]).some(x=>x.offsetWidth && x.offsetHeight))) return null;
 if(form.getAttribute('action') && new URL(form.action).origin!==location.origin) return null;
 return {label,type:el.type,name:el.name,id:el.id,action:form.action,form:Array.from(document.forms).indexOf(form),max:el.maxLength};
}"""


@dataclass
class Control:
    node: object
    meta: dict
    name: str
    value: str


async def controls(page, job, values):
    result = []
    for node in (await page.query_selector_all("form input, form textarea"))[:120]:
        field = await node.evaluate(SCAN)
        if not field:
            continue
        item = identify(field, job, values)
        if item and (field["max"] < 0 or len(item[1]) <= field["max"]):
            result.append(Control(node, field, *item))
    if len({c.meta["form"] for c in result}) != 1:
        raise ValueError("ambiguous form")
    return [c for c in result if sum(x.name == c.name for x in result) == 1]


class Assistant:
    def __init__(self):
        self.driver = None
        self.browser = None
        self.session = None
        self.lock = asyncio.Lock()

    async def close(self):
        self.session = None
        if self.browser:
            await self.browser.close()
            self.browser = None
        if self.driver:
            await self.driver.stop()
            self.driver = None

    async def inspect(self, home, owner, key):
        async with self.lock:
            if (
                self.browser
                and self.browser.is_connected()
                and any(c.pages for c in self.browser.contexts)
            ):
                raise ValueError("busy")
            await self.close()
            target, job, row, values = await asyncio.to_thread(material, home, owner, key)
            self.driver = await async_playwright().start()
            try:
                self.browser = await self.driver.chromium.launch(channel="chrome", headless=False)
                context = await self.browser.new_context(
                    accept_downloads=False, service_workers="block"
                )
                page = await context.new_page()

                async def guard(route):
                    r = route.request
                    if (
                        r.is_navigation_request()
                        and r.frame == page.main_frame
                        and (r.method != "GET" or not permitted(r.url, target))
                    ):
                        await route.abort()
                    else:
                        await route.continue_()

                await context.route("**/*", guard)
                page.set_default_timeout(5000)
                await page.goto(target, wait_until="domcontentloaded", timeout=22000)
                await page.locator("form input:visible").first.wait_for(timeout=12000)
                await self.check_page(page, target, job)
                matches = await controls(page, job, values)
                if not matches:
                    raise ValueError("no matching fields")
                nonce = secrets.token_hex(12)
                self.session = (
                    nonce,
                    key,
                    target,
                    page,
                    matches,
                    row["digest"],
                    min(row["expires"], time.time() + 300),
                )
                return nonce, job, matches, row["digest"][:12]
            except BaseException:
                await self.close()
                raise

    async def check_page(self, page, target, job):
        if not permitted(page.url, target) or len(page.context.pages) != 1:
            raise ValueError("navigation changed")
        heading = await page.locator("body").inner_text()
        if " ".join(job["title"].casefold().split()) not in " ".join(heading.casefold().split()):
            raise ValueError("title changed")

    async def apply(self, home, owner, nonce, cancel=False):
        async with self.lock:
            if not self.session or nonce != self.session[0]:
                raise ValueError("inactive")
            _, key, target, page, matches, digest, until = self.session
            self.session = None
            if cancel:
                await self.close()
                return None
            try:
                live, job, row, values = await asyncio.to_thread(material, home, owner, key)
                if live != target or digest != row["digest"] or time.time() >= until:
                    raise ValueError("inactive")
                await self.check_page(page, target, job)
                fresh = await controls(page, job, values)
                if [(x.meta, x.name, x.value) for x in matches] != [
                    (x.meta, x.name, x.value) for x in fresh
                ]:
                    raise ValueError("form changed")
            except BaseException:
                await page.context.unroute_all()
                raise
            count = 0
            # Never navigate, click, type Enter, check consent or submit.
            try:
                for item in sorted(matches, key=lambda x: x.meta["type"] == "file"):
                    await self.check_page(page, target, job)
                    if time.time() >= until or await item.node.evaluate(SCAN) != item.meta:
                        raise ValueError("control changed")
                    if item.meta["type"] == "file":
                        raw = row["cv"] if item.name == "resume" else row["letter"]
                        await item.node.set_input_files(
                            {"name": item.value, "mimeType": "application/pdf", "buffer": raw}
                        )
                    else:
                        await item.node.fill(item.value)
                    count += 1
            finally:
                await page.context.unroute_all()
            return count, key
