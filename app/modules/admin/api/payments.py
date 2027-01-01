"""Admin Payments: invoice list and totals, new invoice, invoice detail, issue / void, record a payment,
verify client UPI / bank transfers, refund or re-check online payments (Stripe: USD, Razorpay: INR)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.platform.services import app_notices, email_service
from app.core.config import settings
from app.core.database import get_db
from app.core.files import send_file
from app.core.deps import AdminAccount
from app.core.templates import templates
from app.modules.admin.services import billing
from app.modules.admin.services.profile_service import current_admin
from app.platform.models.billing import Invoice, Payment, PaymentEvent
from app.platform.models.tax_filing import TaxFiling
from app.platform.services import access_log, gateway_events, payments as client_payments, tax_summary

router = APIRouter(prefix="/admin/payments", tags=["admin"])

FILTERS = [("", "All"), ("awaiting", "Awaiting verification"), ("draft", "Draft"), ("issued", "Issued"), ("partially_paid", "Partly paid"),
           ("overdue", "Overdue"), ("paid", "Paid"), ("void", "Void")]


def _ctx(request: Request, account, db: Session, **extra) -> dict:
    return {"request": request, "account": account, "admin": current_admin(db, account), "app_name": settings.APP_NAME,
            "active_nav": "payments", **extra}


def _to_invoice(invoice_id: str | None, err: str | None, saved: str) -> RedirectResponse:
    """Back to the invoice page, or to Payments for an advance payment (no invoice yet)."""
    page = f"/admin/payments/invoices/{invoice_id}" if invoice_id else "/admin/payments"
    return RedirectResponse(f"{page}?{urlencode({'error': err} if err else {'saved': saved})}", status_code=303)


def _invoice_or_404(db: Session, invoice_id: str) -> Invoice:
    inv = db.get(Invoice, invoice_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found.")
    return inv


@router.get("", response_class=HTMLResponse, name="admin_payments")
def payments_home(request: Request, account: AdminAccount, db: Session = Depends(get_db), status: str = "", q: str = "",
                  period: str = "", saved: str = "", error: str = ""):
    # Only the current year's months / quarters / year (billing.period_options); anything else shows all invoices
    period_options = billing.period_options()
    period = period if any(period == value for _, opts in period_options for value, _ in opts) else ""
    invoices = billing.list_invoices(db, status, q, period=period)
    totals = {"total": sum((r["invoice"].total_amount for r in invoices if r["invoice"].status != "void"), Decimal("0")),
              "paid": sum((r["paid"] for r in invoices), Decimal("0")),
              "balance": sum((r["balance"] for r in invoices), Decimal("0"))}
    return templates.TemplateResponse(request, "admin/payments/index.html", _ctx(
        request, account, db, summary=billing.summary(db), invoices=invoices, totals=totals,
        pending=client_payments.pending_payments(db),
        filters=FILTERS, status=status, q=q, period=period, period_label=billing.period_label(period),
        period_options=period_options, saved=saved, error=error))


@router.get("/invoices/new", response_class=HTMLResponse, name="admin_invoice_new")
def invoice_new(request: Request, account: AdminAccount, db: Session = Depends(get_db), case_id: str = "", error: str = ""):
    today = datetime.now(timezone.utc).date()
    # Start from the fees staff ticked on the case's Tax Summary (Jan 2027); the admin can still change them
    filing = db.get(TaxFiling, case_id) if case_id else None
    prefill = tax_summary.invoice_prefill(db, filing) if filing else {}
    form = {**{f"qty_{sid}": str(v["quantity"]) for sid, v in prefill.items()},
            **{f"price_{sid}": f"{v['unit_price']:.2f}" for sid, v in prefill.items()}}
    return templates.TemplateResponse(request, "admin/payments/new.html", _ctx(
        request, account, db, **billing.form_options(db), case_id=case_id, error=error, from_summary=bool(prefill),
        today=today.isoformat(), due=(today + timedelta(days=14)).isoformat(), form=form))


@router.post("/invoices")
async def invoice_create(request: Request, account: AdminAccount, db: Session = Depends(get_db)):
    form = await request.form()
    quantities = {k[4:]: str(v) for k, v in form.items() if k.startswith("qty_")}
    prices = {k[6:]: str(v) for k, v in form.items() if k.startswith("price_")}
    inv, err = billing.create_invoice(db, account.id, str(form.get("case_id", "")), quantities, str(form.get("discount", "")),
                                      str(form.get("tax", "")), str(form.get("invoice_date", "")), str(form.get("due_date", "")),
                                      prices)
    if err:
        # show the form again with what was entered
        return templates.TemplateResponse(request, "admin/payments/new.html", _ctx(
            request, account, db, **billing.form_options(db), case_id=str(form.get("case_id", "")), error=err,
            today=str(form.get("invoice_date", "")), due=str(form.get("due_date", "")), form=dict(form)), status_code=422)
    return _to_invoice(inv.id, None, "Invoice created as a draft.")


@router.get("/invoices/{invoice_id}", response_class=HTMLResponse, name="admin_invoice")
def invoice_view(invoice_id: str, request: Request, account: AdminAccount, db: Session = Depends(get_db),
                 saved: str = "", error: str = ""):
    detail = billing.invoice_detail(db, invoice_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Invoice not found.")
    return templates.TemplateResponse(request, "admin/payments/invoice.html", _ctx(
        request, account, db, **detail, methods=billing.METHODS, method_labels=billing.METHOD_LABELS,
        today=datetime.now(timezone.utc).date().isoformat(), saved=saved, error=error))


@router.post("/invoices/{invoice_id}/issue")
def invoice_issue(request: Request, invoice_id: str, account: AdminAccount, db: Session = Depends(get_db)):
    inv = _invoice_or_404(db, invoice_id)
    err = billing.issue_invoice(db, account.id, inv)
    if not err:  # tell the client a payment is due (WF-06)
        app_notices.invoice_issued(db, email_service.public_url(request, ""), inv, inv.total_amount - billing.paid_amount(db, inv.id))
    return _to_invoice(inv.id, err, "Invoice issued. The client has been emailed." if not err else "Invoice issued.")


@router.post("/invoices/{invoice_id}/void")
def invoice_void(invoice_id: str, account: AdminAccount, db: Session = Depends(get_db)):
    inv = _invoice_or_404(db, invoice_id)
    return _to_invoice(inv.id, billing.void_invoice(db, account.id, inv), "Invoice voided.")


@router.post("/invoices/{invoice_id}/payments")
def invoice_payment(invoice_id: str, account: AdminAccount, db: Session = Depends(get_db),
                    amount: str = Form(""), payment_method: str = Form(""), transaction_reference: str = Form(""),
                    paid_on: str = Form("")):
    inv = _invoice_or_404(db, invoice_id)
    err = billing.record_payment(db, account.id, inv, amount, payment_method, transaction_reference, paid_on)
    return _to_invoice(inv.id, err, "Payment recorded.")


# ── Payments submitted by clients (UPI / bank transfer) ──────────────────────

def _payment_or_404(db: Session, payment_id: str) -> Payment:
    pay = db.get(Payment, payment_id)
    if not pay:
        raise HTTPException(status_code=404, detail="Payment not found.")
    return pay


@router.post("/payments/{payment_id}/verify")
def payment_verify(payment_id: str, account: AdminAccount, db: Session = Depends(get_db)):
    pay = _payment_or_404(db, payment_id)
    return _to_invoice(pay.invoice_id, client_payments.verify(db, account.id, pay), "Payment verified.")


@router.post("/payments/{payment_id}/reject")
def payment_reject(payment_id: str, account: AdminAccount, db: Session = Depends(get_db), reason: str = Form("")):
    pay = _payment_or_404(db, payment_id)
    return _to_invoice(pay.invoice_id, client_payments.reject(db, account.id, pay, reason), "Payment rejected; the client can see why.")


# ── Online payments (Stripe: Pay in USD, Razorpay: Pay in INR) ────────────────

@router.post("/payments/{payment_id}/refund")
def payment_refund(payment_id: str, account: AdminAccount, db: Session = Depends(get_db), amount: str = Form("")):
    """Refund all or part of an online payment (amount in USD, always typed) back to how the client paid."""
    pay = _payment_or_404(db, payment_id)
    return _to_invoice(pay.invoice_id, client_payments.refund(db, account.id, pay, amount),
                       "Refund sent. It reaches the client's card or bank in 5-10 business days.")


@router.post("/payments/{payment_id}/sync")
def payment_sync(payment_id: str, account: AdminAccount, db: Session = Depends(get_db), back: str = Form("")):
    """Read the payment back from Stripe or Razorpay (for when a webhook was missed)."""
    pay = _payment_or_404(db, payment_id)
    err = client_payments.sync_gateway(db, pay)
    saved = f"Checked with {pay.gateway.title()}: {pay.status.replace('_', ' ')}." if not err else ""
    if back == "events":  # the Re-check button on Gateway events
        return RedirectResponse(f"/admin/payments/events?{urlencode({'error': err} if err else {'saved': saved})}", status_code=303)
    return _to_invoice(pay.invoice_id, err, saved)


# ── Gateway events (Dec 2026): every webhook Stripe / Razorpay sent, and what needs an admin ──

@router.get("/events", response_class=HTMLResponse, name="admin_gateway_events")
def gateway_events_page(request: Request, account: AdminAccount, db: Session = Depends(get_db), view: str = "attention",
                        gateway: str = "", saved: str = "", error: str = ""):
    view = view if view in {key for key, _ in gateway_events.VIEWS} else "attention"
    gateway = gateway if gateway in gateway_events.GATEWAYS else ""
    return templates.TemplateResponse(request, "admin/payments/events.html", {
        **_ctx(request, account, db), "active_nav": "gateway_events",
        "events": gateway_events.list_events(db, view, gateway), "attention": gateway_events.attention_count(db),
        "views": gateway_events.VIEWS, "view": view, "gateways": gateway_events.GATEWAYS, "gateway": gateway,
        "keep_days": gateway_events.KEEP_DAYS, "saved": saved, "error": error})


@router.post("/events/{event_id}/handled")
def gateway_event_handled(event_id: str, account: AdminAccount, db: Session = Depends(get_db), note: str = Form("")):
    ev = db.get(PaymentEvent, event_id)
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found.")
    err = gateway_events.mark_handled(db, account.id, ev, note)
    return RedirectResponse(f"/admin/payments/events?{urlencode({'error': err} if err else {'saved': 'Marked as handled.'})}",
                            status_code=303)


@router.get("/payments/{payment_id}/proof", name="admin_payment_proof")
def payment_proof(payment_id: str, request: Request, account: AdminAccount, db: Session = Depends(get_db)):
    pay = _payment_or_404(db, payment_id)
    if not pay.proof_path:
        raise HTTPException(status_code=404, detail="No proof was attached.")
    access_log.record(db, request, account.id, "payment_proof_viewed", "payment", pay.id)
    return send_file(pay.proof_path, pay.proof_filename, pay.proof_mime, inline=True)
