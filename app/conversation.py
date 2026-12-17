"""Transient, untrusted report context; never include report rows or SQL."""
from pydantic import BaseModel, Field, ConfigDict


class ReportContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=5, max_length=1000)
    title: str = Field(min_length=1, max_length=1000)


def context_payload(reports):
    if len(reports) > 3:
        raise ValueError("Too many previous reports")
    return [ReportContext.model_validate(report).model_dump() for report in reports]
