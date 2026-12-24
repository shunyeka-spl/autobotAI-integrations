"""Validators for integration fields that are placed into a URL host.

Many integrations build their API host from a template such as
``https://{tenant}.api.vendor.com``. A value such as ``attacker.com:443#`` or
``attacker.com/`` would move the request, and its credentials, to another host.
These helpers accept only values that keep the host on the vendor's domain.
"""

import re
from typing import Iterable, Optional

_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def normalize_dns_label(value, field_name: str) -> str:
    """Return ``value`` lower-cased if it is a single DNS label, else raise ValueError.

    A single label (letters, digits and inner hyphens, at most 63 characters)
    cannot contain ``.``, ``:``, ``/``, ``@``, ``#`` or ``?``, so it cannot change
    the host it is placed into.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} is required")
    label = value.strip().lower()
    if not _DNS_LABEL_RE.fullmatch(label):
        raise ValueError(
            f"{field_name} must be a single DNS label: letters, digits and hyphens only"
        )
    return label


def normalize_dns_name(value, field_name: str) -> str:
    """Return ``value`` lower-cased if every dot-separated part is a DNS label."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} is required")
    name = value.strip().lower()
    if len(name) > 253 or not all(_DNS_LABEL_RE.fullmatch(part) for part in name.split(".")):
        raise ValueError(
            f"{field_name} must be a DNS name: letters, digits, hyphens and dots only"
        )
    return name


def normalize_choice(
    value, field_name: str, allowed: Iterable[str], default: Optional[str] = None
) -> str:
    """Return ``value`` lower-cased if it is one of ``allowed``.

    An empty value returns ``default`` when one is given.
    """
    allowed = tuple(allowed)
    if value is None or (isinstance(value, str) and not value.strip()):
        if default is not None:
            return default
        raise ValueError(f"{field_name} is required")
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be one of: {', '.join(allowed)}")
    choice = value.strip().lower()
    if choice not in allowed:
        raise ValueError(f"{field_name} must be one of: {', '.join(allowed)}")
    return choice
