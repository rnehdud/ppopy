"""Public widget fields and the deliberately smaller model/cache boundary."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..v3_contracts import RuntimeTurnResponseV3


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class WeatherSnapshot(Record):
    observed_at: datetime
    source: str = "open-meteo"
    status: Literal["known", "unknown"] = "unknown"
    temperature_c: float | None = Field(default=None, ge=-100, le=70)
    humidity_pct: float | None = Field(default=None, ge=0, le=100)
    uv_index_max: float | None = Field(default=None, ge=0, le=30)
    precipitation_probability: float | None = Field(default=None, ge=0, le=100)
    temp_delta_c: float | None = Field(default=None, ge=-100, le=100)
    humidity_delta_pct: float | None = Field(default=None, ge=-100, le=100)
    uv_delta: float | None = Field(default=None, ge=-30, le=30)
    change_badges: list[str] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def validate_known(self):
        values = (self.temperature_c, self.humidity_pct, self.uv_index_max, self.precipitation_probability)
        deltas = (self.temp_delta_c, self.humidity_delta_pct, self.uv_delta)
        if self.observed_at.tzinfo is None:
            raise ValueError("Weather timestamps require a timezone")
        if self.status == "known" and any(value is None for value in values):
            raise ValueError("Known weather requires all four measurements")
        if self.status == "unknown" and (
            any(value is not None for value in (*values, *deltas)) or self.change_badges
        ):
            raise ValueError("Unknown weather must not carry measurements")
        return self


class CalendarEventSummary(Record):
    """Ephemeral widget output. Never pass this object to the model or cache."""

    title: str = Field(max_length=500)
    start: datetime
    end: datetime

    @model_validator(mode="after")
    def validate_times(self):
        if self.start.tzinfo is None or self.end.tzinfo is None or self.end <= self.start:
            raise ValueError("Calendar events require ordered, timezone-aware timestamps")
        return self


class CalendarActivityHint(Record):
    source: Literal["calendar_hint"] = "calendar_hint"
    status: Literal["known", "unknown"] = "unknown"
    outdoor_window: Literal["morning", "afternoon", "evening", "multiple", "unknown"] = "unknown"
    activity_hint: Literal["outdoor", "exercise", "extended_outing", "unknown"] = "unknown"


class CalendarSnapshot(Record):
    source: Literal["google_calendar", "synthetic_calendar"]
    status: Literal["known", "unknown"]
    events: list[CalendarEventSummary] = Field(default_factory=list, max_length=100)


class RoutineUse(Record):
    product_id: str
    version: str
    name: str
    schedule: str
    order: int


class CachedDailyRecommendation(Record):
    """The entire cache payload. Widget events and OAuth fields have no slot."""

    routine_hash: str
    date: date
    context_fingerprint: str
    generated_at: datetime
    expires_at: datetime
    recommendation: RuntimeTurnResponseV3

    @model_validator(mode="after")
    def solution_only(self):
        if self.recommendation.status != "completed" or self.recommendation.questions:
            raise ValueError("Cache only completed daily recommendations")
        if self.generated_at.tzinfo is None or self.expires_at.tzinfo is None:
            raise ValueError("Cache timestamps require timezones")
        return self


class ProactiveMoment(Record):
    slot: Literal["morning", "pre_event", "evening"]
    time_label: str = Field(min_length=1, max_length=32)
    title: str = Field(min_length=1, max_length=80)
    summary: str = Field(min_length=1, max_length=240)
    trigger: str = Field(min_length=1, max_length=60)


class DailyRecommendationResponse(Record):
    mode: Literal["development_preview"] = "development_preview"
    production_enabled: Literal[False] = False
    requires_approval: Literal[True] = True
    saved: Literal[False] = False
    ephemeral_cache: Literal[True] = True
    persisted_to_routine: Literal[False] = False
    date: date
    routine_hash: str
    routine: list[RoutineUse]
    weather: WeatherSnapshot
    calendar: CalendarSnapshot
    calendar_hint: CalendarActivityHint
    recommendation: RuntimeTurnResponseV3
    timeline: list[ProactiveMoment] = Field(default_factory=list, max_length=4)
    cache_hit: bool
    generated_at: datetime
    expires_at: datetime | None
