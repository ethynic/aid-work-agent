"""Lifecycle policy installed by the application for trusted cloud workflows."""

from dataclasses import dataclass
from enum import Enum, auto

_policies = {}


class ReadbackStatus(Enum):
    NOT_APPLICABLE = auto()
    AUTHORIZED = auto()
    REJECTED = auto()


@dataclass(frozen=True)
class ReadbackScope:
    status: ReadbackStatus
    original_invocation_id: str | None = None
    error_code: str | None = None

    def __post_init__(self):
        if self.status is ReadbackStatus.NOT_APPLICABLE:
            if self.original_invocation_id is None and self.error_code is None:
                return
        elif self.status is ReadbackStatus.AUTHORIZED:
            if (isinstance(self.original_invocation_id, str) and self.original_invocation_id.strip()
                    and self.error_code is None):
                return
        elif self.status is ReadbackStatus.REJECTED:
            if self.original_invocation_id is None and isinstance(self.error_code, str) and self.error_code.strip():
                return
        raise ValueError('Invalid readback scope')


def register_product_policies(policies):
    _policies.update(policies)


def product_policies():
    return _policies.copy()


def product_policy(provider):
    return _policies.get(provider) or {}


def invocation_policy(invocation):
    return product_policy(invocation.get('provider_key')).get('invocation_kinds', {}).get(invocation.get('business_kind'), {})


def safe_product_read(cursor, invocation):
    probe = product_policy(invocation.get('provider_key')).get('safe_read')
    return bool(probe and probe(cursor, invocation))
