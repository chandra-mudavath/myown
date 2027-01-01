"""Client feedback (Dec 2026): E-File Authorization and Download Tax Docs as tables of what the tax team uploaded
(Uploaded by for staff only); staff pick a Document Type for tax docs and can add a comment; on E-File the client
uploads the signed copy with a comment and adds IP PINs; Refund Status's state link points to the TaxSlayer Pro list."""
from __future__ import annotations

from app.modules.staff.models.staff import Staff
from app.platform.models.case_workflow import CaseAssignment
from app.platform.models.lookups import StaffRoleLookup
from app.platform.models.tax_filing import TaxFiling
from app.platform.services import intake

from tests.test_bank_dependents_lists import ACCOUNT
from tests.test_client_forms import _section, as_, env  # noqa: F401

PDF = ("f.pdf", b"%PDF-1.4 test", "application/pdf")


def _case_with_staff(env) -> str:
    """The client's case, with the staff member on its team (so they can upload)."""
    as_(env, "client").post("/client/bank-details", data=ACCOUNT)
    db = env["Session"]()
    filing = db.query(TaxFiling).one()
    staff = db.query(Staff).one()
    db.add(StaffRoleLookup(id=1, code="PREPARER", name="Preparer", sort_order=1))
    db.add(CaseAssignment(case_id=filing.id, staff_id=staff.id, role_id=1, status="active"))
    db.commit()
    case_id = filing.id
    db.close()
    return case_id


def test_tax_docs_start_empty_then_list_what_staff_uploaded(env):
    case_id = _case_with_staff(env)
    client, staff = as_(env, "client"), as_(env, "staff")
    page = client.get("/client/final-documents").text
    assert "No documents" in page and "Not available yet" not in page and "Locked" not in page
    r = staff.post(f"/staff/cases/{case_id}/final-documents", files={"file": PDF}, follow_redirects=False,
                   data={"kind": "State return", "document_name": "California 540", "note": "Your filed CA return."})
    assert "saved=final" in r.headers["location"]
    assert "error=final_kind" in staff.post(f"/staff/cases/{case_id}/final-documents", files={"file": PDF},
                                            data={"kind": ""}, follow_redirects=False).headers["location"]
    page = client.get("/client/final-documents").text
    assert "<th>S.No</th><th>Document Name</th><th>Document Type</th><th>Uploaded Date</th><th>Comments</th><th>Action</th>" in page
    assert "California 540" in page and "<td>State return</td>" in page and "Your filed CA return." in page
    assert "Uploaded by" not in page
    staff_page = staff.get(f"/staff/cases/{case_id}/documents").text
    assert "<th>Document Type</th><th>Uploaded by</th>" in staff_page and "Sam P" in staff_page


def test_efile_documents_signed_copy_and_ip_pins(env):
    case_id = _case_with_staff(env)
    client, staff = as_(env, "client"), as_(env, "staff")
    staff.post(f"/staff/cases/{case_id}/efile-documents", files={"file": PDF},
               data={"document_name": "Form 8879 (2025)", "note": "Please sign page 2."})
    page = client.get("/client/efile-authorization").text
    assert "<th>S.No</th><th>Document Name</th><th>Uploaded Date</th><th>Comments</th><th>Action</th>" in page
    assert "Form 8879 (2025)" in page and "Please sign page 2." in page and "Uploaded by" not in page
    assert 'name="taxpayer_ip_pin"' in page and 'name="spouse_ip_pin"' in page
    # No self-select PIN boxes and no "Electronic signature" heading (client feedback, Dec 2026); documents below the form
    assert 'name="taxpayer_pin"' not in page and 'name="spouse_pin"' not in page and "Electronic <span" not in page
    assert page.index('name="consent_efile"') < page.index('id="edocs-title"')
    # a bad IP PIN is refused
    bad = client.post("/client/efile-authorization", files={"efile_file": ("8879.pdf", b"%PDF-1.4 signed", "application/pdf")}, data={"taxpayer_pin": "12345", "taxpayer_ip_pin": "12",
                                                         "consent_efile": "on"}, follow_redirects=False)
    assert "IP+PIN" in bad.headers["location"]
    r = client.post("/client/efile-authorization", files={"efile_file": ("signed.pdf", b"%PDF-1.4 signed", "application/pdf")},
                    data={"taxpayer_ip_pin": "123456", "spouse_ip_pin": "654321",  # no PIN any more (Dec 2026)
                          "efile_comment": "Signed and attached.", "consent_efile": "on"}, follow_redirects=False)
    assert "saved=" in r.headers["location"]
    row, _ = _section(env, intake.EFILE)
    assert row.data["taxpayer_ip_pin"] == "123456" and row.data["spouse_ip_pin"] == "654321"
    page = client.get("/client/efile-authorization").text
    assert "signed.pdf" in page and "Signed and attached." in page
    staff_page = staff.get(f"/staff/cases/{case_id}/documents").text
    assert "(client)" in staff_page and "Signed and attached." in staff_page
    detail = staff.get(f"/staff/cases/{case_id}").text
    assert "123456" in detail and "654321" in detail  # IP PINs in full for staff


def test_state_refund_link(env):
    page = as_(env, "client").get("/client/refund-request").text
    assert "https://support.taxslayerpro.com/hc/en-us/articles/360022323154-State-Tax-Information-For-All-States" in page
