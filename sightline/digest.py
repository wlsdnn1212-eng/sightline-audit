"""Canonical JSON and SHA-256 digests.

The same canonical form is reproduced in the browser (viewer/single.html) so a
reviewer can re-hash any decision record and compare it with the digest stored
in the record and in the audit-report artifact held by Meko.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(obj: Any) -> str:
    """Deterministic JSON: sorted keys, no whitespace, UTF-8 characters kept."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_hex(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def record_digest(record: dict) -> str:
    """Digest of a record without its own ``digest`` field."""
    body = {k: v for k, v in record.items() if k != "digest"}
    return sha256_hex(canonical_json(body))
