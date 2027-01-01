"""Fill payments.method_detail (the exact way a payment was made, shown on the client's receipt card) for online
payments made before Dec 31, 2026, by reading each one back from Stripe / Razorpay.

    python backfill_payment_method_detail.py            # dry run: shows what it would do, changes nothing
    python backfill_payment_method_detail.py --write    # saves it

Run after `alembic upgrade head` (revision d4f6b8a0c2e3 adds the column). Safe to run again: only rows with an
empty method_detail are touched, and nothing else on the payment changes. Manual payments (UPI / bank transfer the
client reported, offline payments an admin recorded) have no gateway to ask and keep their method label.
Uses the same Stripe key as checkout (Checkout Sessions: Read); Razorpay rows only if the Razorpay keys are set.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import app.db_models  # noqa: F401,E402 — registers every model
from app.core.database import SessionLocal  # noqa: E402
from app.platform.models.billing import Payment  # noqa: E402
from app.platform.services import payments, razorpay_api, stripe_api  # noqa: E402


def _stripe_detail(pay: Payment) -> str | None:
    session = stripe_api.get_checkout_session(pay.gateway_payment_id)
    intent = payments._expanded(session.get("payment_intent"))
    return payments.stripe_method_detail(payments._expanded(intent.get("latest_charge")))


def _razorpay_detail(pay: Payment) -> str | None:
    if not (pay.transaction_reference or "").startswith("pay_"):
        return None
    return payments.razorpay_method_detail(razorpay_api.get_payment(pay.transaction_reference))


def main(write: bool) -> int:
    use_stripe = stripe_api.enabled()
    use_razorpay = razorpay_api.enabled()
    if not use_stripe:
        print("STRIPE_SECRET_KEY is blank: Stripe payments are skipped.")
    db = SessionLocal()
    counts = {"filled": 0, "no detail": 0, "skipped": 0, "errors": 0}
    try:
        rows = (db.query(Payment)
                .filter(Payment.gateway.in_(("stripe", "razorpay")), Payment.method_detail.is_(None),
                        Payment.status.in_(("succeeded", "refunded", "pending")))
                .order_by(Payment.created_at).all())
        for pay in rows:
            if (pay.gateway == "stripe" and (not use_stripe or not pay.gateway_payment_id)) or \
                    (pay.gateway == "razorpay" and not use_razorpay):
                counts["skipped"] += 1
                continue
            try:
                detail = _stripe_detail(pay) if pay.gateway == "stripe" else _razorpay_detail(pay)
            except Exception as e:  # one payment Stripe / Razorpay can't find shouldn't stop the rest
                counts["errors"] += 1
                print(f"  error  {pay.payment_number}  {pay.gateway}: {e}")
                continue
            if not detail:
                counts["no detail"] += 1
                print(f"  none   {pay.payment_number}  {pay.gateway} ({pay.status}): the gateway gave no method details")
                continue
            counts["filled"] += 1
            print(f"  fill   {pay.payment_number}  {pay.created_at:%b %d, %Y}  ${pay.amount:,.2f}  -> {detail}")
            if write:
                pay.method_detail = detail[:80]
        if write:
            db.commit()
    finally:
        db.close()
    print(("Saved. " if write else "Dry run, nothing saved (add --write to save). ")
          + ", ".join(f"{k}: {v}" for k, v in counts.items()))
    return 1 if counts["errors"] else 0


if __name__ == "__main__":
    sys.exit(main("--write" in sys.argv[1:]))
