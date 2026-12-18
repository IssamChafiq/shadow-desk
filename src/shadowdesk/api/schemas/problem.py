from __future__ import annotations

from pydantic import BaseModel, Field


class FieldError(BaseModel):
    """One field-level validation error, mapped onto a form field by the UI."""

    loc: list[str | int]
    msg: str
    type: str


class ProblemDetail(BaseModel):
    """RFC 9457 problem details body (``application/problem+json``)."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    errors: list[FieldError] | None = Field(
        default=None, description="Present on validation errors (HTTP 422)."
    )
