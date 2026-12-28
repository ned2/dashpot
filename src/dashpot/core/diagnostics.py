"""Publish one Diagnostic: what an observation could not do, and why."""

from __future__ import annotations

from typing import Literal

from .pydantic import ObservationModel


class Diagnostic(ObservationModel):
    source: str
    severity: Literal["info", "warning", "error"]
    message: str
    code: str | None = None
