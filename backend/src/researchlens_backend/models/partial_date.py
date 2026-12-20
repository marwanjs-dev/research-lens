from datetime import date
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

DatePrecision = Literal["year", "month", "day"]


class PartialDate(BaseModel):
    """A date known to year, month or day precision.

    Sources often publish only "2026" or "2026-02". Storing those as a
    ``datetime.date`` would invent a month or day, so unknown parts stay None.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    year: int = Field(ge=1, le=9999)
    month: int | None = Field(default=None, ge=1, le=12)
    day: int | None = Field(default=None, ge=1, le=31)

    @model_validator(mode="after")
    def _check_calendar(self) -> Self:
        if self.day is not None:
            if self.month is None:
                raise ValueError("a day requires a month")
            # Rejects impossible dates such as 30 February.
            date(self.year, self.month, self.day)
        return self

    @property
    def precision(self) -> DatePrecision:
        if self.month is None:
            return "year"
        return "month" if self.day is None else "day"

    def to_date(self) -> date | None:
        """Return an exact date only when all three parts are known."""
        if self.month is None or self.day is None:
            return None
        return date(self.year, self.month, self.day)

    def __str__(self) -> str:
        parts = [f"{self.year:04d}"]
        if self.month is not None:
            parts.append(f"{self.month:02d}")
            if self.day is not None:
                parts.append(f"{self.day:02d}")
        return "-".join(parts)
