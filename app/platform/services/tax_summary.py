"""Estimated Tax Summary (client feedback, Nov 2026).

Any staff member on the case (not HR) enters, for the case's tax year, the refund / (amount due) before and after tax
planning for each return (Federal, each state, …: as many rows as needed, Jan 2027). The client sees them on Tax Summary:

    Refund/(Due)   Before planning   After planning   Benefits
    Federal                ($184)          $4,598       $4,782
    Total                  ($184)          $4,598       $4,782

Benefits = after - before, so a due of $184 that becomes a refund of $4,598 is a benefit of $4,782. Amounts are
in USD; a due is a negative number (typed as -184 or (184)). Next to the table, "Fee details": the fees staff tick on
the same form (services from Admin > Services with quantity and a price per unit, Jan 2027), which also pre-fill the
admin's new invoice. Saved as the case's "tax_summary" intake section (encrypted like the other sections).
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.modules.staff.models.staff import StaffRole
from app.platform.models.billing import CaseService, Service
from app.platform.models.tax_filing import TaxFiling
from app.platform.services import intake

SECTION = "tax_summary"
MAX_ROWS = 30  # a typo guard, not a business rule (was Federal + 6 states)
MAX_QTY = 99
CENT = Decimal("0.01")
_LIMIT = Decimal("100000000")  # $100M either way: a typo guard, not a business rule


def can_edit(staff) -> bool:
    """Any staff member (client feedback, Jan 2027; was Preparer, Reviewer or Manager). HR has no case access."""
    return bool(staff) and staff.role != StaffRole.HR


def _amount(raw: str, label: str, column: str) -> tuple[Decimal | None, str | None]:
    text = str(raw or "").replace(",", "").replace("$", "").strip()
    if not text:
        return None, f"Enter the {column} amount for {label} (use 0 if there is none)."
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1].strip()
    try:
        value = Decimal(text).quantize(CENT)
    except InvalidOperation:
        return None, f"The {column} amount for {label} isn't a number."
    value = -value if negative else value
    if abs(value) >= _LIMIT:
        return None, f"The {column} amount for {label} is too large."
    return value, None


def _rows_from_form(form) -> tuple[list, str | None]:
    """Refund/(Due) rows: a name, Before and After planning. Fully blank rows are skipped."""
    labels, befores, afters = form.getlist("label[]"), form.getlist("before[]"), form.getlist("after[]")
    rows = []
    for label, before, after in zip(labels, befores, afters):
        label = " ".join(str(label or "").split())[:40]
        if not label and not str(before).strip() and not str(after).strip():
            continue
        if not label:
            return [], "Give each row a name, e.g. Federal or California."
        b, err = _amount(before, label, "before planning")
        if err:
            return [], err
        a, err = _amount(after, label, "after planning")
        if err:
            return [], err
        rows.append({"label": label, "before": str(b), "after": str(a)})
    if not rows:
        return [], "Click Add and enter at least one row, e.g. Federal."
    if len(rows) > MAX_ROWS:
        return [], f"Add up to {MAX_ROWS} rows."
    return rows, None


def _fees_from_form(db: Session, form) -> tuple[list, str | None]:
    """Ticked fees: fee_on_<service id>, with fee_qty_<id> and fee_price_<id> (price per unit, USD)."""
    fees = []
    for svc in active_services(db):
        if not form.get(f"fee_on_{svc.id}"):
            continue
        qty = str(form.get(f"fee_qty_{svc.id}") or "").strip()
        if not qty.isdigit() or not 1 <= int(qty) <= MAX_QTY:
            return [], f"{svc.name}: the quantity must be a whole number from 1 to {MAX_QTY}."
        raw = str(form.get(f"fee_price_{svc.id}") or "").replace(",", "").replace("$", "").strip()
        if not raw:
            return [], f"{svc.name}: enter the price for 1 unit."
        try:
            price = Decimal(raw).quantize(CENT)
        except InvalidOperation:
            return [], f"{svc.name}: the price isn't a number."
        if price < 0 or price >= _LIMIT:
            return [], f"{svc.name}: enter a price of 0 or more."
        fees.append({"service_id": svc.id, "name": svc.name, "quantity": int(qty), "unit_price": str(price)})
    return fees, None


def from_form(form, db: Session | None = None) -> tuple[dict, str | None]:
    """What the staff form sent: the Refund/(Due) rows (Add, then Add More) and the ticked fees."""
    rows, err = _rows_from_form(form)
    if err:
        return {}, err
    fees, err = _fees_from_form(db, form) if db is not None else ([], None)
    if err:
        return {}, err
    note = " ".join(str(form.get("note") or "").split())[:300]
    return {"rows": rows, "fees": fees, "note": note}, None


def save(db: Session, filing: TaxFiling, data: dict, account_id: str) -> None:
    intake.save_section(db, filing, SECTION, data, account_id, submitted=True)


def _data(db: Session, filing: TaxFiling | None) -> dict:
    row = intake.section(db, filing, SECTION) if filing else None
    return (row.data or {}) if row else {}


def view(db: Session, filing: TaxFiling | None) -> dict | None:
    """Rows with Decimal amounts and benefits, the totals, and when it was last updated; None if not entered yet."""
    row = intake.section(db, filing, SECTION)
    if not row or not (row.data or {}).get("rows"):
        return None
    rows = []
    for r in row.data["rows"]:
        before, after = Decimal(r["before"]), Decimal(r["after"])
        rows.append({"label": r["label"], "before": before, "after": after, "benefit": after - before})
    total = {key: sum((r[key] for r in rows), Decimal("0")) for key in ("before", "after", "benefit")}
    return {"rows": rows, "total": total, "note": row.data.get("note", ""), "updated_at": row.updated_at,
            "raw": row.data["rows"]}


def active_services(db: Session) -> list[Service]:
    # In the order admin added them (Federal, State, 6013(g)/(h), …), as in the client's list (Jan 2027)
    return db.query(Service).filter(Service.is_active.is_(True)).order_by(Service.created_at, Service.name).all()


def _saved_fees(db: Session, filing: TaxFiling | None) -> list | None:
    """The fees staff ticked, or None when the summary was saved before fees were on it (Jan 2027)."""
    data = _data(db, filing)
    return data.get("fees") if "fees" in data else None


def fee_form(db: Session, filing: TaxFiling | None) -> list[dict]:
    """Every active service for the staff form: ticked or not, with the saved quantity / price or the list price."""
    saved = {f["service_id"]: f for f in (_saved_fees(db, filing) or [])}
    out = []
    for svc in active_services(db):
        f = saved.get(svc.id)
        out.append({"id": svc.id, "name": svc.name, "on": bool(f), "quantity": f["quantity"] if f else 1,
                    "unit_price": Decimal(f["unit_price"]) if f else Decimal(svc.base_price)})
    return out


def fee_details(db: Session, filing: TaxFiling | None) -> dict:
    """Fee details next to the summary: the fees staff ticked; for a summary saved before that (or none yet), the
    services on the case's invoices."""
    if not filing:
        return {"lines": [], "total": Decimal("0")}
    saved = _saved_fees(db, filing)
    if saved is not None:
        lines = [{"name": f["name"], "quantity": f["quantity"], "unit_price": Decimal(f["unit_price"]),
                  "total": (Decimal(f["unit_price"]) * f["quantity"]).quantize(CENT)} for f in saved]
    else:
        rows = db.query(CaseService).filter(CaseService.case_id == filing.id).order_by(CaseService.created_at).all()
        lines = [{"name": line.service.name if line.service else "Service", "quantity": line.quantity,
                  "unit_price": line.unit_price, "total": line.total_amount} for line in rows]
    return {"lines": lines, "total": sum((line["total"] for line in lines), Decimal("0"))}


def invoice_prefill(db: Session, filing: TaxFiling | None) -> dict[str, dict]:
    """{service id: {"quantity", "unit_price"}} from the staff's fees, to start the admin's new invoice with."""
    return {f["service_id"]: {"quantity": f["quantity"], "unit_price": Decimal(f["unit_price"])}
            for f in (_saved_fees(db, filing) or [])}
