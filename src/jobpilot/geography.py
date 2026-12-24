"""Applicant location requirements, independent of nationality or visa assumptions."""

import re

US = r"(?:USA?|U\.S\.(?:A\.)?|United States(?: of America)?|США)"
CITY = r"(?:New York(?: City)?|NYC|San Francisco|Seattle|Boston|Austin,? TX|Chicago|Los Angeles|San Diego|San Jose,? CA|Miami,? FL|Washington,? DC|Denver,? CO|Bay Area|Brooklyn,? NY|Dallas,? TX|Atlanta,? GA)"
OFFICE = r"(?:hybrid|on[- ]?site|in[- ]office|office[- ]based|гібрид\w*|з офісу|в офісі)"
OTHER = r"(?:EU|Europe|EMEA|Spain|UK|United Kingdom|Canada|Germany|Romania|Ukraine|Poland|Berlin|London|Barcelona|Madrid|Toronto|Paris|India|Mexico|Portugal|France|Italy|Netherlands|Ireland|Sweden|Australia|LATAM|APAC)"
FLEX = r"(?:worldwide remote|remote (?:worldwide|globally)|work from anywhere(?! in)|remote (?:from|within|in) (?:the )?(?:EU|Europe|EMEA|Spain)|anywhere in (?:Europe|the world)|віддалено з будь-якої країни)"


def us_filter(a, title, body, place=""):
    text = title + "\n" + body
    # Avoid treating the pronoun "us" as a country.
    text = re.sub(r"\bus\b", "", text)
    explicit = rf"(?:\b(?:{US})[- ]only\b|\b(?:must (?:currently )?(?:live|reside|be (?:based|located)) in|remote (?:only )?(?:within|from|in)|only (?:from|in)|лише з|тільки з) (?:the )?{US}(?!\w)|\bUS[- ]based (?:candidates|applicants) only)"
    restricted = re.search(explicit, text, re.IGNORECASE)
    local = re.search(rf"(?<!\w)(?:{US}|{CITY})(?!\w)", place, re.IGNORECASE)
    onsite = re.search(rf"\b{OFFICE}\b", text, re.IGNORECASE)
    adjacent = re.search(
        rf"\b(?:{OFFICE})\b[ :,(|/–—-]*(?:(?:role |work )?(?:in |at |from |у |в )?(?:the )?)(?:{CITY}|{US})(?!\w)|(?<!\w)(?:{CITY}|{US})[ ,:()|/–—-]+{OFFICE}\b",
        text,
        re.IGNORECASE,
    )
    remote = re.search(
        rf"\bremote(?:\s*[(\[:,|–—-]\s*|[ ]+){US}(?=\s*(?:$|[,;.)|\n\]]))|\b{US}[- ]remote\b",
        text,
        re.IGNORECASE,
    )
    if (
        (not restricted and re.search(FLEX, text, re.IGNORECASE))
        or re.search(rf"\b{OTHER}\b", place, re.IGNORECASE)
        or re.search(
            rf"\b{US}\s*(?:or |and |/|, |& |чи |або )(?:the )?{OTHER}\b|\b{OTHER}\s*(?:or |and |/|, |& )(?:the )?{US}\b",
            text,
            re.IGNORECASE,
        )
    ):
        return
    if restricted and re.search(
        r"(?:not|no need to)\s*$", text[: restricted.start()], re.IGNORECASE
    ):
        restricted = None
    if adjacent and re.search(r"(?:not|no|optional)\s*$", text[: adjacent.start()], re.IGNORECASE):
        adjacent = None
    if (
        local
        and re.search(r"\bremote\b", place, re.IGNORECASE)
        and not re.search(r"hours|time|team|client|company", place, re.IGNORECASE)
    ):
        remote = local
    if local and (
        permit := re.search(
            rf"\bmust (?:already )?(?:be (?:work authori[sz]ed|authori[sz]ed to work)|have (?:the )?right to work) in (?:the )?{US}(?!\w) without (?:the need for )?(?:new )?(?:visa )?sponsorship\b",
            text,
            re.IGNORECASE,
        )
    ):
        reason = "США · потрібен чинний дозвіл без нового спонсорства"
        if not a.hidden:
            a.hidden = reason
            a.evidence = permit[0]
        a.geo = reason
        return
    if local and not onsite and not remote and not restricted:
        a.geo = "Локація у США · уточнити можливість роботи з-за кордону"
        return
    if adjacent and re.search(
        r"\b(?:US|USA) (?:company|client|team|hours|time|timezone|based company)\b",
        text[adjacent.start() : adjacent.end() + 20],
        re.IGNORECASE,
    ):
        adjacent = None
    evidence = restricted or remote or adjacent or (local and onsite)
    if not evidence:
        return
    office = adjacent or (local and onsite and not remote)
    if office:
        a.mode = "Hybrid" if re.search(r"hybrid|гібрид", text, re.IGNORECASE) else "On-site"
    reason = "США · потрібна присутність в офісі" if office else "США · найм лише в межах країни"
    if not a.hidden or a.hidden == "Лише офіс":
        a.hidden = reason
        a.evidence = place[:140] if local else evidence[0]
    a.geo = reason
