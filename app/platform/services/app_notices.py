"""Short emails from the app that aren't HR's: an issued invoice (to the client) and new case assignments
(to the staff member). Queued like every other email (platform/tasks/email_tasks.py) so a page never waits on SMTP.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import settings
from app.modules.client.models.client import Client
from app.modules.staff.models.staff import Staff
from app.platform.models.auth import AuthAccount
from app.platform.models.tax_filing import TaxFiling
from app.platform.tasks import email_tasks


def _money(v) -> str:
    return f"${Decimal(v or 0):,.2f}"


def invoice_issued(db: Session, base_url: str, inv, balance: Decimal) -> None:
    """The client's invoice is ready (WF-06): amount due, due date and a link to Make Payment."""
    client = db.get(Client, inv.client_id)
    account = db.get(AuthAccount, client.account_id) if client and client.account_id else None
    if not account or not account.is_active:
        return
    filing = db.get(TaxFiling, inv.case_id)
    year = f" for your {filing.tax_year} tax return" if filing else ""
    if balance <= 0:
        lines = [f"Invoice {inv.invoice_number}{year} ({_money(inv.total_amount)}) is ready. "
                 "Your advance payment covers it in full, so there is nothing to pay."]
    else:
        due = f" by {inv.due_date:%d %b %Y}" if inv.due_date else ""
        lines = [f"Invoice {inv.invoice_number}{year} is ready: {_money(balance)} to pay{due}.",
                 "You can pay in USD by card or in INR by UPI or bank transfer on the Make Payment page."]
    email_tasks.enqueue(email_tasks.send_notice, account.email, f"Your {settings.APP_NAME} invoice {inv.invoice_number} is ready",
                        lines, ["Open Make Payment", f"{base_url}/client/make-payment"],
                        f"Hi {client.first_name},", None)


def cases_assigned(db: Session, base_url: str, staff: Staff, case_ids: list[str], role_name: str | None = None) -> None:
    """A staff member was put on one or more cases (WF-08)."""
    if not staff or not case_ids:
        return
    account = db.get(AuthAccount, staff.account_id)
    if not account or not account.is_active:
        return
    filings = db.query(TaxFiling).filter(TaxFiling.id.in_(case_ids)).order_by(TaxFiling.case_number).all()
    if not filings:
        return
    role = f" as {role_name}" if role_name else ""
    rows = [f"{f.case_number} · {f.first_name} {f.last_name or ''}".strip() + f" · tax year {f.tax_year}" for f in filings]
    if len(filings) == 1:
        subject = f"{filings[0].case_number} was assigned to you"
        lines = [f"{rows[0]} was assigned to you{role}.", "It is now in My Cases."]
        link = ["Open the case", f"{base_url}/staff/cases/{filings[0].id}"]
    else:
        subject = f"{len(filings)} cases were assigned to you"
        lines = [f"These cases were assigned to you{role}:", "\n".join(rows), "They are now in My Cases."]
        link = ["Open My Cases", f"{base_url}/staff/cases/my"]
    email_tasks.enqueue(email_tasks.send_notice, account.email, subject, lines, link, f"Hi {staff.first_name},", None)
