"""Offer letters: Edit and Delete for HR and admins (Dec 2026).

Edit: a final offer not yet sent goes back to draft (same number); a sent offer is copied into a new draft and,
if still waiting for an answer, marked withdrawn. Delete is soft: hidden from the list, restorable.
Admins may open the offer letter pages, but no other HR page or document."""
from __future__ import annotations

from app.modules.hr.models.records import HrDocument

from tests.test_auth_email import env  # noqa: F401  (fixture)
from tests.test_hr_phases import OFFER, office  # noqa: F401  (fixture)


def _id(location: str) -> str:
    return location.split("/hr/documents/")[1].split("?")[0]


def _doc(env, doc_id) -> HrDocument:
    db = env["Session"]()
    try:
        return db.get(HrDocument, doc_id)
    finally:
        db.close()


def _final_offer(client) -> str:
    r = client.post("/hr/documents", data=OFFER, follow_redirects=False)
    doc_id = _id(r.headers["location"])
    client.post(f"/hr/documents/{doc_id}/finalise")
    return doc_id


def test_edit_final_offer_before_sending_reopens_it(office):
    hr, env = office["hr"], office["env"]
    doc_id = _final_offer(hr)
    number = _doc(env, doc_id).document_number
    listing = hr.get("/hr/offers").text
    assert f'action="/hr/documents/{doc_id}/edit"' in listing and f'action="/hr/documents/{doc_id}/delete"' in listing

    r = hr.post(f"/hr/documents/{doc_id}/edit", follow_redirects=False)
    assert r.headers["location"].startswith(f"/hr/documents/{doc_id}")
    doc = _doc(env, doc_id)
    assert doc.status == "draft" and doc.rendered_html is None and doc.document_number == number
    hr.post(f"/hr/documents/{doc_id}", data={**OFFER, "monthly_salary": "50000"})
    hr.post(f"/hr/documents/{doc_id}/finalise")
    doc = _doc(env, doc_id)
    assert doc.status == "final" and doc.data["monthly_salary"] == "50000" and "50,000" in doc.rendered_html


def test_edit_sent_offer_makes_a_new_draft_and_withdraws_the_old(office):
    hr, env = office["hr"], office["env"]
    doc_id = _final_offer(hr)
    hr.post(f"/hr/documents/{doc_id}/offer", data={"status": "sent"})
    sent_html = _doc(env, doc_id).rendered_html

    r = hr.post(f"/hr/documents/{doc_id}/edit", follow_redirects=False)
    new_id = _id(r.headers["location"])
    assert new_id != doc_id
    old, new = _doc(env, doc_id), _doc(env, new_id)
    assert old.offer_status == "withdrawn" and old.rendered_html == sent_html  # what the candidate got stays as it was
    assert new.status == "draft" and new.data["candidate_name"] == OFFER["candidate_name"]
    assert new.document_number != old.document_number
    # no withdrawal email: the corrected offer is sent instead
    assert not [s for _, s, _, _ in env["sent"] if s.startswith("Update on your offer")]


def test_delete_hides_and_restore_brings_back(office):
    hr, env = office["hr"], office["env"]
    doc_id = _final_offer(hr)
    number = _doc(env, doc_id).document_number
    r = hr.post(f"/hr/documents/{doc_id}/delete", follow_redirects=False)
    assert r.headers["location"].startswith("/hr/offers")
    assert _doc(env, doc_id).deleted_at is not None
    assert number not in hr.get("/hr/offers").text
    deleted = hr.get("/hr/offers?status=deleted").text
    assert number in deleted and f'action="/hr/documents/{doc_id}/restore"' in deleted
    # a deleted offer can't be sent or changed
    hr.post(f"/hr/documents/{doc_id}/offer", data={"status": "sent"})
    assert _doc(env, doc_id).offer_status is None
    assert "This offer is deleted" in hr.get(f"/hr/documents/{doc_id}").text

    hr.post(f"/hr/documents/{doc_id}/restore")
    assert _doc(env, doc_id).deleted_at is None and number in hr.get("/hr/offers").text


def test_admin_can_edit_and_delete_offers_but_nothing_else(office):
    hr, admin, staff, env = office["hr"], office["admin"], office["staff"], office["env"]
    doc_id = _final_offer(hr)
    page = admin.get("/hr/offers")
    assert page.status_code == 200 and "Offer letters" in page.text and "Back to admin panel" in page.text
    assert 'href="/hr/payslips"' not in page.text  # the HR-only menu isn't offered to admins
    assert admin.get(f"/hr/documents/{doc_id}").status_code == 200
    admin.post(f"/hr/documents/{doc_id}/edit")
    assert _doc(env, doc_id).status == "draft"
    admin.post(f"/hr/documents/{doc_id}/delete")
    assert _doc(env, doc_id).deleted_at is not None
    # an admin can make an offer too
    r = admin.post("/hr/documents", data=OFFER, follow_redirects=False)
    assert r.status_code == 303 and "/hr/documents/" in r.headers["location"]
    # ...but not open other HR pages or documents
    assert admin.get("/hr/payslips", follow_redirects=False).status_code in (302, 303, 403)
    assert admin.get("/hr/documents/new?kind=APPOINTMENT").status_code == 404
    db = env["Session"]()
    letter = HrDocument(kind="APPOINTMENT", staff_id=office["sid"], status="draft", data={"employee_name": "Ravi"})
    db.add(letter)
    db.commit()
    letter_id = letter.id
    db.close()
    assert admin.get(f"/hr/documents/{letter_id}").status_code == 404  # refused before it is shown
    # staff can't touch offers
    assert staff.post(f"/hr/documents/{doc_id}/restore", follow_redirects=False).status_code in (302, 303, 403)
    assert _doc(env, doc_id).deleted_at is not None
