"""Internal phase deadlines used by the Requests transport."""

from dataclasses import dataclass


@dataclass(frozen=True)
class PhaseTimeout:
    connect: float = None
    read: float = None
