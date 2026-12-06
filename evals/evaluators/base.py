from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class EvalResult:
    name: str
    passed: bool
    details: list[str] = field(default_factory=list)
