"""Deterministic hints based only on explicit wording in a posting."""

import re
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from defusedxml import ElementTree as ET

from .geography import FilterReason, us_filter
from .i18n import tr
from .skills import RULES

ECB = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"


def parse_rates(raw):
    root = ET.fromstring(raw)
    for day in root.iter():
        if day.get("time"):
            stamp = date.fromisoformat(day.get("time"))
            if 0 <= (date.today() - stamp).days <= 7:
                for element in day:
                    if element.get("currency") == "USD":
                        value = float(element.get("rate"))
                        if 0.1 < value < 10:
                            return f"{stamp} {value}"
    return None


def fx(record):
    if record:
        stamp, rate = record.split()
        if 0 <= (date.today() - date.fromisoformat(stamp)).days <= 7:
            return float(rate)
    return None


class PayState(StrEnum):
    UNKNOWN = "unknown"
    MATCH = "match"
    RANGE = "range"
    LOW = "low"


@dataclass
class Info:
    hidden: str = ""
    money: str = field(default_factory=lambda: tr("feedback.reason.pay"))
    mode: str = field(default_factory=lambda: tr("insights.work_mode_unspecified"))
    geo: str = ""
    english: str = ""
    experience: str = ""
    stack: str = ""
    evidence: str = ""
    pay_note: str = ""
    pay_state: PayState = PayState.UNKNOWN
    salary_listed: bool = False
    comparable: float | None = None
    filter_reason: FilterReason | None = None
    us_restricted: bool = False
    english_optional: bool = False

    def hide(self, reason: FilterReason, message: str) -> None:
        self.filter_reason = reason
        self.hidden = message


NUM = r"(?:\d{1,3}(?:[ ,.\u00a0]\d{3})+|\d{1,6})(?:[.,]\d{1,2})?"
CUR = r"(?:USD|EUR|[$€])"
PRICE = re.compile(
    rf"(?<![\d.,])(?P<pre>{CUR})?\s*(?P<low>{NUM})(?:\s*(?:[-–—]|to|до)\s*{CUR}?\s*(?P<high>{NUM}))?\s*(?P<post>{CUR})?(?!\d)",
    re.IGNORECASE,
)
PERIOD = re.compile(
    r"^\s*(?:(?:net|gross|чистими|до податків)\s*)?(?:/|per\b|на\b|за\b|a\b)?\s*(hour|hr\b|h\b|годин|год\b|month|міс|mo\b|year|рік|annum)",
    re.IGNORECASE,
)


def number(s):
    return float(re.sub(r"[ ,.\u00a0](?=\d{3}\b)", "", s).replace(",", "."))


def salary(a, text, prefs, rate):
    text = re.sub(
        r"(?<![\d.])(\d+(?:[.,]\d+)?)\s*(?:k|тис)\b",
        lambda m: str(round(float(m[1].replace(",", ".")) * 1000)),
        text,
        flags=re.IGNORECASE,
    )
    for m in PRICE.finditer(text):
        cur = m["pre"] or m["post"]
        if not cur:
            continue
        prefix = text[max(0, m.start() - 65) : m.start()]
        if re.search(
            r"bonus|equipment|budget|allowance|бюджет|бонус|relocation package|stipend|reimbursement|training|компенсація навчання",
            prefix + " " + text[m.end() : m.end() + 32],
            re.IGNORECASE,
        ):
            continue
        suffix = text[m.end() :]
        period = PERIOD.search(suffix)
        annual = re.search(
            r"(?:per year|annual(?:ly)?|yearly)\s*[:\-]?\s*(?:CAD|USD|EUR)?\s*$",
            prefix,
            re.IGNORECASE,
        )
        other = re.search(r"\b(CAD|AUD|NZD|SGD|HKD)\s*$", prefix, re.IGNORECASE) or re.match(
            r"\s*(CAD|AUD|NZD|SGD|HKD)\b", suffix, re.IGNORECASE
        )
        amount = number(m["high"] or m["low"])
        symbol = "$" if cur.upper() in ("USD", "$") else "€"
        is_from = bool(
            re.search(
                r"(?:\bfrom|від|starting at|at least|minimum|min\.?|не менше|мінімум)\s*$",
                prefix,
                re.IGNORECASE,
            )
            or suffix.lstrip().startswith("+")
        )
        a.salary_listed = True
        a.money = (
            (tr("insights.from") + " " if is_from and not m["high"] else "")
            + symbol
            + m["low"]
            + ("–" + m["high"] if m["high"] else "")
        )
        if other and symbol == "$":
            a.money = other[1].upper() + " " + a.money
            a.money += (
                tr("insights.year")
                if annual or (period and period[1].lower() in ("year", "annum"))
                else " " + tr("insights.verify_period")
            )
            a.pay_note = tr("insights.confirm_take_home_pay_in_euros")
            return
        if annual and not period:
            a.money += tr("insights.year")
            a.pay_note = tr("advice.check_take_home_pay")
            return
        if not period:
            if (
                not re.search(r"salary|wage notice|pay|rate|зарплат|оплата", prefix, re.IGNORECASE)
                and m.start() > 3
            ):
                a.salary_listed = False
                a.money = tr("feedback.reason.pay")
                continue
            a.money += " " + tr("insights.check_period")
            return
        unit = period[1].lower()
        hours = unit.startswith(("h", "год"))
        year = unit.startswith(("y", "р", "ann"))
        a.money += (
            tr("insights.hour") if hours else tr("insights.year") if year else tr("insights.month")
        )
        basis = re.search(
            r"\b(net|gross|чистими|до податків)\b", suffix[: period.end() + 12], re.IGNORECASE
        )
        if basis:
            a.money += " " + basis[1]
        pay = prefs.pay
        if not pay:
            return
        if re.match(
            r"\s*(?:[–—-]|to\b|до\b|or\b)\s*(?:[$€]|USD|EUR|\d)",
            suffix[period.end() :],
            re.IGNORECASE,
        ):
            a.money += " " + tr("insights.check_range")
            return
        net = basis and basis[1].casefold() in ("net", "чистими")
        # Only exact units and explicit tax basis enter report medians.
        unit_name = "hour" if hours else "year" if year else "month"
        actual = "net" if net else "gross" if basis else None
        if (
            (pay.currency, pay.period, pay.basis)
            == ("USD" if symbol == "$" else "EUR", unit_name, actual)
            and not re.search(r"(?:up to|до|maximum)\s*$", prefix, re.IGNORECASE)
            and not is_from
            and number(m["low"]) <= amount
            and not (
                re.search(r"EUR|€", m[0], re.IGNORECASE)
                and re.search(r"USD|\$", m[0], re.IGNORECASE)
            )
        ):
            a.comparable = (number(m["low"]) + amount) / 2
        if (pay.currency, pay.period, pay.basis) != ("EUR", "month", "net"):
            actual = "net" if net else "gross" if basis else None
            if actual != pay.basis or pay.currency != ("USD" if symbol == "$" else "EUR"):
                return
            if hours != (pay.period == "hour"):
                return
            scale = (12 if pay.period == "year" else 1) / (12 if year else 1)
            upto = re.search(r"(?:up to|до|maximum)\s*$", prefix, re.IGNORECASE)
            if amount * scale < pay.minimum:
                if not is_from or m["high"]:
                    a.pay_state = PayState.LOW
                    a.hide(
                        FilterReason.PAY,
                        f"{pay.currency} {pay.minimum} {pay.basis}/{pay.period} > {a.money}",
                    )
            elif number(m["low"]) * scale >= pay.minimum and not upto:
                a.pay_state = PayState.MATCH
            else:
                a.pay_state = PayState.RANGE
            return
        if net and symbol == "€" and not hours:
            low = number(m["low"]) / (12 if year else 1)
            high = amount / (12 if year else 1)
            upto = re.search(r"(?:up to|до|maximum)\s*$", prefix, re.IGNORECASE)
            if low >= pay.minimum and (not upto or m["high"]):
                a.pay_state = PayState.MATCH
            elif high >= pay.minimum:
                a.pay_state = PayState.RANGE
        if is_from and not m["high"]:
            return
        if symbol == "$" and not rate:
            return
        ceiling = (
            amount * (160 if hours else 1 / 12 if year else 1) / (rate if symbol == "$" else 1)
        )
        a.pay_note = (
            tr("pay.ceiling", ceiling)
            + (" " + tr("insights.for_160_hours") if hours else "")
            + (" " + tr("insights.ecb_rate") if symbol == "$" else "")
            + " "
            + tr("insights.taxes_unadjusted")
        )
        if ceiling < pay.minimum:
            a.pay_state = PayState.LOW
            a.hide(FilterReason.PAY, tr("pay.estimate_below", pay.minimum))
        return


LEVELS = {
    "advanced": "C1",
    "upper-intermediate": "B2",
    "upper intermediate": "B2",
    "intermediate": "B1",
    "pre-intermediate": "A2",
    "fluent": "Fluent",
}
LANG = r"(?:english|англійськ\w*)"
LEVEL = (
    r"\b(?:[abc][12]\+?|upper[- ]intermediate|pre-intermediate|advanced|intermediate|fluent)(?!\w)"
)


def language_requirement(body):
    screening = re.search(
        r"do you speak english[^?\n]{0,95}\b([ABC][12]) or higher", body, re.IGNORECASE
    )
    if screening:
        return screening[1].upper(), False
    for pattern in (rf"({LEVEL})[ ,\w-]{{0,18}}?{LANG}", rf"{LANG}[^.;!?]{{0,32}}?({LEVEL})"):
        m = re.search(pattern, body, re.IGNORECASE)
        if m:
            optional = bool(
                re.search(
                    r"nice to have|as a plus|is a plus|preferred|бажано|буде плюсом|optional",
                    body[max(0, m.start() - 16) : m.end() + 20],
                    re.IGNORECASE,
                )
            )
            return LEVELS.get(m[1].lower(), m[1].upper()), optional
    return "", False


def language(body):
    level, optional = language_requirement(body)
    return level + (" " + tr("lang.preferred") if optional else "")


def experience_requirements(body):
    body = re.split(
        r"requirements|great fit|must have|вимоги|вимога до кандидата",
        body,
        flags=re.IGNORECASE,
        maxsplit=1,
    )[-1]
    values = [
        ("Flutter", m[1] + "+")
        for m in re.finditer(
            r"Flutter\s+від\s+(\d{1,2})\s+(?:року|років|роки)\b", body, re.IGNORECASE
        )
    ]
    for m in re.finditer(
        r"(?<!\d)(\d{1,2}\+?)\s*(?:years?|роки|рік|років)\b([^.!?;]{0,85})", body, re.IGNORECASE
    ):
        if re.search(
            r"company|agency|founded|компані|або понад",
            body[max(0, m.start() - 50) : m.start()],
            re.IGNORECASE,
        ):
            continue
        tail = m[2].lower()
        if not re.search(r"experience|досвід|mobile|flutter|розроб|development", tail):
            continue
        area = "Flutter" if "flutter" in tail else "Mobile" if "mobile" in tail else "development"
        specific = re.search(
            r"\b(python|typescript|kubernetes|django|fastapi|react native|ml engineering|backend|node\.js)\b",
            tail,
        )
        if specific and area == "development":
            area = {"typescript": "TypeScript", "python": "Python"}.get(
                specific[1], specific[1].replace(" ", "-")
            )
        values.append((area, m[1]))
    return list(dict.fromkeys(values[:2]))


def experience(body):
    return " · ".join(
        tr(
            "experience.duration",
            tr("experience.general") if area == "development" else area,
            years,
        )
        for area, years in experience_requirements(body)
    )


def analyse(title, body, prefs, rate=None, *, place=""):
    text = f"{title} {body}"
    a = Info()
    salary(a, body, prefs, rate)
    if not a.salary_listed:
        salary(a, title, prefs, rate)
    service = re.search(
        r"на військову службу|військова служба за контрактом|служба за контрактом|must enlist|military service required",
        text,
        re.IGNORECASE,
    )
    if service and not re.search(
        r"не передбачає|не вимагає|не потрібно|\b(?:no|not|без|не)\s*$",
        text[max(0, service.start() - 22) : service.start()],
        re.IGNORECASE,
    ):
        a.hide(FilterReason.MILITARY, tr("filter.military"))
        a.evidence = service[0]
    mode_text = re.sub(
        r"\b(?:no|not) (?:office only|on-?site only|remote|hybrid)\b|remote config|hybrid (?:apps?|applications?|frameworks?|mobile|development)\b",
        "",
        text,
        flags=re.IGNORECASE,
    )
    if re.search(r"hybrid|гібрид", mode_text, re.IGNORECASE):
        a.mode = "Hybrid"
    elif re.search(
        r"office only|on[- ]?site only|лише з офісу|тільки в офісі", mode_text, re.IGNORECASE
    ):
        if "onsite" in prefs.modes:
            a.mode = "On-site"
        else:
            a.mode = tr("filter.office_only")
            if not a.filter_reason:
                a.hide(FilterReason.OFFICE_ONLY, a.mode)
    elif re.search(
        r"\bremote\b|віддален|work from anywhere|home[- ]based", mode_text, re.IGNORECASE
    ):
        a.mode = "Remote"
    if re.search(r"\bon[- ]?site\b", place, re.IGNORECASE):
        a.mode = "On-site"
    geo = re.search(
        r"\b(?:US|USA|UK|United States|Ukraine|Poland|Spain|Germany|EU|Europe|EMEA|Canada|Romania) only\b|(?:must be based in|only from|remote from|remote within|лише з|тільки з) (?:the )?(?:US|USA|UK|United States|Ukraine|Poland|Spain|Germany|EU|Europe|EMEA|Canada|Romania|України|Польщі)\b|worldwide remote|remote worldwide|work from anywhere",
        text,
        re.IGNORECASE,
    )
    if geo:
        a.geo = geo[0]
    if prefs.exclude_us_local:
        us_filter(a, title, body, place)
    a.english, a.english_optional = language_requirement(body)
    if a.english_optional:
        a.english += " " + tr("lang.preferred")
    a.experience = experience(body)
    skills = [
        "Flutter",
        "Dart",
        "React Native",
        "SwiftUI",
        "Jetpack Compose",
        "Python",
        "iOS",
        "Android",
        "BLoC",
        "Riverpod",
        "Firebase",
        "REST",
        "GraphQL",
        "Swift",
        "Kotlin",
        "WebSockets",
        "SQLite",
        "CI/CD",
        "AI-assisted",
    ]

    skills += [s for s in RULES if s not in skills]
    a.stack = " · ".join(
        [
            s
            for s in skills
            if re.search(r"(?<!\w)(?:" + RULES[s][1] + r")(?!\w)", text, re.IGNORECASE)
        ][:6]
    )
    return a
