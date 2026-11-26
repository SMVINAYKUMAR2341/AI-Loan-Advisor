"""Idempotency-Key support for state-changing endpoints.

A client sends one ``Idempotency-Key`` per submission attempt and reuses it
when it retries that attempt. The endpoint stores the key with a fingerprint
of the request, so a repeat of the same request returns the original result
and creates nothing, and the same key with a different request is refused.
"""

import hashlib
import json

from pydantic import BaseModel

IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
IDEMPOTENCY_KEY_MAX_LENGTH = 100
# Set to "true" on a response that returns the stored result of an earlier request.
IDEMPOTENT_REPLAYED_HEADER = "Idempotent-Replayed"


def request_fingerprint(body: BaseModel) -> str:
    """Return the SHA-256 (hex) of the canonical JSON of a validated request body.

    Keys are sorted and whitespace is removed, so the fingerprint depends only
    on the field values, not on how the client serialised them.
    """
    canonical = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
