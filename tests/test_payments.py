"""Client payments (UPI / bank transfer submitted for verification, Stripe Checkout and its webhooks), against an
in-memory SQLite database."""
from __future__ import annotations

import hashlib
import hmac
import json
import time

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.db_models  # noqa: F401
from app.core.config import settings
from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.modules.admin.models.admin import Admin
from app.modules.admin.services import billing
from app.modules.client.models.client import Client
from app.platform.models.auth import AccountType, AuthAccount
from app.platform.models.billing import Invoice, Payment, Service
from app.platform.models.lookups import AccountTypeLookup, CaseStage, TaxYear
from app.platform.models.tax_filing import TaxFiling

@pytest.fixture(autouse=True)
def _pay_in_inr_on(monkeypatch):
    """Pay in INR is hidden on the live site for now (PAY_IN_INR_ON); these tests cover it switched on."""
    monkeypatch.setattr(settings, "PAY_IN_INR_ON", True)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PAYMENT_PROOFS_DIR", str(tmp_path / "proofs"))
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _db
    db = Session()
    for i, (code, internal) in enumerate([("CLIENT", False), ("STAFF", True), ("ADMIN", True)], 1):
        db.add(AccountTypeLookup(id=i, code=code, name=code.title(), number_prefix=code[:3], portal_path="/" + code.lower(),
                                 has_case_access=True, is_internal=internal, sort_order=i))
    db.add_all([
        CaseStage(id=1, code="pending_review", name="Registered", client_status="Submitted", sort_order=1),
        CaseStage(id=2, code="payment_pending", name="Payment Pending", client_status="In Progress", sort_order=2),
        CaseStage(id=3, code="client_review", name="Client Review", client_status="In Progress", sort_order=3),
        TaxYear(year=2025, name="2025", is_open=True, is_default=True, is_active=True, sort_order=1),
        Service(service_code="FED", name="Federal return", base_price=Decimal("150.00")),
    ])
    people = {}

    def account(key, kind, model):
        acc = AuthAccount(email=f"{key}@x.test", password_hash="x", account_type=kind, is_active=True, is_verified=True)
        db.add(acc)
        db.flush()
        person = model(account_id=acc.id, first_name=key.title(), last_name="T", **({"phone": "1"} if model is Client else {}))
        db.add(person)
        db.flush()
        people[key] = {"account": acc, "person": person, "cookie": {"access_token": create_access_token(acc.email, kind.value)}}

    account("client", AccountType.CLIENT, Client)
    account("other", AccountType.CLIENT, Client)
    account("admin", AccountType.ADMIN, Admin)
    filing = TaxFiling(client_id=people["client"]["person"].id, tax_year=2025, filing_type="individual",
                       first_name="Client", last_name="T", email="client@x.test", status="payment_pending")
    db.add(filing)
    db.commit()
    svc = db.query(Service).one()
    inv, err = billing.create_invoice(db, people["admin"]["account"].id, filing.id, {svc.id: "1"}, "0", "0",
                                      date.today().isoformat(), "")
    assert not err
    billing.issue_invoice(db, people["admin"]["account"].id, inv)
    people.update(Session=Session, filing_id=filing.id, invoice_id=inv.id)
    yield people
    app.dependency_overrides.clear()
    db.close()


def as_(env, key) -> TestClient:
    c = TestClient(app)
    c.cookies.update({**env[key]["cookie"], "tax_year": "2025"})
    return c


def submit(client: TestClient, invoice_id: str, ref: str = "UTR412345678901", **extra):
    data = {"invoice_id": invoice_id, "payment_method": "upi", "transaction_reference": ref,
            "sent_amount": "12500", "sent_currency": "INR", "pay_amount": "150", **extra}
    return client.post("/client/payments/manual", data=data, follow_redirects=False)


def test_client_sees_amount_due(env):
    page = as_(env, "client").get("/client/make-payment")
    assert page.status_code == 200
    # Make Payment is its own page: Pay in USD or Pay in INR, and the client types the amount (blank, up to the balance).
    assert 'name="pay_option" value="usd"' in page.text and 'name="pay_option" value="inr"' in page.text
    assert 'name="pay_amount"' in page.text and 'max="150.00"' in page.text and 'value="150.00"' not in page.text
    assert 'action="/client/payments/manual"' in page.text


def test_no_default_amount(env):
    """The client always types the amount; a blank amount is refused, not taken as the full balance (Nov 2026)."""
    client = as_(env, "client")
    assert "error=" in submit(client, env["invoice_id"], pay_amount="").headers["location"]
    page = client.get("/client/make-payment").text
    assert 'value="150.00"' not in page and 'name="sent_amount" type="number" min="1" step="0.01" required placeholder' in page
    db = env["Session"]()
    assert db.query(Payment).count() == 0
    db.close()


def test_partial_payment_leaves_the_rest_due(env):
    client, admin = as_(env, "client"), as_(env, "admin")
    assert "error=" in submit(client, env["invoice_id"], pay_amount="150.01").headers["location"]  # more than due
    assert "error=" in submit(client, env["invoice_id"], pay_amount="0").headers["location"]
    assert "saved=" in submit(client, env["invoice_id"], pay_amount="100").headers["location"]
    db = env["Session"]()
    pay = db.query(Payment).filter(Payment.status == "pending").one()
    assert pay.amount == Decimal("100.00")
    admin.post(f"/admin/payments/payments/{pay.id}/verify", follow_redirects=False)
    db.expire_all()
    assert db.get(Invoice, env["invoice_id"]).status == "partially_paid"
    assert db.get(TaxFiling, env["filing_id"]).status == "payment_pending"  # not paid in full yet
    assert 'max="50.00"' in client.get("/client/make-payment").text
    db.close()


def test_submit_reject_resubmit_verify(env):
    client, admin = as_(env, "client"), as_(env, "admin")
    r = client.post("/client/payments/manual", data={"invoice_id": env["invoice_id"], "payment_method": "bank_transfer",
                                                     "transaction_reference": "FED123456", "sent_amount": "150",
                                                     "sent_currency": "USD", "pay_amount": "150"},
                    files={"proof": ("slip.png", b"\x89PNG\r\n\x1a\n data", "image/png")}, follow_redirects=False)
    assert r.status_code == 303 and "saved=" in r.headers["location"]
    # Payment details live on Make Payment now (client feedback, Dec 2026), not on Tax Summary
    assert r.headers["location"].startswith("/client/make-payment?") and r.headers["location"].endswith("#payment-details")
    page = client.get(r.headers["location"]).text
    assert 'id="payment-details"' in page and "FED123456" in page and "received your payment details" in page
    assert 'id="payment-details"' not in client.get("/client/tax-summary").text
    # one visible Make payment heading (the card with Secure checkout); the page h1 is for screen readers only
    assert 'class="cx-pagehead__title sr-only"' in page and "Secure checkout" in page
    db = env["Session"]()
    pay = db.query(Payment).one()
    assert pay.status == "pending" and pay.amount == Decimal("150.00") and pay.proof_path
    assert db.get(Invoice, env["invoice_id"]).status == "issued"  # pending doesn't count yet

    # No "one pending at a time" rule any more (client feedback, Nov 2026), but a reference can't be used twice
    assert "error=" in submit(client, env["invoice_id"], ref="FED123456").headers["location"]
    assert admin.post(f"/admin/payments/invoices/{env['invoice_id']}/void", follow_redirects=False).headers["location"].count("error=")
    assert admin.get(f"/admin/payments/payments/{pay.id}/proof").content == b"\x89PNG\r\n\x1a\n data"
    assert "Awaiting verification" in admin.get("/admin/payments").text

    admin.post(f"/admin/payments/payments/{pay.id}/reject", data={"reason": "No payment found"}, follow_redirects=False)
    db.expire_all()
    assert db.get(Payment, pay.id).status == "failed"
    assert "No payment found" in client.get("/client/make-payment").text

    assert "saved=" in submit(client, env["invoice_id"]).headers["location"]
    pay2 = db.query(Payment).filter(Payment.status == "pending").one()
    assert pay2.original_amount == Decimal("12500.00") and pay2.original_currency == "INR"
    admin.post(f"/admin/payments/payments/{pay2.id}/verify", follow_redirects=False)
    db.expire_all()
    assert db.get(Payment, pay2.id).status == "succeeded"
    assert db.get(Invoice, env["invoice_id"]).status == "paid"
    assert db.get(TaxFiling, env["filing_id"]).status == "client_review"
    db.close()


def test_client_cannot_pay_someone_elses_invoice(env):
    r = submit(as_(env, "other"), env["invoice_id"])
    assert "error=" in r.headers["location"]
    db = env["Session"]()
    assert db.query(Payment).count() == 0
    db.close()


def test_rejects_bad_input(env):
    client = as_(env, "client")
    assert "error=" in submit(client, env["invoice_id"], ref="12").headers["location"]
    assert "error=" in submit(client, env["invoice_id"], sent_amount="abc").headers["location"]
    assert "error=" in submit(client, env["invoice_id"], payment_method="card").headers["location"]
    bad_proof = client.post("/client/payments/manual", data={"invoice_id": env["invoice_id"], "payment_method": "upi",
                                                             "transaction_reference": "UTR99999", "sent_amount": "1",
                                                             "sent_currency": "INR"},
                            files={"proof": ("x.exe", b"MZ", "application/octet-stream")}, follow_redirects=False)
    assert "error=" in bad_proof.headers["location"]


# ── Pay in INR without a gateway: UPI QR with the amount filled in, and bank transfer ──

def test_upi_qr_has_the_amount_and_invoice(env, monkeypatch):
    from app.platform.services import payments
    monkeypatch.setattr(settings, "PAYMENT_UPI_ID", "covrenttax@icici")
    monkeypatch.setattr(settings, "PAYMENT_UPI_PAYEE", "CovrentTax India")
    link = payments.upi_link("13275", "INV-0001<script>")
    assert link == "upi://pay?pa=covrenttax@icici&pn=CovrentTax%20India&am=13275.00&cu=INR&tn=INV-0001script"
    assert "am=" not in payments.upi_link("abc", "")  # no amount yet: a QR for any amount
    client = as_(env, "client")
    r = client.get("/client/payments/upi-qr?am=13275&tn=INV-0001")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml") and b"<svg" in r.content
    page = client.get("/client/make-payment").text
    assert "data-upi-qr" in page and "Pay with UPI app" in page
    assert TestClient(app).get("/client/payments/upi-qr", follow_redirects=False).status_code in (303, 401)  # signed in only


def test_upi_qr_off_without_upi_id(env):
    assert as_(env, "client").get("/client/payments/upi-qr?am=10").status_code == 404


def test_inr_bank_transfer_with_rate(env, monkeypatch):
    from app.platform.services import payments
    monkeypatch.setattr(settings, "PAYMENT_BANK_DETAILS_IN", "Account name: CovrentTax\nIFSC: HDFC0001234")
    db = env["Session"]()
    payments.set_inr_rate(db, env["admin"]["account"].id, "88.50")
    db.close()
    client, admin = as_(env, "client"), as_(env, "admin")
    page = client.get("/client/make-payment").text
    assert 'value="bank_transfer"' in page and "IFSC: HDFC0001234" in page and 'data-rate="88.5000"' in page
    r = client.post("/client/payments/manual", follow_redirects=False, data={
        "invoice_id": env["invoice_id"], "payment_method": "bank_transfer", "transaction_reference": "HDFCN52024111012345",
        "pay_amount": "150", "sent_amount": "13275", "sent_currency": "INR"})
    assert "saved=" in r.headers["location"]
    db = env["Session"]()
    pay = db.query(Payment).one()
    assert pay.payment_method == "bank_transfer" and pay.original_amount == Decimal("13275.00") and pay.status == "pending"
    assert "In use" in admin.get("/admin/settings").text
    admin.post(f"/admin/payments/payments/{pay.id}/verify", follow_redirects=False)
    db.expire_all()
    assert db.get(Invoice, env["invoice_id"]).status == "paid"
    db.close()


# ── Stripe (the Stripe API is faked; webhooks are signed for real) ────────────

class FakeStripe:
    """Checkout sessions in memory. `state[session_id]` is what Stripe would report: open / paid / processing /
    failed / expired."""

    def __init__(self):
        self.sessions, self.state, self.refunds = {}, {}, []

    def create_checkout_session(self, *, amount, payment_id, success_url, cancel_url, **_):
        sid = f"cs_test_{len(self.sessions) + 1}"
        self.sessions[sid] = {"amount": amount, "payment_id": payment_id, "cancel_url": cancel_url}
        self.state[sid] = "open"
        return sid, f"https://checkout.stripe.test/{sid}"

    def get_checkout_session(self, sid):
        state, amount = self.state[sid], self.sessions[sid]["amount"]
        session = {"id": sid, "amount_total": int(amount * 100), "currency": "usd",
                   "status": {"open": "open", "expired": "expired"}.get(state, "complete"),
                   "payment_status": "paid" if state == "paid" else "unpaid"}
        if session["status"] == "complete":
            ach = state in ("processing", "failed")
            session["payment_intent"] = {
                "id": f"pi_{sid}", "status": {"paid": "succeeded", "processing": "processing"}.get(state, "requires_payment_method"),
                "last_payment_error": {"message": "The bank account has insufficient funds."} if state == "failed" else None,
                "latest_charge": {"id": f"ch_{sid}", "payment_method_details": {"type": "us_bank_account", "us_bank_account": {"bank_name": "Chase", "last4": "6789"}} if ach else
                                  {"type": "card", "card": {"brand": "visa", "last4": "4242", "wallet": {"type": "apple_pay"}}},
                                  "balance_transaction": {"fee": 465} if state == "paid" else None}}
        return session

    def expire_checkout_session(self, sid):
        from app.platform.services.stripe_api import StripeError
        if self.state[sid] != "open":
            raise StripeError("not open", "checkout_session_not_open", 400)
        self.state[sid] = "expired"
        return {"id": sid, "status": "expired"}

    def create_refund(self, payment_intent_id, amount, idempotency_key, reason="requested_by_customer"):
        self.refunds.append((payment_intent_id, amount))
        return {"id": f"re_{len(self.refunds)}", "status": "succeeded"}


WHSEC = "whsec_test_secret"


@pytest.fixture()
def fake_stripe(monkeypatch):
    from app.platform.services import stripe_api
    fake = FakeStripe()
    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_x")
    monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", WHSEC)
    for name in ("create_checkout_session", "get_checkout_session", "expire_checkout_session", "create_refund"):
        monkeypatch.setattr(stripe_api, name, getattr(fake, name))
    return fake


def send_event(event: dict, secret: str = WHSEC, age: int = 0):
    body = json.dumps(event).encode()
    t = int(time.time()) - age
    sig = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return TestClient(app).post("/webhooks/stripe", content=body,
                                headers={"Stripe-Signature": f"t={t},v1={sig}", "Content-Type": "application/json"})


def start(client: TestClient, invoice_id: str, **extra):
    data = {"invoice_id": invoice_id, "pay_amount": "150", **extra}
    return client.post("/client/payments/stripe/start", data=data, follow_redirects=False)


def completed(sid: str, event_id: str = "evt_1", kind: str = "checkout.session.completed") -> dict:
    return {"id": event_id, "type": kind, "data": {"object": {"id": sid}}}


def test_stripe_is_offered_under_pay_in_usd_when_configured(env, fake_stripe):
    page = as_(env, "client").get("/client/make-payment").text
    # Pay in USD → Pay now → the "Complete your payment" window posts to Stripe Checkout
    assert "data-pay-open" in page and 'action="/client/payments/stripe/start"' in page and "Secured by Stripe" in page
    assert "Card payment isn't switched on yet" not in page


def test_stripe_off_without_keys(env):
    client = as_(env, "client")
    assert "Card payment isn't switched on yet" in client.get("/client/make-payment").text
    assert "error=" in start(client, env["invoice_id"]).headers["location"]


def test_stripe_checkout_paid(env, fake_stripe):
    client = as_(env, "client")
    r = start(client, env["invoice_id"])
    assert r.status_code == 303 and r.headers["location"] == "https://checkout.stripe.test/cs_test_1"
    # walked away and started again: the first page is closed at Stripe so it can't be paid any more
    start(client, env["invoice_id"])
    assert fake_stripe.state["cs_test_1"] == "expired"
    fake_stripe.state["cs_test_2"] = "paid"
    r = client.get("/client/payments/stripe/return?session_id=cs_test_2", follow_redirects=False)
    assert "saved=" in r.headers["location"]
    client.get("/client/payments/stripe/return?session_id=cs_test_2", follow_redirects=False)  # refresh: no change
    db = env["Session"]()
    pay = db.query(Payment).filter(Payment.gateway_payment_id == "cs_test_2").one()
    assert pay.status == "succeeded" and pay.transaction_reference == "pi_cs_test_2" and pay.payment_method == "card"
    # the exact way it was paid is kept for the client's receipt card (Dec 31 2026)
    assert pay.method_detail == "Apple Pay (Visa •••• 4242)"
    assert "Apple Pay (Visa •••• 4242)" in client.get("/client/make-payment").text
    assert pay.amount == Decimal("150.00") and pay.fee_amount == Decimal("4.65")
    assert db.query(Payment).filter(Payment.gateway_payment_id == "cs_test_1").one().status == "failed"
    assert db.get(Invoice, env["invoice_id"]).status == "paid"
    assert db.get(TaxFiling, env["filing_id"]).status == "client_review"
    db.close()


def test_stripe_cancel_and_other_clients(env, fake_stripe):
    client, other = as_(env, "client"), as_(env, "other")
    assert "error=" in start(other, env["invoice_id"]).headers["location"]
    start(client, env["invoice_id"])
    fake_stripe.state["cs_test_1"] = "paid"
    assert "error=" in other.get("/client/payments/stripe/return?session_id=cs_test_1",
                                 follow_redirects=False).headers["location"]
    db = env["Session"]()
    pay = db.query(Payment).one()
    assert pay.status == "pending"
    fake_stripe.state["cs_test_1"] = "open"
    other.get(f"/client/payments/stripe/cancel?payment={pay.id}", follow_redirects=False)  # not theirs: ignored
    assert fake_stripe.state["cs_test_1"] == "open"
    client.get(f"/client/payments/stripe/cancel?payment={pay.id}", follow_redirects=False)
    db.expire_all()
    assert db.get(Payment, pay.id).status == "failed" and fake_stripe.state["cs_test_1"] == "expired"
    db.close()
    assert "Not accepted" not in client.get("/client/make-payment").text  # an unfinished checkout isn't listed


def test_webhook_signature_is_checked(env, fake_stripe):
    event = completed("cs_test_1")
    assert send_event(event, secret="whsec_wrong").status_code == 400
    assert send_event(event, age=3600).status_code == 400  # replayed an hour later
    assert TestClient(app).post("/webhooks/stripe", json=event).status_code == 400  # unsigned
    assert send_event(event).json()["result"] == "ignored"  # signed, but not one of our payments
    assert TestClient(app).post("/webhooks/paypal", json={}).status_code == 404  # PayPal is gone


def test_ach_clears_through_webhooks(env, fake_stripe):
    client, admin = as_(env, "client"), as_(env, "admin")
    start(client, env["invoice_id"])
    fake_stripe.state["cs_test_1"] = "processing"  # an ACH debit: Checkout completes, the money clears days later
    assert send_event(completed("cs_test_1")).json()["result"] == "applied"
    db = env["Session"]()
    pay = db.query(Payment).one()
    assert pay.status == "pending" and pay.payment_method == "ach" and pay.transaction_reference == "pi_cs_test_1"
    assert db.get(Invoice, env["invoice_id"]).status == "issued"
    assert "Processing at your bank" in client.get("/client/make-payment").text
    from app.platform.services import payments as client_payments
    assert client_payments.pending_payments(db) == []  # Stripe confirms it, not an admin
    assert "error=" in admin.post(f"/admin/payments/payments/{pay.id}/verify", follow_redirects=False).headers["location"]

    fake_stripe.state["cs_test_1"] = "paid"
    paid = completed("cs_test_1", "evt_2", "checkout.session.async_payment_succeeded")
    assert send_event(paid).json()["result"] == "applied"
    assert send_event(paid).json()["result"] == "duplicate"  # Stripe redelivers: applied once
    db.expire_all()
    assert db.get(Payment, pay.id).status == "succeeded" and db.get(Invoice, env["invoice_id"]).status == "paid"
    db.close()


def test_ach_failure(env, fake_stripe):
    client = as_(env, "client")
    start(client, env["invoice_id"])
    fake_stripe.state["cs_test_1"] = "failed"
    send_event(completed("cs_test_1", kind="checkout.session.async_payment_failed"))
    db = env["Session"]()
    pay = db.query(Payment).one()
    assert pay.status == "failed" and "insufficient funds" in pay.failure_reason
    db.close()
    assert "insufficient funds" in client.get("/client/make-payment").text


def test_admin_refund_and_dispute(env, fake_stripe):
    client, admin = as_(env, "client"), as_(env, "admin")
    start(client, env["invoice_id"])
    fake_stripe.state["cs_test_1"] = "paid"
    client.get("/client/payments/stripe/return?session_id=cs_test_1", follow_redirects=False)
    db = env["Session"]()
    pay = db.query(Payment).one()
    assert "Refund payment" in admin.get(f"/admin/payments/invoices/{env['invoice_id']}").text
    assert "error=" in admin.post(f"/admin/payments/payments/{pay.id}/refund", data={"amount": "200"},
                                  follow_redirects=False).headers["location"]
    assert "error=" in admin.post(f"/admin/payments/payments/{pay.id}/refund", data={"amount": ""},
                                  follow_redirects=False).headers["location"]  # no "blank refunds it all"
    assert "saved=" in admin.post(f"/admin/payments/payments/{pay.id}/refund", data={"amount": "50"},
                                  follow_redirects=False).headers["location"]
    assert fake_stripe.refunds == [("pi_cs_test_1", Decimal("50.00"))]
    db.expire_all()
    pay = db.get(Payment, pay.id)
    assert pay.status == "succeeded" and pay.refunded_amount == Decimal("50.00")
    assert db.get(Invoice, env["invoice_id"]).status == "partially_paid"  # $100 kept of $150
    assert "$50.00 refunded" in client.get("/client/make-payment").text
    # Stripe's own charge.refunded for that same refund changes nothing
    send_event({"id": "evt_r1", "type": "charge.refunded",
                "data": {"object": {"payment_intent": "pi_cs_test_1", "amount_refunded": 5000}}})
    db.expire_all()
    assert db.get(Payment, pay.id).refunded_amount == Decimal("50.00")
    send_event({"id": "evt_d1", "type": "charge.dispute.created",
                "data": {"object": {"id": "dp_1", "payment_intent": "pi_cs_test_1", "status": "needs_response"}}})
    db.expire_all()
    assert db.get(Payment, pay.id).dispute_status == "needs_response"
    send_event({"id": "evt_d2", "type": "charge.dispute.closed",
                "data": {"object": {"id": "dp_1", "payment_intent": "pi_cs_test_1", "status": "lost"}}})
    db.expire_all()
    pay = db.get(Payment, pay.id)
    assert pay.status == "refunded" and pay.refunded_amount == Decimal("150.00")
    assert db.get(Invoice, env["invoice_id"]).status == "issued"
    db.close()


def test_admin_check_with_stripe(env, fake_stripe):
    """No webhook arrived and the client never came back: an admin reads the payment from Stripe."""
    client, admin = as_(env, "client"), as_(env, "admin")
    start(client, env["invoice_id"])
    fake_stripe.state["cs_test_1"] = "paid"
    db = env["Session"]()
    pay = db.query(Payment).one()
    assert "Check with Stripe" in admin.get(f"/admin/payments/invoices/{env['invoice_id']}").text
    assert "saved=" in admin.post(f"/admin/payments/payments/{pay.id}/sync", follow_redirects=False).headers["location"]
    db.expire_all()
    assert db.get(Payment, pay.id).status == "succeeded" and db.get(Invoice, env["invoice_id"]).status == "paid"
    db.close()


def test_advance_payment_by_card(env, fake_stripe):
    """No open invoice: the client pays any amount, kept on the case until an invoice is issued."""
    db = env["Session"]()
    db.get(Invoice, env["invoice_id"]).status = "void"
    db.commit()
    client = as_(env, "client")
    assert start(client, "", pay_amount="75").status_code == 303
    fake_stripe.state["cs_test_1"] = "paid"
    client.get("/client/payments/stripe/return?session_id=cs_test_1", follow_redirects=False)
    pay = db.query(Payment).one()
    assert pay.status == "succeeded" and pay.invoice_id is None and pay.amount == Decimal("75.00")
    db.close()


def test_verify_event_signature():
    from app.platform.services import stripe_api
    settings_secret = settings.STRIPE_WEBHOOK_SECRET
    try:
        settings.STRIPE_WEBHOOK_SECRET = WHSEC
        body, t = b'{"id": "evt_1"}', 1_700_000_000
        sig = hmac.new(WHSEC.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
        assert stripe_api.verify_event(body, f"t={t},v1=bad,v1={sig}", now=t + 10)["id"] == "evt_1"  # any v1 may match
        with pytest.raises(stripe_api.StripeError):
            stripe_api.verify_event(body + b" ", f"t={t},v1={sig}", now=t)  # body changed
    finally:
        settings.STRIPE_WEBHOOK_SECRET = settings_secret


def test_stripe_call_sends_a_form_body(monkeypatch):
    """The request is built by httpx itself, so a body httpx can't encode fails here (live 500, Dec 2026: a list of
    pairs passed as data= made httpx 0.28 raise TypeError when starting Checkout)."""
    import httpx
    from urllib.parse import parse_qs
    from app.platform.services import stripe_api
    sent = {}

    def fake_request(method, url, **kw):
        auth = kw.pop("auth")
        kw.pop("timeout")
        req = httpx.Request(method, url, **kw)
        sent.update(method=method, url=str(req.url), body=req.read().decode(), headers=req.headers, auth=auth)
        return httpx.Response(200, json={"id": "cs_1", "url": "https://checkout.stripe.com/c/cs_1"}, request=req)

    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_x")
    monkeypatch.setattr(settings, "STRIPE_STATEMENT_DESCRIPTOR", "TAX FEE")
    monkeypatch.setattr(httpx, "request", fake_request)
    session_id, url = stripe_api.create_checkout_session(
        amount=Decimal("1.00"), description="CovrentTax invoice INV-1", payment_id="p1", payment_number="PAY-1",
        reference="INV-1", customer_email="a@example.com", success_url="https://x/ok?s={CHECKOUT_SESSION_ID}",
        cancel_url="https://x/cancel")
    assert (session_id, url) == ("cs_1", "https://checkout.stripe.com/c/cs_1")
    form = parse_qs(sent["body"])
    assert sent["headers"]["content-type"] == "application/x-www-form-urlencoded"
    assert sent["headers"]["idempotency-key"] == "checkout-PAY-1"
    assert form["line_items[0][price_data][unit_amount]"] == ["100"]
    assert form["payment_intent_data[metadata][payment_id]"] == ["p1"]
    assert form["payment_intent_data[statement_descriptor_suffix]"] == ["TAX FEE"]
    assert form["success_url"] == ["https://x/ok?s={CHECKOUT_SESSION_ID}"]

    stripe_api.get_checkout_session("cs_1")  # GET: the fields go in the query string, no body
    assert sent["method"] == "GET" and sent["body"] == ""
    assert "expand%5B0%5D=payment_intent.latest_charge.balance_transaction" in sent["url"]

    stripe_api.create_refund("pi_1", Decimal("1.00"), "refund-1")
    assert parse_qs(sent["body"]) == {"payment_intent": ["pi_1"], "amount": ["100"], "reason": ["requested_by_customer"]}


# ── Gateway events (Admin > Gateway events, Dec 2026) ──

def _events(env):
    from app.platform.models.billing import PaymentEvent
    db = env["Session"]()
    rows = {e.event_id: e for e in db.query(PaymentEvent).all()}
    db.close()
    return rows


def test_gateway_events_are_recorded_and_listed(env, fake_stripe):
    client, admin = as_(env, "client"), as_(env, "admin")
    start(client, env["invoice_id"])
    fake_stripe.state["cs_test_1"] = "paid"
    send_event({"id": "evt_ok", "type": "checkout.session.completed",
                "data": {"object": {"id": "cs_test_1", "amount_total": 15000, "currency": "usd"}}})
    send_event(completed("cs_unknown", "evt_other"))                       # signed, but no payment of ours
    send_event(completed("cs_test_1", "evt_bad"), secret="whsec_wrong")    # forged
    send_event({"id": "evt_dp", "type": "charge.dispute.created",
                "data": {"object": {"id": "dp_9", "payment_intent": "pi_cs_test_1", "amount": 15000, "currency": "usd",
                                    "status": "needs_response"}}})
    rows = _events(env)
    assert rows["evt_ok"].result == "applied" and rows["evt_ok"].amount == Decimal("150.00") and rows["evt_ok"].currency == "USD"
    assert rows["evt_other"].result == "ignored"
    assert rows["evt_dp"].result == "applied" and rows["evt_dp"].object_id == "dp_9"
    rejected = [e for e in rows.values() if e.result == "rejected"]
    assert len(rejected) == 1 and rejected[0].event_type == "" and "evt_bad" not in rows  # nothing read from it

    page = admin.get("/admin/payments/events").text  # opens on Action needed
    assert "Gateway events" in page and "3 events need action" in page
    assert ">Dispute<" in page and "Respond in Stripe" in page and "https://dashboard.stripe.com/test/disputes/dp_9" in page
    assert ">Blocked<" in page and ">Unknown payment<" in page and "Reply with proof" in page
    assert page.count("Take action</summary>") == 3  # the applied checkout isn't listed here, only under Done
    done = admin.get("/admin/payments/events?view=done").text
    assert ">Paid<" in done and ">Card<" in done and "$150.00" in done and "INV-" in done
    assert "Take action</summary>" not in done and "Re-check" not in done  # nothing to do on these rows
    assert ">Dispute<" not in done and ">Blocked<" not in done
    everything = admin.get("/admin/payments/events?view=all").text
    assert ">Paid<" in everything and ">Dispute<" in everything and ">Blocked<" in everything
    assert "/webhooks/" not in page + done + everything  # no endpoints on screens

    dp = rows["evt_dp"]
    r = admin.post(f"/admin/payments/events/{dp.id}/handled", data={"note": ""}, follow_redirects=False)
    assert "error=" in r.headers["location"]  # a note is required
    r = admin.post(f"/admin/payments/events/{dp.id}/handled", data={"note": "Sent evidence in Stripe."}, follow_redirects=False)
    assert "saved=" in r.headers["location"]
    assert _events(env)["evt_dp"].handled_note == "Sent evidence in Stripe."
    page = admin.get("/admin/payments/events").text
    assert "2 events need action" in page and "Respond in Stripe" not in page
    assert "Sent evidence in Stripe." in admin.get("/admin/payments/events?view=handled").text
    assert admin.get("/admin/payments/events?view=nonsense&gateway=paypal").status_code == 200
    # the sidebar has it, below Payments
    nav = admin.get("/admin/payments").text
    assert nav.index('href="/admin/payments">') < nav.index('href="/admin/payments/events"')
    # clients can't see it
    assert as_(env, "client").get("/admin/payments/events", follow_redirects=False).status_code in (302, 303, 401, 403)


def test_failed_event_is_applied_on_retry(env, fake_stripe, monkeypatch):
    """We couldn't apply it (Stripe unreachable): 500, kept as Failed; Stripe's retry applies it and updates that row."""
    from app.platform.services import payments as client_payments
    client = as_(env, "client")
    start(client, env["invoice_id"])
    fake_stripe.state["cs_test_1"] = "paid"
    real = client_payments.stripe_api.get_checkout_session

    def down(sid):
        raise RuntimeError("Stripe unreachable\n[parameters: ('client@x.test',)]")

    monkeypatch.setattr(client_payments.stripe_api, "get_checkout_session", down)
    assert send_event(completed("cs_test_1", "evt_f")).status_code == 500
    row = _events(env)["evt_f"]
    assert row.result == "failed" and row.error == "RuntimeError: Stripe unreachable"  # no query values kept
    page = as_(env, "admin").get("/admin/payments/events").text
    assert "Couldn&#39;t update" in page and "tries again on its own" in page

    monkeypatch.setattr(client_payments.stripe_api, "get_checkout_session", real)
    assert send_event(completed("cs_test_1", "evt_f")).json()["result"] == "applied"  # not "duplicate"
    rows = _events(env)
    assert len(rows) == 1 and rows["evt_f"].result == "applied" and rows["evt_f"].error is None
    assert send_event(completed("cs_test_1", "evt_f")).json()["result"] == "duplicate"
    db = env["Session"]()
    assert db.get(Invoice, env["invoice_id"]).status == "paid"
    db.close()


def test_recheck_from_gateway_events(env, fake_stripe):
    client, admin = as_(env, "client"), as_(env, "admin")
    start(client, env["invoice_id"])
    fake_stripe.state["cs_test_1"] = "paid"
    db = env["Session"]()
    pay = db.query(Payment).one()
    db.close()
    r = admin.post(f"/admin/payments/payments/{pay.id}/sync", data={"back": "events"}, follow_redirects=False)
    assert r.headers["location"].startswith("/admin/payments/events?saved=")


def test_rejected_requests_are_capped_and_old_events_pruned(env, fake_stripe):
    from datetime import datetime, timedelta, timezone
    from app.platform.models.billing import PaymentEvent
    from app.platform.services import gateway_events
    for _ in range(gateway_events.REJECTED_PER_HOUR + 5):
        send_event(completed("cs_x"), secret="whsec_wrong")
    assert sum(e.result == "rejected" for e in _events(env).values()) == gateway_events.REJECTED_PER_HOUR

    db = env["Session"]()
    old = datetime.now(timezone.utc) - timedelta(days=gateway_events.KEEP_DAYS + 1)
    db.add_all([PaymentEvent(gateway="stripe", event_id="old_ok", event_type="charge.refunded", received_at=old),
                PaymentEvent(gateway="stripe", event_id="old_dispute", event_type="charge.dispute.created", received_at=old),
                PaymentEvent(gateway="stripe", event_id="old_handled", event_type="charge.dispute.created", received_at=old,
                             handled_at=old)])
    db.commit()
    assert gateway_events.prune(db) == 2
    db.close()
    rows = _events(env)
    assert "old_dispute" in rows and "old_ok" not in rows and "old_handled" not in rows  # unhandled dispute kept


def test_razorpay_event_details():
    from app.platform.services import gateway_events
    event = {"payload": {"payment": {"entity": {"id": "pay_1", "amount": 1250000, "currency": "INR"}}}}
    assert gateway_events.details("razorpay", "payment.captured", event) == (Decimal("12500.00"), "INR", "pay_1")
    dispute = {"payload": {"payment": {"entity": {"id": "pay_1", "amount": 1250000}},
                           "dispute": {"entity": {"id": "disp_1", "amount": 500000, "currency": "INR"}}}}
    assert gateway_events.details("razorpay", "payment.dispute.created", dispute) == (Decimal("5000.00"), "INR", "disp_1")
    assert gateway_events.label("payment.dispute.created") == "Dispute opened"


def test_backfill_from_stripe_event_list(env, fake_stripe, monkeypatch, capsys):
    """backfill_gateway_events.py: fills the amount on rows from before Gateway events, adds events the webhook missed
    (applied like the webhook, with Stripe's own time), and saves nothing on a dry run."""
    import backfill_gateway_events as backfill
    from app.platform.models.billing import PaymentEvent
    from app.platform.services import stripe_api
    client = as_(env, "client")
    start(client, env["invoice_id"])
    fake_stripe.state["cs_test_1"] = "paid"
    db = env["Session"]()
    db.add(PaymentEvent(gateway="stripe", event_id="evt_old", event_type="checkout.session.completed"))  # pre-Dec 26 row
    db.commit()
    db.close()
    events = [  # Stripe lists newest first
        {"id": "evt_missed", "type": "checkout.session.async_payment_succeeded", "created": 1_766_700_000,
         "data": {"object": {"id": "cs_test_1", "amount_total": 15000, "currency": "usd"}}},
        {"id": "evt_old", "type": "checkout.session.completed", "created": 1_766_600_000,
         "data": {"object": {"id": "cs_test_1", "amount_total": 15000, "currency": "usd"}}},
    ]
    calls = []

    def fake_call(method, path, data=None, idempotency_key=None):
        calls.append((path, data))
        return {"data": events, "has_more": False}

    monkeypatch.setattr(stripe_api, "_call", fake_call)
    monkeypatch.setattr(backfill, "SessionLocal", env["Session"])
    assert backfill.main(write=False) == 0
    assert "1 to add, 1 to fill in" in capsys.readouterr().out
    assert set(_events(env)) == {"evt_old"} and _events(env)["evt_old"].amount is None  # dry run saved nothing
    assert calls[0][0] == "/events" and "charge.dispute.created" in calls[0][1]["types"]

    assert backfill.main(write=True) == 0
    rows = _events(env)
    assert rows["evt_old"].amount == Decimal("150.00") and rows["evt_old"].object_id == "cs_test_1"
    assert rows["evt_missed"].result == "applied"
    assert rows["evt_missed"].received_at.replace(tzinfo=None) == datetime.fromtimestamp(1_766_700_000, timezone.utc).replace(tzinfo=None)
    db = env["Session"]()
    assert db.get(Invoice, env["invoice_id"]).status == "paid"  # the missed webhook's payment is recorded
    db.close()
    assert backfill.main(write=True) == 0
    assert "0 to add, 0 to fill in, 2 already complete" in capsys.readouterr().out.splitlines()[-1]


def test_pay_in_inr_is_hidden_until_switched_on(env, monkeypatch):
    """Client feedback, Dec 2026: only Pay in USD shows for now; PAY_IN_INR_ON=true brings Pay in INR back."""
    monkeypatch.setattr(settings, "PAY_IN_INR_ON", False)
    page = as_(env, "client").get("/client/make-payment").text
    assert "<strong>Pay in USD</strong>" in page and "<strong>Pay in INR</strong>" not in page
    assert 'data-pay-panel="inr"' not in page and 'value="inr"' not in page
    monkeypatch.setattr(settings, "PAY_IN_INR_ON", True)
    assert "<strong>Pay in INR</strong>" in as_(env, "client").get("/client/make-payment").text



def test_exact_payment_method_text():
    """Client feedback (Dec 31 2026): the receipt card says exactly how it was paid, not "Card / Apple Pay / Google Pay"."""
    from app.platform.services.payments import razorpay_method_detail, stripe_method_detail
    card = lambda **c: {"payment_method_details": {"type": "card", "card": c}}
    assert stripe_method_detail(card(brand="visa", last4="4242")) == "Visa •••• 4242"
    assert stripe_method_detail(card(brand="mastercard", last4="5555", wallet={"type": "google_pay"})) == "Google Pay (Mastercard •••• 5555)"
    assert stripe_method_detail({"payment_method_details": {"type": "us_bank_account", "us_bank_account": {"last4": "6789"}}}) == "US bank account •••• 6789"
    assert stripe_method_detail({}) is None
    assert razorpay_method_detail({"method": "upi", "vpa": "priya@okhdfc"}) == "UPI · priya@okhdfc"
    assert razorpay_method_detail({"method": "card", "card": {"network": "RuPay", "last4": "1234"}}) == "RuPay •••• 1234"
    assert razorpay_method_detail({"method": "netbanking", "bank": "HDFC"}) == "Net banking · HDFC"
    assert razorpay_method_detail({"method": "wallet", "wallet": "paytm"}) == "Wallet · Paytm"


def test_backfill_fills_method_for_earlier_stripe_payments(env, fake_stripe, monkeypatch):
    """backfill_payment_method_detail.py: Stripe payments made before Dec 31 2026 get their exact method too."""
    import backfill_payment_method_detail as backfill
    client = as_(env, "client")
    start(client, env["invoice_id"])
    fake_stripe.state["cs_test_1"] = "paid"
    client.get("/client/payments/stripe/return?session_id=cs_test_1", follow_redirects=False)
    db = env["Session"]()
    pay = db.query(Payment).filter(Payment.gateway_payment_id == "cs_test_1").one()
    pay.method_detail = None  # as if paid before the column existed
    db.commit()
    monkeypatch.setattr(backfill, "SessionLocal", env["Session"])
    assert backfill.main(write=False) == 0
    db.expire_all()
    assert db.get(Payment, pay.id).method_detail is None  # dry run changes nothing
    assert backfill.main(write=True) == 0
    db.expire_all()
    assert db.get(Payment, pay.id).method_detail == "Apple Pay (Visa •••• 4242)"
    db.close()


def test_new_invoice_form_starts_from_the_tax_summary_fees(env):
    """Jan 2027: opened from a case, the admin's new invoice has the staff's Tax Summary fees (qty and price)."""
    from app.platform.services import tax_summary
    db = env["Session"]()
    svc = db.query(Service).one()
    svc_id, svc_name = svc.id, svc.name
    filing = db.get(TaxFiling, env["filing_id"])
    tax_summary.save(db, filing, {"rows": [{"label": "Federal", "before": "0", "after": "10"}],
                                  "fees": [{"service_id": svc_id, "name": svc_name, "quantity": 2, "unit_price": "19.00"}]}, None)
    db.close()
    svc = type("S", (), {"id": svc_id})
    admin = as_(env, "admin")
    page = admin.get(f"/admin/payments/invoices/new?case_id={env['filing_id']}").text
    assert f'name="qty_{svc.id}" type="number" min="0" max="100" value="2"' in page
    assert f'name="price_{svc.id}" inputmode="decimal" value="19.00"' in page and "Filled in from the fees staff ticked" in page
    # without a case it is the list price and 0
    page = admin.get("/admin/payments/invoices/new").text
    assert f'name="price_{svc.id}" inputmode="decimal" value="150.00"' in page and "Filled in from" not in page
