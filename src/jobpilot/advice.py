"""Local evidence and review priorities. Never determines legal eligibility."""

import re
from dataclasses import dataclass

from .career import TRACKS, best, routes
from .i18n import tr
from .insights import Info
from .matching import Match, evaluate
from .profile import Preferences, Profile

# Labels reference explicit fact tags. Domain familiarity is not product ownership.
PRODUCT = {
    "Ownership": (
        "advice.product_ownership",
        r"own work end to end|own(?:ership of)? (?:the |a |your )?(?:mobile|product|outcome|feature|end.to.end)|end.to.end ownership|take ownership of mobile|own .{1,30}across ios|відповідальність за продукт",
    ),
    "Collaboration": (
        "advice.working_with_pm_and_design",
        r"(?:with|alongside|з) (?:the |a |our )?(?:product managers?|product and design|designers?|дизайнер\w*|продакт\w*)|product, design and engineering",
    ),
    "UX": (
        "advice.ux_decisions",
        r"product taste|user experience|ux decisions|improve usability|зручніст\w*|користувацьк\w+ досвід",
    ),
    "Discovery": (
        "advice.product_discovery",
        r"product discovery|competitor (?:research|analysis)|аналіз конкурентів",
    ),
    "Releases": (
        "advice.releases",
        r"shipped.{0,50}(?:app|product)|shipping features|store submission|releasing.{0,50}production|production releases|реліз\w* застосунк\w*",
    ),
    "Experiments": ("advice.experiments", r"a/b test\w*|product experiments?|run experiments"),
    "Metrics": (
        "advice.product_metrics",
        r"product metrics|retention metrics|conversion rates?|product analytics|analytics events|продуктов\w+ метрик\w*",
    ),
    "User interviews": (
        "advice.user_interviews",
        r"user interviews?|interview users|user research",
    ),
}
DOMAINS = {
    "FinTech": r"fintech|banking|financial technology|банків\w*|фінтех",
    "Payments": r"payments?|sepa|платеж\w*",
    "Trading": r"trading|investments?|crypto|інвестиці\w*",
    "KYC": r"kyc|identity verification",
}
COUNTRIES = {
    "spain": "ES",
    "іспанії": "ES",
    "usa": "US",
    "us": "US",
    "united states": "US",
    "canada": "CA",
    "uk": "GB",
    "united kingdom": "GB",
    "germany": "DE",
    "poland": "PL",
    "ukraine": "UA",
    "україни": "UA",
    "romania": "RO",
    "france": "FR",
    "portugal": "PT",
    "netherlands": "NL",
}
COUNTRIES.update(
    {
        "сша": "US",
        "польщі": "PL",
        "іспанія": "ES",
        "україні": "UA",
        "italy": "IT",
        "austria": "AT",
        "ireland": "IE",
        "belgium": "BE",
        "switzerland": "CH",
        "sweden": "SE",
        "denmark": "DK",
        "estonia": "EE",
        "finland": "FI",
        "norway": "NO",
        "czechia": "CZ",
        "czech republic": "CZ",
        "greece": "GR",
        "india": "IN",
        "australia": "AU",
        "brazil": "BR",
        "mexico": "MX",
        "singapore": "SG",
        "japan": "JP",
        "hungary": "HU",
        "bulgaria": "BG",
        "lithuania": "LT",
        "latvia": "LV",
        "cyprus": "CY",
        "serbia": "RS",
        "croatia": "HR",
        "slovenia": "SI",
        "slovakia": "SK",
        "malta": "MT",
        "luxembourg": "LU",
    }
)
REGION = {
    "eu": "EU",
    "europe": "Europe",
    "emea": "EMEA",
    "єс": "EU",
    "європи": "Europe",
    "european union": "EU",
    "latam": "LATAM",
    "apac": "APAC",
    "north america": "North America",
}
EU = {
    "AT",
    "BE",
    "BG",
    "HR",
    "CY",
    "CZ",
    "DK",
    "EE",
    "FI",
    "FR",
    "DE",
    "GR",
    "HU",
    "IE",
    "IT",
    "LV",
    "LT",
    "LU",
    "MT",
    "NL",
    "PL",
    "PT",
    "RO",
    "SK",
    "SI",
    "ES",
    "SE",
}
EUROPE = EU | {"GB", "CH", "NO", "IS", "UA", "RS", "AL", "MD", "ME", "MK", "BA", "LI"}
AREAS = COUNTRIES | REGION
AREA = (
    "(?:"
    + "|".join("(?-i:US)" if x == "us" else x for x in sorted(AREAS, key=len, reverse=True))
    + ")"
)
OPTIONS = (
    rf"{AREA}\b(?:\s*(?:/|,\s*(?:(?:or|and)\s+)?|&|\bor\b|\band\b|або)\s*(?:the )?{AREA}\b){{0,25}}"
)
LOCATION = re.compile(
    rf"\b(?:(?:remote(?: only)?(?: from| within| in| across)?|only from|only in|must (?:currently )?(?:be based|be located|live|reside) in|anywhere in|лише з|тільки з|віддалено з|based exclusively in|living in(?: \(or willing to relocate to\))?(?: either)?|hybrid in|work from anywhere in)[ :,(|–—-]+(?:the )?({OPTIONS})(?![- ](?:team|company|hours|time|client))|({OPTIONS})[- ](?:only|remote)\b)",
    re.IGNORECASE,
)
PERMIT = re.compile(
    rf"\b(?:right to work|work authori[sz]ed|authori[sz]ed to work|work authori[sz]ation|work permit|eligible to work|право на роботу)(?: in| for| в| у)?(?: the)?(?: ({OPTIONS}))?\b",
    re.IGNORECASE,
)
NEGATIVE = re.compile(
    r"\b(?:no (?:work )?(?:visa )?sponsorship|without (?:the need for )?(?:new )?(?:visa )?sponsorship|(?:cannot|can't|do not|won't|will not|unable to|not able to|don't|does not) (?:currently )?(?:provide |offer |support )?(?:visa )?sponsor\w*|visa sponsorship (?:is )?(?:not available|unavailable|not provided|not offered)|не надаємо візову підтримку)\b",
    re.IGNORECASE,
)
POSITIVE = re.compile(
    r"\b(?:(?:can|will|we) (?:provide |offer |support )?visa sponsorship|we (?:can |will )?sponsor (?:work )?visas?|visa sponsorship (?:is )?(?:available|provided|offered)|надаємо візову підтримку)\b",
    re.IGNORECASE,
)


def codes(text):
    return list(
        dict.fromkeys(AREAS[m[0].lower()] for m in re.finditer(rf"\b{AREA}\b", text, re.IGNORECASE))
    )


def location(body, place, p, evidence, constraints, *, us_restricted=False):
    m = LOCATION.search(body.removeprefix(place + "\n") if place else body)
    where = (m[1] or m[2]) if m else place
    areas = codes(where)
    if not areas and place:
        cities = {
            "barcelona": "ES",
            "madrid": "ES",
            "valencia": "ES",
            "berlin": "DE",
            "munich": "DE",
            "amsterdam": "NL",
            "london": "GB",
            "paris": "FR",
            "lisbon": "PT",
            "warsaw": "PL",
            "dublin": "IE",
            "bucharest": "RO",
            "toronto": "CA",
            "new york": "US",
            "san francisco": "US",
            "nyc": "US",
            "seattle": "US",
            "chicago": "US",
            "stockholm": "SE",
        }
        areas = list(
            dict.fromkeys(
                code
                for city, code in cities.items()
                if re.search(rf"\b{city}\b", place, re.IGNORECASE)
            )
        )
    if (
        p.work_country
        and (
            exception := re.search(
                rf"\b(?:except|excluding|excludes|not available in) (?:the )?({OPTIONS})",
                body,
                re.IGNORECASE,
            )
        )
        and p.work_country in codes(exception[1])
    ):
        evidence.append(exception[0])
        constraints.append(tr("advice.country_of_residence_excluded"))
        return p.work_country + " " + tr("advice.country_excluded"), -1
    if m or areas:
        evidence.append((m[0] if m else place)[:110])
    if not areas:
        if world := re.search(
            r"\b(?:home[- ]based [-–] worldwide|worldwide remote|remote (?:worldwide|globally|anywhere in the world)|work from anywhere(?! in)|anywhere in the world)\b",
            body,
            re.IGNORECASE,
        ):
            evidence.append(world[0])
            if re.search(
                r"\b(?:except|excluding|excludes|not available in)\b", body, re.IGNORECASE
            ):
                constraints.append(tr("advice.check_excluded_countries"))
                return tr("advice.worldwide_exclusions_apply"), 0
            return tr("advice.worldwide_strong_fit"), 2
        return (
            place[:80] + " " + tr("advice.check_hiring_eligibility")
            if place and place.lower() not in ("remote", "hybrid")
            else tr("advice.hiring_countries_unspecified")
        ), 0
    label = (tr("advice.multiple_locations") + " " if len(areas) > 1 else "") + " / ".join(
        areas[:8]
    )
    home = p.work_country
    if not home:
        return label + " " + tr("advice.verify_residency"), 0
    if home in areas and home not in label.split(" · ")[-1].split(" / "):
        label += " / " + home
    if home in areas:
        return label + " " + tr("advice.strong_fit"), 2
    if ("EU" in areas and home in EU) or (set(areas) & {"Europe", "EMEA"} and home in EUROPE):
        return label + " " + tr("advice.region_matches_check_hiring_eligibility"), 1
    if any(x in REGION.values() for x in areas) and home not in EUROPE:
        return label + " " + tr("advice.check_region"), 0
    note = (
        tr("advice.check_relocation")
        if p.relocation_worldwide
        else tr("advice.outside_your_current_location")
    )
    if not (us_restricted and p.relocation_worldwide):
        constraints.append(note)
    return label + " · " + note, -1


@dataclass(frozen=True)
class Conditions:
    geo: str
    authorization: str
    salary: str
    constraints: list[str]
    evidence: list[str]
    conflict: bool
    authorized: bool
    location_rank: int
    visa: str
    visa_specified: bool = False


@dataclass(frozen=True)
class Review:
    match: Match
    product: list[str]
    missing: list[str]
    domain: list[str]
    conditions: Conditions
    advice: str
    priority: int
    highlight: str
    tracks: tuple[str, ...] = ()
    requested: frozenset[str] = frozenset()
    evidenced: frozenset[str] = frozenset()
    native_required: bool = False
    mobile: bool = False
    role: str = ""

    @property
    def product_score(self):
        total = len(self.product) + len(self.missing)
        return f"{len(self.product)}/{total}" if total else "—"


def conditions(body: str, a: Info, p: Preferences, place=""):
    evidence = []
    constraints = []
    conflict = False
    geo, location_rank = location(
        body, place, p, evidence, constraints, us_restricted=a.us_restricted
    )
    if a.us_restricted:
        geo, location_rank = a.geo, -1
    permit = next(
        (
            match
            for match in PERMIT.finditer(body)
            if not re.search(
                r"(?:not (?:required|needed) to have|do not need|no) (?:a |the )?$",
                body[: match.start()],
                re.IGNORECASE,
            )
            and not re.match(
                r" (?:is )?not (?:needed|required)", body[match.end() :], re.IGNORECASE
            )
        ),
        None,
    )
    options = codes(permit[1] or "") if permit else []
    if permit:
        evidence.append(permit[0])
    flags = [p.work_authorization.get(x) if x in COUNTRIES.values() else None for x in options]
    permission = (
        True if True in flags else False if flags and all(x is False for x in flags) else None
    )
    auth = tr("advice.work_authorization_unconfirmed")
    if permission is True:
        auth = options[flags.index(True)] + " " + tr("advice.confirmed_in_profile")
    elif permission is False:
        auth = "/".join(options) + " " + tr("advice.no_permit_listed_in_profile")
    elif permit:
        auth = (
            ("/".join(options) or tr("advice.permit_required"))
            + " "
            + tr("advice.work_authorization_unconfirmed_2")
        )
    refusal = NEGATIVE.search(body)
    offer = POSITIVE.search(NEGATIVE.sub(" ", body))
    visa = tr("advice.unspecified")
    if refusal or offer:
        for match in (refusal, offer):
            if match:
                evidence.append(match[0])
        visa = (
            tr("advice.conflicting_terms")
            if refusal and offer
            else tr("advice.none")
            if refusal
            else tr("advice.offered")
        )
    if refusal and re.search(r"support visa transfers", body, re.IGNORECASE):
        visa = tr("advice.visa_transfers_only_check")
    if permission is not True and (permit or refusal):
        constraints.append(tr("advice.check_work_authorization"))
        conflict = permission is False and not offer
    tz = re.search(
        r"(?:GMT|UTC)\s*[+-]\d{1,2}(?:\s*(?:to|–)\s*(?:GMT|UTC)\s*[+-]\d{1,2})?",
        body,
        re.IGNORECASE,
    )
    if not tz:
        tz = re.search(
            r"\b(?:Eastern|Central|Mountain|Pacific)(?: (?:or|and) (?:Eastern|Central|Mountain|Pacific))? (?:standard |daylight )?time(?: ?zones?)?\b",
            body,
            re.IGNORECASE,
        )
    if tz:
        evidence.append(tz[0])
        constraints.append(tr("advice.schedule") + " " + tz[0])
    if a.mode in ("Remote", "Hybrid") and a.mode.lower() not in p.modes:
        constraints.append(tr("advice.work_mode_outside_preferences"))
    if a.mode == "On-site" and "onsite" not in p.modes:
        constraints.append(tr("advice.in_office_work"))
    if a.mode == "Hybrid":
        days = re.search(
            r"([1-5]) days? (?:per week |a week )?(?:in (?:the )?office|on.site)",
            body,
            re.IGNORECASE,
        )
        if days and p.max_office_days_week is not None and int(days[1]) > p.max_office_days_week:
            constraints.append(tr("advice.too_many_office_days"))
    salary = tr("advice.check_pay")
    if p.pay:
        target = (
            tr("pay.target", p.pay.minimum)
            if (p.pay.currency, p.pay.basis, p.pay.period) == ("EUR", "net", "month")
            else f"{p.pay.minimum} {p.pay.currency} {p.pay.basis}/{p.pay.period}"
        )
        salary = (
            {
                "match": tr("advice.meets_minimum"),
                "range": tr("advice.check_available_pay_range"),
                "low": tr("advice.estimate_below_minimum"),
            }.get(a.pay_state, tr("advice.check_take_home_pay"))
            + " · "
            + target
        )
    return Conditions(
        geo,
        auth,
        salary,
        list(dict.fromkeys(constraints)),
        evidence,
        conflict,
        permission is True,
        location_rank,
        visa,
        bool(refusal or offer),
    )


def review(title, body, profile: Profile, prefs: Preferences, a: Info, place=""):
    match = evaluate(title, body, profile)
    checks = conditions(body + "\n" + title, a, prefs, place)
    product, missing, domain = [], [], []
    projects = {}
    for fact in profile.facts:
        for tag in fact.skills:
            projects.setdefault(tag, fact.project)
    relevant = set(match.hits)
    requested = set()
    for tag, (label, pattern) in PRODUCT.items():
        if re.search(rf"\b(?:{pattern})\b", body, re.IGNORECASE):
            label = tr(label)
            requested.add(tag)
            if tag in projects:
                relevant.add(tag)
                product.append(f"{label} — {projects[tag]}")
            else:
                missing.append(label)
    for tag, pattern in DOMAINS.items():
        if tag in projects and re.search(rf"\b(?:{pattern})\b", body, re.IGNORECASE):
            relevant.add(tag)
            domain.append(f"{tag} — {projects[tag]}")
    tech = match.technical
    gaps = [
        s
        for s in match.verify
        if s.startswith("English")
        or s in ("Maps", "BLE", "Python", "React Native", "Backend at scale")
        or s in match.experience_gaps
    ]
    native = False
    if "Maps" in gaps:
        gaps[gaps.index("Maps")] = tr("advice.maps_experience")
    if re.search(
        r"\b(?:iOS/Swift|native iOS|native Android)\b", title, re.IGNORECASE
    ) and re.search(
        r"native (?:iOS|Android) (?:expertise|experience|engineer)|strong Swift",
        body,
        re.IGNORECASE,
    ):
        native = True
        gaps.append(tr("advice.depth_of_native_development_experience"))
    tracks = routes(title, body, prefs.tracks + prefs.packs)
    track, _ = best(tracks, match.hits)
    if not prefs.mobile or track and track not in (TRACKS["mobile_product"], TRACKS["flutter"]):
        gaps = list(dict.fromkeys(gaps + match.verify))
    concerns = checks.constraints + gaps
    if a.english == "Fluent":
        concerns.append(tr("advice.spoken_english_level"))
    if missing and not product:
        concerns.append(missing[0])
    if a.filter_reason or checks.conflict:
        advice = tr("advice.low_priority") + " " + (a.hidden or checks.authorization)
        priority = 0
    elif (
        prefs.mobile
        and re.search(r"\bweb (?:engineer|developer)\b", title, re.IGNORECASE)
        and not re.search(r"\b(?:mobile|ios|android)\b", title, re.IGNORECASE)
    ):
        advice = tr("advice.related_role_flutter_web_development")
        priority = 1
    elif tech is None:
        advice = tr("advice.limited_data_check_requirements")
        priority = 1
    elif tech < 50:
        advice = (
            tr("advice.strong_product_fit_verify_stack") + " "
            if len(product) >= 2
            else tr("advice.low_technical_match") + " "
        ) + ", ".join(match.verify[:2])
        priority = 1
    elif concerns:
        advice = tr("advice.check_first") + " " + " · ".join(concerns[:2])
        priority = 2
    elif tech >= 75 and len(match.hits) >= 3:
        advice = tr("advice.worth_applying")
        if a.pay_state != "match" or not checks.authorized:
            advice += " " + tr("advice.check_terms")
        priority = 4
    else:
        advice = (
            tr("advice.consider_check")
            + " "
            + (", ".join(match.verify[:2]) or tr("advice.details"))
        )
        priority = 3
    example = max(
        (f for f in profile.facts if f.highlight and relevant.intersection(f.skills)),
        key=lambda f: sum(
            2 if t in PRODUCT or t in DOMAINS else 1 for t in set(f.skills) & relevant
        ),
        default=None,
    )
    highlight = f"{example.project[:60]} · {example.highlight}" if example else ""
    from .career import literal_role

    role = next((r for r in prefs.roles if literal_role(r, title)), profile.title)
    return Review(
        match,
        product,
        missing,
        domain,
        checks,
        advice,
        priority,
        highlight,
        tracks,
        frozenset(requested),
        frozenset(requested & projects.keys()),
        native,
        prefs.mobile,
        role,
    )
