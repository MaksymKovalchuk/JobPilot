import re
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .career import PACKS, TRACKS


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, str_min_length=1
    )


class Fact(Strict):
    highlight: str | None = Field(default=None, max_length=220)
    skills: list[str] = Field(default_factory=list)
    id: str
    project: str
    claim: str
    source: Literal["cv_v8", "interview", "example", "cv", "portfolio", "self_report"]


class Profile(Strict):
    years: dict[str, int] = Field(default_factory=dict)
    vocabulary: list[str] = Field(default_factory=list, max_length=100)
    name: str
    title: str
    english: Literal["A1", "A2", "B1", "B2", "C1", "C2"]
    skills: list[str] = Field(min_length=1)
    facts: list[Fact] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_ids(self):
        if any(len(x) > 64 for x in self.vocabulary) or any(y < 0 for y in self.years.values()):
            raise ValueError("invalid evidence")
        if len({f.id for f in self.facts}) != len(self.facts):
            raise ValueError("duplicate fact id")
        return self


class Pay(Strict):
    minimum: int = Field(gt=0)
    currency: str = Field(pattern="^[A-Z]{3}$")
    period: Literal["hour", "month", "year"]
    basis: Literal["gross", "net", "invoice_ex_vat"]


class Preferences(Strict):
    packs: list[str] = Field(default_factory=list)
    timezone: str = "Europe/Madrid"
    mobile_fallback: bool | None = None
    exclude_titles: list[str] = Field(default_factory=list)

    @property
    def mobile(self) -> bool:
        if self.mobile_fallback is not None:
            return self.mobile_fallback
        return bool(
            set(self.tracks) & {"mobile_product", "flutter"}
            or any(
                re.search(r"\b(mobile|flutter|ios|android|мобільн\w*)\b", r, re.IGNORECASE)
                for r in self.roles
            )
        )

    tracks: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def known_tracks(self):
        try:
            ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("unknown timezone") from exc
        if len(set(self.packs)) != len(self.packs) or not set(self.packs) <= PACKS.keys():
            raise ValueError("invalid career packs")
        if len(set(self.tracks)) != len(self.tracks) or not set(self.tracks) <= TRACKS.keys():
            raise ValueError("invalid career tracks")
        return self

    roles: list[str] = Field(min_length=1)
    modes: list[Literal["remote", "hybrid", "onsite"]] = Field(min_length=1)
    preferred_regions: list[str]
    work_country: str | None = Field(default=None, pattern="^[A-Z]{2}$")
    hybrid_cities: list[str] | None = None
    max_office_days_week: int | None = Field(default=None, ge=0, le=7)
    status_note: str | None = None
    relocation_worldwide: bool = False
    exclude_us_local: bool = False
    pay: Pay | None = None
    contracts: list[str] | None = None
    work_authorization: dict[str, bool] = Field(default_factory=dict)
    interval_minutes: int = Field(default=30, ge=5, le=1440)


def location(
    p: Preferences,
    mode: str,
    *,
    countries: set[str] | None = None,
    worldwide=False,
    city: str | None = None,
    days: int | None = None,
) -> str:
    """Only assess physical location. Work permits are checked separately."""
    if mode not in {"remote", "hybrid", "onsite"}:
        return "review"
    if mode not in p.modes:
        return "skip"
    if worldwide and countries is not None:
        return "review"
    if not worldwide:
        if not countries or not p.work_country:
            return "review"
        if p.work_country not in {c.strip().upper() for c in countries}:
            return "review" if p.relocation_worldwide else "skip"
    if mode == "hybrid":
        if p.hybrid_cities == ["*"] and p.max_office_days_week == 7:
            return "match"
        if not city or not p.hybrid_cities:
            return "review"
        if "*" not in p.hybrid_cities and city.strip().casefold() not in {
            c.casefold() for c in p.hybrid_cities
        }:
            return "skip"
        if days is None or p.max_office_days_week is None or not 0 <= days <= 7:
            return "review"
        if days > p.max_office_days_week:
            return "skip"
    return "match"
