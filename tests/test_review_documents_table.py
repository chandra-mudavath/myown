"""Client feedback (Dec 2026): Review Documents is one simple table. Client: S.No, Document Name, Uploaded Date,
Comments, Approve, Reject. Staff: the same plus Uploaded by. Only staff upload these documents."""
from __future__ import annotations

import uuid
from datetime import datetime

from app.platform.models.auth import AuthAccount
from app.platform.models.filing_document import FilingDocument
from app.platform.models.tax_filing import TaxFiling
from app.platform.services.document_review import add_comment

from tests.test_bank_dependents_lists import ACCOUNT
from tests.test_client_forms import as_, env  # noqa: F401


def _review_docs(env):
    """Three drafts the staff member sent: one waiting, one approved, one rejected."""
    as_(env, "client").post("/client/bank-details", data=ACCOUNT)  # starts the case
    db = env["Session"]()
    filing = db.query(TaxFiling).one()
    staff = db.query(AuthAccount).filter(AuthAccount.email == "staff@x.test").one()
    client = db.query(AuthAccount).filter(AuthAccount.email == "client@x.test").one()
    ids = []
    for i, (name, status) in enumerate((("Draft 1040", "client_review_pending"), ("CA 540", "client_approved"),
                                        ("Form 8843", "client_rejected"))):
        d = FilingDocument(document_number=f"DOC-T{i}", filing_id=filing.id, category="Client_Review", document_name=name,
                           original_filename=f"{i}.pdf", stored_filename=f"{i}.pdf", file_path=f"x/{i}.pdf", file_size=10,
                           mime_type="application/pdf", uploaded_by_id=staff.id, uploaded_by_type="staff",
                           document_group_id=str(uuid.uuid4()), version=1, is_latest=True, status=status,
                           uploaded_at=datetime(2026, 12, 20 + i))
        db.add(d)
        db.flush()
        add_comment(db, document=d, kind="note", body="Please check page 1.", author_type="staff", author_account_id=staff.id)
        if status == "client_rejected":
            add_comment(db, document=d, kind="client_rejection", body="Wages are wrong.", author_type="client",
                        author_account_id=client.id)
        ids.append(d.id)
    db.commit()
    case_id = filing.id
    db.close()
    return case_id, ids


def test_client_sees_a_simple_table_without_uploaded_by(env):
    _, ids = _review_docs(env)
    page = as_(env, "client").get("/client/review-documents").text
    assert "<th>S.No</th><th>Document Name</th><th>Uploaded Date</th><th>Comments</th><th>Approve</th><th>Reject</th>" in page
    assert "Uploaded by" not in page and "<iframe" not in page  # staff-only column; no preview
    assert f'form="rf-{ids[0]}" name="action" value="approve"' in page and f'form="rf-{ids[0]}" name="action" value="reject"' in page
    assert ">Approved</span>" in page and ">Rejected</span>" in page and "Wages are wrong." in page
    assert f'form="rf-{ids[1]}"' not in page  # decided: no buttons
    assert "Please check page 1." not in page  # Comments: the client's own only, no staff notes


def test_client_approves_and_rejects_from_the_table(env):
    _, ids = _review_docs(env)
    client = as_(env, "client")
    r = client.post(f"/client/review-documents/{ids[0]}/decision", data={"action": "reject", "comment": ""}, follow_redirects=False)
    assert "error=" in r.headers["location"]  # a comment is needed to reject
    r = client.post(f"/client/review-documents/{ids[0]}/decision", data={"action": "approve", "comment": ""}, follow_redirects=False)
    assert "saved=approved" in r.headers["location"]


def test_staff_table_has_uploaded_by(env):
    case_id, _ = _review_docs(env)
    page = as_(env, "staff").get(f"/staff/cases/{case_id}/documents").text
    assert "<th>S.No</th><th>Document Name</th><th>Uploaded by</th><th>Uploaded Date</th><th>Comments</th><th>Approve</th><th>Reject</th>" in page
    assert "<td>Sam P</td>" in page and "Awaiting client" in page and "Wages are wrong." in page
    table = page.split('class="staff-table review-table"')[1].split("</table>")[0]
    assert "Please check page 1." not in table  # the client's comments only
