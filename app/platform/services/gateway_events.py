"""Gateway events (Dec 2026): every webhook Stripe and Razorpay send, kept so admins can see and act on them.

The webhook handlers in payments.py apply an event and call save(); webhooks.py calls record_failed() when applying
raised (the gateway retries, and the retry that succeeds updates the same row) and record_rejected() when the
signature didn't check out. Admins see the list under Admin > Gateway events, with what needs attention on top.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core.config import settings
from app.modules.client.models.client import Client
from app.platform.models.billing import Invoice, Payment, PaymentEvent
from app.platform.models.system import AuditLog

OFFICE_TZ = ZoneInfo("Asia/Kolkata")  # times on the page are office time, like the Celery schedule
KEEP_DAYS = 365            # older events are deleted by the daily Celery job (gateways retry for 3 days at most)
REJECTED_PER_HOUR = 20     # unsigned / forged requests recorded per gateway per hour, so a flood can't fill the table

# What admins read instead of the gateway's own event names
LABELS = {
    "checkout.session.completed": "Checkout completed",
    "checkout.session.async_payment_succeeded": "Bank payment cleared",
    "checkout.session.async_payment_failed": "Bank payment failed",
    "checkout.session.expired": "Checkout expired",
    "charge.refunded": "Refund",
    "charge.dispute.created": "Dispute opened",
    "charge.dispute.updated": "Dispute updated",
    "charge.dispute.closed": "Dispute closed",
    "payment.authorized": "Payment authorized",
    "payment.captured": "Payment received",
    "payment.failed": "Payment failed",
    "order.paid": "Order paid",
    "refund.created": "Refund started",
    "refund.processed": "Refund",
    "virtual_account.credited": "Bank transfer received",
    "payment.dispute.created": "Dispute opened",
    "payment.dispute.won": "Dispute won",
    "payment.dispute.lost": "Dispute lost",
    "payment.dispute.closed": "Dispute closed",
    "payment.dispute.under_review": "Dispute under review",
    "payment.dispute.action_required": "Dispute needs a reply",
}
RESULTS = ("applied", "ignored", "failed", "rejected")
# A dispute must be answered at the gateway within days or the money is lost, so these always need an admin
DISPUTE_OPENED = ("charge.dispute.created", "payment.dispute.created", "payment.dispute.action_required")
GATEWAYS = {"stripe": "Stripe", "razorpay": "Razorpay"}
# Simplified Dec 28 2026: three filters only. Done = applied on its own; Handled = an admin acted and left a note.
VIEWS = [("attention", "Action needed"), ("done", "Done"), ("handled", "Handled"), ("all", "All")]

# The Status column: one word for what happened, decided from the event kind (applied events) or the result
_PAID = ("checkout.session.async_payment_succeeded", "payment.captured", "order.paid", "virtual_account.credited")
_FAILED = ("checkout.session.async_payment_failed", "payment.failed")
_REFUND = ("charge.refunded", "refund.processed", "refund.created")
_DISPUTE_CLOSED = ("charge.dispute.closed", "payment.dispute.closed", "payment.dispute.won", "payment.dispute.lost")
# Paid by: short names for the payment's method (the long ones on the invoice page don't fit a table column)
PAID_BY = {"card": "Card", "ach": "Bank (ACH)", "upi": "UPI", "bank_transfer": "Bank transfer", "card_inr": "Card",
           "netbanking": "Net banking", "wallet": "Wallet", "emi": "Card EMI", "paylater": "Pay later",
           "cash": "Cash", "check": "Check"}
# What the admin should do with a row that needs action
HINTS = {
    "dispute": "The client's bank raised a dispute. Reply with proof (engagement letter, filed return) before the deadline.",
    "failed": "Our site couldn't update this payment. The gateway tries again on its own; if it is still here tomorrow, open it at the gateway.",
    "rejected": "A request that didn't come from the gateway was blocked. If this keeps happening, check the webhook secret.",
    "ignored": "Money for a payment we can't find on our site. Open it at the gateway to see who paid.",
}


def label(kind: str) -> str:
    return LABELS.get(kind) or (kind.replace("_", " ").replace(".", " · ").capitalize() if kind else "Unverified request")


def _money(value, currency) -> tuple[Decimal | None, str | None]:
    """Gateways send the smallest unit (cents / paise)."""
    try:
        return (Decimal(int(value)) / 100).quantize(Decimal("0.01")), (str(currency or "").upper()[:3] or None)
    except (TypeError, ValueError, InvalidOperation):
        return None, None


def details(gateway: str, kind: str, event: dict) -> tuple[Decimal | None, str | None, str | None]:
    """(amount, currency, the gateway's object id) for one event, read only from fields we already trust."""
    if gateway == "stripe":
        obj = (event.get("data") or {}).get("object") or {}
        cents = obj.get("amount_refunded") if kind == "charge.refunded" else obj.get("amount_total", obj.get("amount"))
        amount, currency = _money(cents, obj.get("currency")) if cents is not None else (None, None)
        return amount, currency, (str(obj.get("id"))[:100] if obj.get("id") else None)
    payload = event.get("payload") or {}

    def entity(name: str) -> dict:
        return ((payload.get(name) or {}).get("entity")) or {}

    kind_entity = entity("dispute") if kind.startswith("payment.dispute.") else entity("refund") if kind.startswith("refund.") else {}
    obj = kind_entity or entity("payment")
    amount, currency = _money(obj["amount"], obj.get("currency")) if obj.get("amount") is not None else (None, None)
    return amount, currency, (str(obj.get("id"))[:100] if obj.get("id") else None)


def find(db: Session, gateway: str, event_id: str) -> PaymentEvent | None:
    return db.query(PaymentEvent).filter(PaymentEvent.gateway == gateway, PaymentEvent.event_id == event_id).first()


def is_repeat(row: PaymentEvent | None) -> bool:
    """An event seen before is skipped, unless applying it failed last time: then the gateway's retry is applied."""
    return bool(row) and row.result != "failed"


def save(db: Session, row: PaymentEvent | None, gateway: str, event_id: str, kind: str, event: dict,
         payment_id: str | None) -> PaymentEvent:
    """Record an applied / ignored event (the caller commits with the payment change, so both land or neither does)."""
    amount, currency, object_id = details(gateway, kind, event)
    if row is None:
        row = PaymentEvent(gateway=gateway, event_id=event_id[:100])
        db.add(row)
    row.event_type, row.payment_id = kind[:100], payment_id
    row.result, row.error = ("applied" if payment_id else "ignored"), None
    row.amount, row.currency, row.object_id = amount, currency, object_id
    return row


def short_error(e: Exception) -> str:
    """The error's type and first line only: a database error's later lines hold the query's values (client data)."""
    first = (str(e).strip().splitlines() or [""])[0]
    return f"{type(e).__name__}: {first}"[:200] if first else type(e).__name__


def record_failed(db: Session, gateway: str, event_id: str, kind: str, event: dict, error: str) -> None:
    """Applying the event raised and was rolled back. Keep a row so admins see it; the gateway's retry updates it."""
    if not event_id:
        return
    try:
        row = find(db, gateway, event_id[:100])
        if is_repeat(row):
            return
        amount, currency, object_id = details(gateway, kind, event)
        if row is None:
            row = PaymentEvent(gateway=gateway, event_id=event_id[:100], event_type=kind[:100] or "unknown")
            db.add(row)
        row.result, row.error = "failed", (error or "Couldn't apply the event.")[:255]
        row.amount, row.currency, row.object_id = amount, currency, object_id
        db.commit()
    except Exception:  # recording must never change the answer the gateway gets
        db.rollback()


def record_rejected(db: Session, gateway: str, reason: str) -> None:
    """A request whose signature didn't check out. Nothing in it is trusted, so only the time and the reason are kept."""
    try:
        since = datetime.now(timezone.utc) - timedelta(hours=1)
        recent = (db.query(func.count(PaymentEvent.id))
                  .filter(PaymentEvent.gateway == gateway, PaymentEvent.result == "rejected", PaymentEvent.received_at >= since)
                  .scalar())
        if recent >= REJECTED_PER_HOUR:
            return
        db.add(PaymentEvent(gateway=gateway, event_id=f"rejected-{uuid.uuid4()}", event_type="", result="rejected",
                            error=(reason or "Signature didn't match.")[:255]))
        db.commit()
    except Exception:
        db.rollback()


# ── Admin side ────────────────────────────────────────────────────────────────

def _attention():
    return PaymentEvent.handled_at.is_(None) & or_(
        PaymentEvent.result.in_(("failed", "rejected", "ignored")), PaymentEvent.event_type.in_(DISPUTE_OPENED))


def attention_count(db: Session) -> int:
    return db.query(func.count(PaymentEvent.id)).filter(_attention()).scalar() or 0


def dashboard_url(ev: PaymentEvent, pay: Payment | None) -> str | None:
    """Where to act on the event at the gateway (a dispute is answered there)."""
    if ev.gateway == "stripe":
        base = "https://dashboard.stripe.com/" + ("test/" if "_test_" in (settings.STRIPE_SECRET_KEY or "") else "")
        if ev.event_type.startswith("charge.dispute.") and ev.object_id:
            return f"{base}disputes/{ev.object_id}"
        if pay and (pay.transaction_reference or "").startswith("pi_"):
            return f"{base}payments/{pay.transaction_reference}"
        return None
    if ev.gateway == "razorpay":
        if ev.event_type.startswith("payment.dispute."):
            return "https://dashboard.razorpay.com/app/disputes"
        if pay and (pay.gateway_payment_id or "").startswith("pay_"):
            return f"https://dashboard.razorpay.com/app/payments/{pay.gateway_payment_id}"
    return None


def problem(ev: PaymentEvent) -> str | None:
    """Why a row needs an admin (a key of HINTS), or None."""
    if ev.event_type in DISPUTE_OPENED:
        return "dispute"
    return ev.result if ev.result in ("failed", "rejected", "ignored") else None


def status(ev: PaymentEvent, pay: Payment | None) -> tuple[str, str]:
    """(label, pill tone) for the Status column."""
    kind = ev.event_type
    if ev.result == "failed":
        return "Couldn't update", "coral"
    if ev.result == "rejected":
        return "Blocked", "coral"
    if ev.result == "ignored":
        return "Unknown payment", "amber"
    if kind.startswith(("charge.dispute.", "payment.dispute.")) and kind not in _DISPUTE_CLOSED:
        return "Dispute", "coral"
    if kind in _DISPUTE_CLOSED:
        outcome = "won" if kind.endswith(".won") else "lost" if kind.endswith(".lost") else (pay.dispute_status if pay else None)
        return ("Dispute won", "green") if outcome == "won" else ("Dispute lost", "coral") if outcome == "lost" else ("Dispute closed", "slate")
    if kind in _REFUND:
        return "Refunded", "slate"
    if kind in _FAILED:
        return "Failed", "coral"
    if kind == "checkout.session.expired":
        return "Cancelled", "slate"
    if kind == "payment.authorized":
        return "Pending", "amber"
    if kind in _PAID or kind == "checkout.session.completed" and pay and pay.status not in ("pending", "processing"):
        return "Paid", "green"
    if kind == "checkout.session.completed":
        return "Pending", "amber"  # bank (ACH) debit: clears in a few days, then "Paid" arrives
    return label(kind), "slate"


def paid_by(pay: Payment | None) -> str:
    if not pay or pay.payment_method in ("stripe", "razorpay"):  # checkout not finished: no method yet
        return ""
    return PAID_BY.get(pay.payment_method, pay.payment_method.replace("_", " ").title())


def list_events(db: Session, view: str = "", gateway: str = "", limit: int = 200) -> list[dict]:
    q = (db.query(PaymentEvent, Payment, Client, Invoice).outerjoin(Payment, Payment.id == PaymentEvent.payment_id)
         .outerjoin(Client, Client.id == Payment.client_id).outerjoin(Invoice, Invoice.id == Payment.invoice_id))
    if gateway in GATEWAYS:
        q = q.filter(PaymentEvent.gateway == gateway)
    if view == "attention":
        q = q.filter(_attention())
    elif view == "done":
        q = q.filter(PaymentEvent.handled_at.is_(None), ~_attention())
    elif view == "handled":
        q = q.filter(PaymentEvent.handled_at.isnot(None))
    rows = q.order_by(PaymentEvent.received_at.desc()).limit(limit).all()
    out = []
    for ev, pay, client, invoice in rows:
        why = problem(ev) if ev.handled_at is None else None
        status_label, tone = status(ev, pay)
        out.append({
            "event": ev, "payment": pay, "invoice": invoice, "at": _office_time(ev.received_at),
            "handled_at": _office_time(ev.handled_at), "gateway": GATEWAYS.get(ev.gateway, ev.gateway.title()),
            "status": status_label, "tone": tone, "paid_by": paid_by(pay), "dispute": ev.event_type in DISPUTE_OPENED,
            "client_name": f"{client.first_name or ''} {client.last_name or ''}".strip() if client else "",
            "client_number": client.client_number if client else "",
            "attention": bool(why), "hint": HINTS.get(why, ""),
            "dashboard_url": dashboard_url(ev, pay),
            "can_recheck": bool(pay and pay.gateway in ("stripe", "razorpay") and pay.gateway_payment_id),
        })
    return out


def _office_time(at: datetime | None) -> datetime | None:
    if at is None:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(OFFICE_TZ)


def mark_handled(db: Session, actor_id: str, ev: PaymentEvent, note: str) -> str | None:
    note = (note or "").strip()
    if not note:
        return "Add a short note on what was done."
    if ev.handled_at:
        return "This event is already marked as handled."
    ev.handled_at, ev.handled_by_account_id, ev.handled_note = datetime.now(timezone.utc), actor_id, note[:500]
    db.add(AuditLog(actor_account_id=actor_id, action="gateway_event_handled", entity_type="payment_event", entity_id=ev.id,
                    old_values=None, new_values={"event": ev.event_type, "result": ev.result, "note": note[:500]}))
    db.commit()
    return None


def prune(db: Session, now: datetime | None = None) -> int:
    """Delete events older than KEEP_DAYS, but never a dispute or failure nobody has marked as handled yet."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=KEEP_DAYS)
    n = (db.query(PaymentEvent).filter(PaymentEvent.received_at < cutoff,
                                       or_(PaymentEvent.handled_at.isnot(None), ~_attention_kinds()))
         .delete(synchronize_session=False))
    db.commit()
    return n


def _attention_kinds():
    return or_(PaymentEvent.result == "failed", PaymentEvent.event_type.in_(DISPUTE_OPENED))
