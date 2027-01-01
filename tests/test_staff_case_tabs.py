"""Staff case page mirrors the client's own tabs (client feedback, Dec 2026): everything the client saved shows read-only,
numbers masked; the Estimated tax summary is read-only until a Preparer / Reviewer / Manager on the case presses Edit."""
from __future__ import annotations

from datetime import date

from app.modules.client.models.client import Client
from app.modules.staff.models.staff import Staff, StaffRole
from app.platform.models.tax_filing import TaxFiling
from app.platform.services import intake

from tests.test_client_forms import as_, env  # noqa: F401


def _start_case(env) -> str:
    """The client's first save opens the year's case."""
    as_(env, "client").post("/client/efile-authorization", files={"efile_file": ("8879.pdf", b"%PDF-1.4 signed", "application/pdf")}, data={"taxpayer_pin": "12345", "consent_efile": "on"})
    db = env["Session"]()
    try:
        return db.query(TaxFiling).one().id
    finally:
        db.close()


def _part(page: str, part_id: str) -> str:
    return page.split(f'id="{part_id}"')[1].split("</section>")[0]


def test_staff_sees_the_clients_personal_info(env):
    filing_id = _start_case(env)
    db = env["Session"]()
    c = db.query(Client).one()
    c.ssn, c.middle_name, c.gender, c.occupation = "123456789", "Raj", "male", "Software engineer"
    c.date_of_birth = date(1990, 5, 4)
    c.address_line_1, c.city, c.postal_code, c.country = "88 E San Fernando St", "San Jose", "95112", "United States"
    db.commit()
    db.close()
    page = as_(env, "staff").get(f"/staff/cases/{filing_id}").text
    taxpayer = _part(page, "sec-taxpayer")
    for text in ("123-45-6789", "Raj", "Male", "May 04, 1990", "Software engineer", "client@x.test"):
        assert text in taxpayer, text
    # the SSN in full: the tax team needs it (client feedback, Dec 2026; was masked)
    address = _part(page, "sec-address")
    assert "88 E San Fernando St" in address and "95112" in address and "United States" in address
    assert "hasn't saved Marital status for 2025" in _part(page, "sec-marital")


def test_tax_notes_split_into_income_and_expenses_sheets(env):
    filing_id = _start_case(env)
    db = env["Session"]()
    filing = db.get(TaxFiling, filing_id)
    intake.save_section(db, filing, intake.TAX_NOTES, {"inc_rental": "yes", "exp_charity": "yes", "income_notes": "1. Sold a car",
                                                       "expenses_notes": ""}, filing.client_id)
    db.close()
    page = as_(env, "staff").get(f"/staff/cases/{filing_id}").text
    income, expenses = _part(page, "sec-income"), _part(page, "sec-expenses")
    assert "Owns rental property" in income and "Charitable contributions" not in income and "1. Sold a car" in income
    assert "Charitable contributions" in expenses and "Owns rental property" not in expenses and "Nothing added." in expenses


def test_tax_summary_is_read_only_until_edit(env):
    filing_id = _start_case(env)
    page = as_(env, "staff").get(f"/staff/cases/{filing_id}").text  # a Preparer not on the case: no Edit
    summary = _part(page, "sec-tax-summary")
    assert "data-summary-edit" not in summary and "data-summary-form" not in summary
    db = env["Session"]()
    db.query(Staff).one().role = StaffRole.MANAGER  # a Manager can act on every case
    db.commit()
    db.close()
    staff = as_(env, "staff")
    summary = _part(staff.get(f"/staff/cases/{filing_id}").text, "sec-tax-summary")
    assert "Add tax summary" in summary and "data-summary-form hidden" in summary and "data-summary-cancel" in summary
    staff.post(f"/staff/cases/{filing_id}/tax-summary", data={"label[]": ["Federal"], "before[]": ["-184"], "after[]": ["250"]})
    summary = _part(staff.get(f"/staff/cases/{filing_id}").text, "sec-tax-summary")
    assert "Federal" in summary and "data-summary-edit" in summary and "Edit</button>" in summary and "data-summary-form hidden" in summary
    # A save error opens the form straight away
    page = staff.get(f"/staff/cases/{filing_id}?summary_error=Enter+an+amount").text
    assert "data-summary-form hidden" not in _part(page, "sec-tax-summary")
