"""Plugin contract. Only static subscription metadata may leave the collector."""
from dataclasses import dataclass
from typing import Callable, Optional, TypedDict
import re


class QuotaWindow(TypedDict, total=False):
    label: str
    kind: str
    unit: str
    remaining_percent: float
    reset_at: Optional[str]
    costs: dict


@dataclass(frozen=True)
class Subscription:
    id: str
    name: str
    color: str
    group: str = ''
    order: int = 100

    def __post_init__(self):
        if not (re.fullmatch('[a-z][a-z0-9_-]{0,31}', self.id)
                and re.fullmatch(r'[\w ./+-]{1,24}', self.name)
                and re.fullmatch('#[0-9a-fA-F]{6}', self.color)):
            raise ValueError('Invalid subscription metadata')

    def matches(self, row):
        return not self.group or row['label'].rpartition(' · ')[0] == self.group


@dataclass(frozen=True)
class QuotaProvider:
    source: str
    kind: str
    collect: Callable[[], list[QuotaWindow]]
    subscriptions: tuple[Subscription, ...]
    binary: str = ''
    enabled: Callable[[], bool] = lambda: True
    private: bool = False
    validate: Optional[Callable[[list[QuotaWindow], float], None]] = None
