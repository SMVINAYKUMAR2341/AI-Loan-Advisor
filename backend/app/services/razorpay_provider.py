"""Razorpay test orders only. Never capture, transfer or issue payouts."""
import hmac
import json
import os
import re
from uuid import UUID

import httpx
from fastapi import HTTPException

from app import models
from app.services import payments

PROVIDER = payments.RAZORPAY_TEST
ORDER_ID = re.compile(r"order_[A-Za-z0-9]{1,48}")


def credentials():
    payments.sandbox_only()
    key, secret, webhook = (os.getenv("RAZORPAY_TEST_" + name, "").strip()
                            for name in ("KEY_ID", "KEY_SECRET", "WEBHOOK_SECRET"))
    if (os.getenv("RAZORPAY_TEST_ENABLED") != "1" or
            not re.fullmatch(r"rzp_test_[A-Za-z0-9]+", key) or not secret or not webhook):
        raise HTTPException(503, "Razorpay test integration disabled or unconfigured")
    return key, secret, webhook


async def _orders(order_id=None, *, payload=None):
    key, secret, _ = credentials()
    try:
        async with httpx.AsyncClient(base_url="https://api.razorpay.com/v1/",
                                     auth=(key, secret), timeout=8, trust_env=False) as client:
            if order_id is None:
                response = await client.post("orders", json=payload)
            else:
                response = await client.get("orders/" + order_id)
            response.raise_for_status()
            order = response.json()
            if not isinstance(order, dict) or not ORDER_ID.fullmatch(str(order.get("id", ""))):
                raise ValueError
            return order
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Test order unconfirmed. Reconcile before retrying.") from None


def verify(raw, signature):
    _, _, secret = credentials()
    expected = hmac.digest(secret.encode(), raw, "sha256").hex()
    if not signature or not signature.isascii() or not hmac.compare_digest(expected, signature):
        raise HTTPException(401, "Invalid Razorpay test signature")
    try:
        event = json.loads(raw)
        if event["event"] not in ("payment.captured", "payment.failed", "order.paid"):
            return None
        payload = event["payload"]
        order_id = (payload["order"]["entity"]["id"] if event["event"] == "order.paid"
                    else payload["payment"]["entity"]["order_id"])
        if not ORDER_ID.fullmatch(order_id):
            raise ValueError
        return order_id
    except (ValueError, KeyError, TypeError):
        raise HTTPException(422, "Invalid Razorpay test event") from None


async def _bind(db, order, attempt_id):
    # Same lock order as payments.receive. The provider echoes our unique receipt.
    attempt = await db.get(payments.Attempt, attempt_id)
    if not payments.is_external(attempt):
        raise HTTPException(404, "Test collection not found")
    await db.get(models.LoanApplication, attempt.application_id, with_for_update=True,
                 populate_existing=True)
    attempt = await db.get(payments.Attempt, attempt_id, with_for_update=True, populate_existing=True)
    if (not payments.is_external(attempt) or order.get("receipt") != attempt_id.hex or order.get("currency") != "INR"
            or type(order.get("amount")) is not int or order["amount"] != attempt.amount_paise
            or attempt.reference not in (None, order["id"])):
        raise HTTPException(409, "Test order does not match reservation")
    attempt.reference = order["id"]
    await db.flush()
    return attempt


async def create(db, attempt, replay):
    key, _, _ = credentials()
    result = dict(payments.describe(attempt), key_id=key, order_id=attempt.reference)
    result["provider"] = PROVIDER
    attempt_id = attempt.id
    # Persist before network I/O. Never resend an ambiguous POST on replay.
    await db.commit()
    if not replay:
        order = await _orders(payload=dict(amount=result["amount_paise"], currency="INR",
                                           receipt=attempt_id.hex, partial_payment=False))
        bound = await _bind(db, order, attempt_id)
        result.update(order_id=bound.reference, status=bound.status)
        await db.commit()
    if not result["order_id"]:
        result["issue"] = "ORDER_UNCONFIRMED"
    return result


async def reconcile(db, order_id):
    if not ORDER_ID.fullmatch(order_id):
        raise HTTPException(422, "Invalid test order ID")
    order = await _orders(order_id)
    try:
        attempt_id = UUID(str(order.get("receipt")))
    except ValueError:
        raise HTTPException(409, "Unknown test receipt") from None
    if order["id"] != order_id:
        raise HTTPException(409, "Unexpected test order ID")
    attempt = await _bind(db, order, attempt_id)
    result = dict(provider=PROVIDER, order_id=order_id, attempt_id=attempt_id)
    # A failed checkout can be retried against the same order. Keep its reservation.
    if order.get("status") == "paid":
        if (type(order.get("amount_paid")) is not int or order["amount_paid"] != attempt.amount_paise
                or order.get("amount_due") != 0):
            raise HTTPException(409, "Test order is not fully paid")
        notice = payments.Notice(event_id=payments.RAZORPAY_EVENT_PREFIX + order_id, attempt_id=attempt_id,
                                 currency="INR", amount_paise=attempt.amount_paise, status="SUCCESS")
        # Polls and signed webhook retries share one canonical settlement event.
        result.update(await payments.receive(
            db, notice, notice.model_dump_json().encode(), verified_order_id=order_id,
        ))
    elif order.get("status") not in ("created", "attempted") or attempt.status == "SUCCESS":
        raise HTTPException(409, "Unexpected test order status")
    result["status"] = attempt.status
    await db.commit()
    return result
