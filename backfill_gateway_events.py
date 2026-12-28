"""Fill Admin > Gateway events from Stripe's own event list (the last 30 days; Stripe keeps no older events).

    python backfill_gateway_events.py            # dry run: shows what it would do, changes nothing
    python backfill_gateway_events.py --write    # saves it

For each Stripe event of the 7 kinds the webhook listens to:
- already in Gateway events: fills in the amount and Stripe id that rows from before Dec 26, 2026 lack
  (its result and time are left as they are);
- missing (the webhook never reached us, or arrived before events were kept): handled exactly as the webhook
  would be. That is safe to repeat, and it records a payment the webhook missed. The row gets Stripe's own time.
Needs the Stripe key's Events: Read permission.
"""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import app.db_models  # noqa: F401,E402 — registers every model
from app.core.database import SessionLocal  # noqa: E402
from app.platform.services import gateway_events, payments, stripe_api  # noqa: E402

TYPES = ["checkout.session.completed", "checkout.session.async_payment_succeeded", "checkout.session.async_payment_failed",
         "checkout.session.expired", "charge.refunded", "charge.dispute.created", "charge.dispute.closed"]


def stripe_events() -> list[dict]:
    """Every event of TYPES Stripe still has, oldest first (so a payment's events apply in the order they happened)."""
    out, after = [], None
    while True:
        page = stripe_api._call("GET", "/events", {"limit": 100, "types": TYPES, **({"starting_after": after} if after else {})})
        out += page.get("data") or []
        if not page.get("has_more") or not page.get("data"):
            return list(reversed(out))
        after = page["data"][-1]["id"]


def main(write: bool) -> int:
    if not stripe_api.enabled():
        print("STRIPE_SECRET_KEY is blank: nothing to read.")
        return 1
    try:
        events = stripe_events()
    except stripe_api.StripeError as e:
        print(f"Stripe refused the event list: {e}\nThe key needs Events: Read (Developers > API keys > edit the key).")
        return 1
    db = SessionLocal()
    counts = {"filled": 0, "added": 0, "unchanged": 0, "errors": 0}
    try:
        for ev in events:
            kind, when = ev.get("type", ""), datetime.fromtimestamp(int(ev.get("created") or 0), timezone.utc)
            amount, currency, object_id = gateway_events.details("stripe", kind, ev)
            row = gateway_events.find(db, "stripe", ev["id"])
            if gateway_events.is_repeat(row):
                if row.amount is None and amount is not None or not row.object_id and object_id:
                    print(f"  fill   {when:%b %d %H:%M}  {gateway_events.label(kind):<22} {amount or '':>10} {currency or ''}")
                    if write:
                        row.amount = row.amount if row.amount is not None else amount
                        row.currency = row.currency or currency
                        row.object_id = row.object_id or object_id
                        db.commit()
                    counts["filled"] += 1
                else:
                    counts["unchanged"] += 1
                continue
            print(f"  add    {when:%b %d %H:%M}  {gateway_events.label(kind):<22} {amount or '':>10} {currency or ''}")
            counts["added"] += 1
            if not write:
                continue
            try:
                result = payments.handle_stripe_event(db, ev)
                saved = gateway_events.find(db, "stripe", ev["id"])
                if saved and result != "duplicate":
                    saved.received_at = when  # Stripe's time, not now
                    db.commit()
                print(f"         -> {result}")
            except Exception as e:  # e.g. Stripe unreachable while reading a session back
                db.rollback()
                counts["errors"] += 1
                print(f"         -> error: {gateway_events.short_error(e)}")
    finally:
        db.close()
    print(f"\n{len(events)} event(s) at Stripe: {counts['added']} to add, {counts['filled']} to fill in, "
          f"{counts['unchanged']} already complete, {counts['errors']} error(s).")
    if not write:
        print("Dry run: nothing was saved. Run again with --write to save.")
    return 1 if counts["errors"] else 0


if __name__ == "__main__":
    sys.exit(main("--write" in sys.argv[1:]))
