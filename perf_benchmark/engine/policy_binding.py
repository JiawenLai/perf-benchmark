from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PolicyBinding:
    category: str
    name: str
    config: object
    build: object | None
    order: int = 0
