from app.core.audit import append_audit_event
from app.core.runtime import logger
from datetime import datetime
from datetime import timezone
from sqlalchemy.ext.asyncio import AsyncSession
from app import models
import uuid


def _audit_request_fields(request) -> dict:
    """Device and network fields of an audit event, read from the request (best effort)."""
    fields = dict.fromkeys((
        "user_agent", "ip_hash", "ip_address", "device_type", "browser", "os",
        "location_city", "location_country",
    ))
    if request is None:
        return fields
    try:
        from app.utils import device_utils

        user_agent = request.headers.get("User-Agent", "")
        ip = device_utils.get_client_ip(request)
        device_info = device_utils.parse_user_agent(user_agent)
        location = device_utils.get_location_from_ip(ip)
        fields.update(
            user_agent=user_agent,
            ip_hash=device_utils.hash_ip(ip),
            ip_address=device_utils.mask_ip(ip),
            device_type=device_info.get("device_type"),
            browser=device_info.get("browser"),
            os=device_info.get("os"),
            location_city=location.get("city"),
            location_country=location.get("country"),
        )
    except Exception as exc:
        # Device details are optional; the event itself is still written.
        logger.warning("Audit event recorded without device details: %s", type(exc).__name__)
    return fields


async def log_audit(
    db: AsyncSession,
    user_id,
    action: str,
    entity_type: str = None,
    entity_id = None,
    description: str = None,
    metadata: dict = None,
    request = None,
    session_id = None,
    *,
    actor_type: str,
    extra_data: dict = None,
    category: str = None,
    severity: str = None,
):
    """Append one hash-chained event to docs.audit_events in the caller's transaction.

    ``actor_type`` is "customer" (``user_id`` is a users id), "admin" (an
    admin_users id) or "system" (``user_id`` may be None). ``extra_data`` is
    an alias of ``metadata``; ``category`` and ``severity`` default to the
    AuditAction mapping. The event is written at once and holds the audit
    chain lock until the caller's transaction ends. This function never
    commits: the caller commits once, after it, so the business write and its
    audit event commit or roll back together. Database errors propagate.
    """
    if metadata is not None and extra_data is not None:
        raise TypeError("log_audit() takes metadata or extra_data, not both")
    if metadata is None:
        metadata = extra_data

    from app.utils import device_utils

    if not description:
        description = device_utils.format_event_description(action, metadata) if request else action

    payload = {}
    if metadata is not None:
        payload["metadata"] = metadata
    if entity_id is not None and not isinstance(entity_id, uuid.UUID):
        try:
            entity_id = uuid.UUID(str(entity_id))
        except ValueError:
            # Not a UUID: keep the reference in the payload instead.
            payload["entity_ref"] = str(entity_id)
            entity_id = None

    await append_audit_event(db, {
        "occurred_at": datetime.now(timezone.utc),
        "actor_type": actor_type,
        "actor_id": user_id,
        "action": action,
        "category": category or models.AuditAction.get_category(action),
        "severity": severity or models.AuditAction.get_severity(action),
        "entity_type": entity_type,
        "entity_id": entity_id,
        "description": description,
        "session_id": session_id,
        **_audit_request_fields(request),
        "payload": payload,
    })
