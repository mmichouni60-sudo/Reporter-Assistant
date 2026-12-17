"""Transient, untrusted report context; never include report rows or SQL."""
import re
from typing import Literal

from pydantic import BaseModel, Field, ConfigDict, StrictInt, model_validator


class ReportState(BaseModel):
    """Only whitelisted report parameters; dates are rechecked in the DWH."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: Literal["annual", "rolling", "ytd", "consecutive", "explicit"]
    bounds: tuple[StrictInt, ...] = Field(min_length=2, max_length=4)
    dimension: Literal["گروه کالا", "کالا"] | None = None
    group: str | None = Field(default=None, min_length=1, max_length=100)
    ranking: Literal["رشد", "افت"] | None = None
    limit: StrictInt | None = Field(default=None, ge=1, le=200)

    @model_validator(mode="after")
    def check_parameters(self):
        compare = self.mode in ("ytd", "consecutive", "explicit")
        if len(self.bounds) != (4 if compare else 2):
            raise ValueError("Invalid period count")
        for key in self.bounds:
            year, md = divmod(key, 10000)
            month, day = divmod(md, 100)
            if not (1300 <= year <= 1499 and 1 <= month <= 12 and 1 <= day <= (31 if month <= 6 else 30)):
                raise ValueError("Invalid Persian date")
        if any(a > b for a, b in zip(self.bounds[::2], self.bounds[1::2])):
            raise ValueError("Invalid period order")
        if max(self.bounds)//10000 - min(self.bounds)//10000 >= 5:
            raise ValueError("Period spans more than five years")
        if self.mode == "annual" and (self.bounds[0] % 10000 != 101 or self.bounds[0]//10000 != self.bounds[1]//10000):
            raise ValueError("Invalid annual report")
        if self.mode == "ytd" and (self.bounds[0] % 10000 != 101 or self.bounds[2] % 10000 != 101 or
                                    self.bounds[0]//10000 != self.bounds[1]//10000 or
                                    self.bounds[2]//10000 != self.bounds[3]//10000 or
                                    self.bounds[0]//10000 >= self.bounds[2]//10000):
            raise ValueError("Invalid annual comparison")
        if self.group is not None and (not self.group.strip() or not re.fullmatch(r"[\w \u200c()\-]+", self.group)):
            raise ValueError("Invalid product group")
        if self.ranking and (not compare or not self.dimension):
            raise ValueError("Ranking requires a comparison and dimension")
        if self.limit is not None and not self.ranking:
            raise ValueError("Limit requires ranking")
        return self


class ReportContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=5, max_length=1000)
    title: str = Field(min_length=1, max_length=1000)
    state: ReportState | None = None


def context_payload(reports):
    if len(reports) > 3:
        raise ValueError("Too many previous reports")
    return [ReportContext.model_validate(report).model_dump(exclude_none=True) for report in reports]
