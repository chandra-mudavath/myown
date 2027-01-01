"""Tax Summary redesign (client feedback, Jan 2027): any staff on the case edits it; rows with Add once, then Add More
(no limit); fees ticked from Admin > Services with quantity and price per unit; the client sees "Tax Year: …" with
the table and a numbered Fee Details list; the admin's new invoice starts from the staff's fees."""
from __future__ import annotations

import re
from decimal import Decimal

from app.modules.staff.models.staff import Staff, StaffRole
from app.platform.models.billing import Service
from app.platform.models.case_workflow import CaseAssignment
from app.platform.models.lookups import StaffRoleLookup
from app.platform.models.tax_filing import TaxFiling
from app.platform.services import tax_summary

from tests.test_bank_dependents_lists import ACCOUNT
from tests.test_client_forms import as_, env  # noqa: F401


def _case(env, role=StaffRole.INITIATOR) -> tuple[str, dict]:
    """The client's case with the staff member (an Initiator by default) on its team, and two fee services."""
    as_(env, "client").post("/client/bank-details", data=ACCOUNT)
    db = env["Session"]()
    filing = db.query(TaxFiling).one()
    staff = db.query(Staff).one()
    staff.role = role
    db.add(StaffRoleLookup(id=1, code="INITIATOR", name="Initiator", sort_order=1))
    db.add(CaseAssignment(case_id=filing.id, staff_id=staff.id, role_id=1, status="active"))
    fed = Service(service_code="FED", name="Federal Tax Return Preparation and Filing Charges", base_price=Decimal("19"))
    elect = Service(service_code="6013", name="6013(g) or 6013(h) Election", base_price=Decimal("49"))
    from datetime import datetime, timedelta, timezone
    fed.created_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.add_all([fed, elect])
    db.commit()
    out = (filing.id, {"fed": fed.id, "elect": elect.id})
    db.close()
    return out


def _part(page: str, part_id: str) -> str:
    return page.split(f'id="{part_id}"')[1].split("</section>")[0]


def test_any_staff_on_the_case_can_add_rows_and_fees(env):
    case_id, svc = _case(env)
    staff = as_(env, "staff")
    form = _part(staff.get(f"/staff/cases/{case_id}").text, "sec-tax-summary")
    # one-time Add, the rows hidden until then; each row has Add More; every service is offered with its list price
    assert "data-sum-add" in form and "data-sum-rows hidden" in form and "Add More" in form
    assert "Federal Tax Return Preparation and Filing Charges" in form and 'value="19.00"' in form and 'value="49.00"' in form
    r = staff.post(f"/staff/cases/{case_id}/tax-summary", data={
        "label[]": ["Federal", "California", "New Jersey", "New York", "Texas", "Ohio", "Utah", "Iowa"],  # more than 6 states
        "before[]": ["-184", "-50", "0", "0", "0", "0", "0", "0"], "after[]": ["4598", "120", "0", "0", "0", "0", "0", "0"],
        f"fee_on_{svc['fed']}": "1", f"fee_qty_{svc['fed']}": "1", f"fee_price_{svc['fed']}": "19",
        f"fee_on_{svc['elect']}": "1", f"fee_qty_{svc['elect']}": "2", f"fee_price_{svc['elect']}": "45.50",
    }, follow_redirects=False)
    assert "summary_saved=" in r.headers["location"]
    db = env["Session"]()
    view = tax_summary.view(db, db.get(TaxFiling, case_id))
    fees = tax_summary.fee_details(db, db.get(TaxFiling, case_id))
    db.close()
    assert len(view["rows"]) == 8 and view["rows"][0]["benefit"] == Decimal("4782.00")
    # in the order the services were added (Federal first), not A-Z
    assert [(f["name"], f["quantity"], f["total"]) for f in fees["lines"]] == [
        ("Federal Tax Return Preparation and Filing Charges", 1, Decimal("19.00")), ("6013(g) or 6013(h) Election", 2, Decimal("91.00"))]
    assert fees["total"] == Decimal("110.00")
    # saved rows open straight in the form (no Add button) with the ticked fees
    form = _part(staff.get(f"/staff/cases/{case_id}").text, "sec-tax-summary")
    assert "data-sum-add hidden" in form and 'value="California"' in form and 'value="45.50"' in form


def test_hr_cannot_and_mistakes_are_explained(env):
    case_id, svc = _case(env)
    staff = as_(env, "staff")
    post = lambda data: staff.post(f"/staff/cases/{case_id}/tax-summary", data=data, follow_redirects=False).headers["location"]
    assert "Click+Add" in post({})
    assert "Give+each+row+a+name" in post({"label[]": [""], "before[]": ["1"], "after[]": ["2"]})
    row = {"label[]": ["Federal"], "before[]": ["0"], "after[]": ["10"]}
    assert "enter+the+price" in post({**row, f"fee_on_{svc['fed']}": "1", f"fee_qty_{svc['fed']}": "1", f"fee_price_{svc['fed']}": ""})
    assert "quantity+must+be" in post({**row, f"fee_on_{svc['fed']}": "1", f"fee_qty_{svc['fed']}": "0", f"fee_price_{svc['fed']}": "19"})
    # an unticked fee is ignored, whatever its fields say
    assert "summary_saved=" in post({**row, f"fee_qty_{svc['fed']}": "abc"})
    db = env["Session"]()
    db.query(Staff).one().role = StaffRole.HR
    db.commit()
    db.close()
    assert staff.post(f"/staff/cases/{case_id}/tax-summary", data=row, follow_redirects=False).status_code in (403, 404)


def test_client_sees_tax_year_table_and_numbered_fee_details(env):
    case_id, svc = _case(env)
    as_(env, "staff").post(f"/staff/cases/{case_id}/tax-summary", data={
        "label[]": ["Federal"], "before[]": ["-184"], "after[]": ["4598"],
        f"fee_on_{svc['fed']}": "1", f"fee_qty_{svc['fed']}": "1", f"fee_price_{svc['fed']}": "19",
        f"fee_on_{svc['elect']}": "1", f"fee_qty_{svc['elect']}": "1", f"fee_price_{svc['elect']}": "49"})
    page = as_(env, "client").get("/client/tax-summary").text
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))
    assert "Tax Year: 2025" in text and "Tax Return Preparation and Filing Charges." in text
    assert "1. Federal Tax Return Preparation and Filing Charges $19" in text and "2. 6013(g) or 6013(h) Election $49" in text
    assert "Total $68" in text
    assert "Est. refund" in text and "Phone number" in text  # kept (Jan 2027)


def test_admin_invoice_starts_from_the_staff_fees(env):
    from app.modules.admin.services import billing
    case_id, svc = _case(env)
    as_(env, "staff").post(f"/staff/cases/{case_id}/tax-summary", data={
        "label[]": ["Federal"], "before[]": ["0"], "after[]": ["10"],
        f"fee_on_{svc['elect']}": "1", f"fee_qty_{svc['elect']}": "2", f"fee_price_{svc['elect']}": "45.50"})
    db = env["Session"]()
    assert tax_summary.invoice_prefill(db, db.get(TaxFiling, case_id)) == {svc["elect"]: {"quantity": 2, "unit_price": Decimal("45.50")}}
    # the staff's price goes on the invoice; a line without a price keeps the list price
    inv, err = billing.create_invoice(db, None, case_id, {svc["elect"]: "2", svc["fed"]: "1"}, "0", "0", "2027-01-01", "",
                                      {svc["elect"]: "45.50"})
    assert not err and inv.subtotal == Decimal("110.00")
    db.close()
