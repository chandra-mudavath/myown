"""Staff and admin notifications (Dec 2026): All = read and unread, Latest = new and not read (a row stays until it is
opened or "Mark all as read"), Registered = new filings, Uploads = uploads + re-uploads, Drafts = drafts sent + the
client's decisions, Assigned to me = cases given to this staff member; admin also Stage moves and New accounts."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from app.core.security import create_access_token
from app.main import app
from app.modules.admin.models.admin import Admin
from app.modules.staff.models.staff import Staff
from app.platform.models.auth import AccountType, AuthAccount
from app.platform.models.case_workflow import CaseAssignment
from app.platform.models.filing_document import DocumentComment, FilingDocument
from app.platform.models.lookups import StaffRoleLookup
from app.platform.models.system import NotificationRead
from app.platform.models.tax_filing import TaxFiling
from app.platform.services.document_review import EFILE_CATEGORY, REVIEW_CATEGORY

from tests.test_client_forms import as_, env  # noqa: F401

_BASE = datetime.now(timezone.utc) - timedelta(hours=1)  # the test's activity happened in the last hour


def _doc(db, filing, n, by_type, by_id, category="Income", version=1, group=None, minutes=0):
    d = FilingDocument(document_number=f"DOC-{n}", filing_id=filing.id, category=category, document_name=f"Doc {n}",
                       original_filename=f"d{n}.pdf", stored_filename=f"d{n}.pdf", file_path=f"x/d{n}.pdf", file_size=10,
                       mime_type="application/pdf", version=version, uploaded_by_type=by_type, uploaded_by_id=by_id,
                       uploaded_at=_BASE + timedelta(minutes=minutes))
    if group:
        d.document_group_id = group
    db.add(d)
    db.flush()
    return d


def _setup(env):  # noqa: F811
    """A case with an upload, a re-upload, a draft sent by staff, the client's approval and an assignment."""
    as_(env, "client").post("/client/efile-authorization", files={"efile_file": ("8879.pdf", b"%PDF-1.4 signed", "application/pdf")}, data={"taxpayer_pin": "12345", "consent_efile": "on"})
    db = env["Session"]()
    filing = db.query(TaxFiling).one()
    db.query(FilingDocument).filter(FilingDocument.category == EFILE_CATEGORY).delete()  # the post only starts the case
    client_acc = db.query(AuthAccount).filter(AuthAccount.email == "client@x.test").one()
    staff_acc = db.query(AuthAccount).filter(AuthAccount.email == "staff@x.test").one()
    staff = db.query(Staff).filter(Staff.account_id == staff_acc.id).one()
    first = _doc(db, filing, 1, "client", client_acc.id, minutes=1)
    _doc(db, filing, 2, "client", client_acc.id, version=2, group=first.document_group_id, minutes=2)
    other_acc = AuthAccount(email="other.staff@x.test", password_hash="x", account_type=AccountType.STAFF, is_active=True, is_verified=True)
    db.add(other_acc)
    db.flush()
    draft = _doc(db, filing, 3, "staff", other_acc.id, category=REVIEW_CATEGORY, minutes=3)
    db.add(DocumentComment(filing_id=filing.id, document_group_id=draft.document_group_id, document_id=draft.id, kind="client_approval",
                           body="Looks good", author_type="client", author_account_id=client_acc.id, author_name="Mike T",
                           created_at=_BASE + timedelta(minutes=4)))
    db.add(StaffRoleLookup(id=1, code="PREPARER", name="Preparer", sort_order=1))
    db.add(CaseAssignment(case_id=filing.id, staff_id=staff.id, role_id=1, status="active",
                          assigned_at=_BASE + timedelta(minutes=5)))
    admin_acc = AuthAccount(email="boss@x.test", password_hash="x", account_type=AccountType.ADMIN, is_active=True, is_verified=True)
    db.add(admin_acc)
    db.flush()
    db.add(Admin(account_id=admin_acc.id, first_name="Boss", last_name="A"))
    db.commit()
    ids = {"staff_acc": staff_acc.id, "filing": filing.id}
    db.close()
    return ids


def _rows(page: str) -> list[tuple[str, str]]:
    """(filter group, yes/no unread) of every notification row on the staff page."""
    return re.findall(r'data-notif-row data-kind="([a-z]+)" data-new="(yes|no)"', page)


def _chip(page: str, key: str) -> int:
    m = re.search(rf'data-filter="{key}"[^>]*>\s*[^<]*<span>(\d+)</span>', page)
    return int(m.group(1))


def _admin() -> TestClient:
    c = TestClient(app)
    c.cookies.update({"access_token": create_access_token("boss@x.test", "ADMIN")})
    return c


def test_staff_filters_and_unread_until_opened(env):  # noqa: F811
    ids = _setup(env)
    staff = as_(env, "staff")
    page = staff.get("/staff/notifications").text
    rows = _rows(page)
    # filing, upload, re-upload (grouped with uploads), draft sent, approval (grouped with drafts), assigned
    assert sorted(g for g, _ in rows) == ["assigned", "draft", "draft", "filing", "upload", "upload"]
    assert all(new == "yes" for _, new in rows)  # never marked all as read: everything is unread
    assert (_chip(page, "all"), _chip(page, "new"), _chip(page, "filing"), _chip(page, "upload"),
            _chip(page, "draft"), _chip(page, "assigned")) == (6, 6, 1, 2, 2, 1)
    assert "Mark all as read" in page and "6 unread" in page

    # Opening the page again doesn't read anything (the old behaviour emptied Latest on every visit)
    assert _chip(staff.get("/staff/notifications").text, "new") == 6

    # Opening one row marks only that row; its link goes to its page
    link = re.search(r'href="(/staff/notifications/open\?[^"]+)">Open</a>', page).group(1).replace("&amp;", "&")
    r = staff.get(link, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == parse_qs(urlparse(link).query)["to"][0]
    page = staff.get("/staff/notifications").text
    assert _chip(page, "new") == 5 and _chip(page, "all") == 6  # read rows stay under All
    db = env["Session"]()
    assert db.query(NotificationRead).filter(NotificationRead.account_id == ids["staff_acc"]).count() == 1
    db.close()
    staff.get(link)  # opening it again adds nothing
    assert _chip(staff.get("/staff/notifications").text, "new") == 5

    # Mark all as read empties Latest; something newer is Latest again
    assert staff.post("/staff/notifications/read-all", follow_redirects=False).status_code == 303
    page = staff.get("/staff/notifications").text
    assert _chip(page, "new") == 0 and _chip(page, "all") == 6 and "all caught up" in page
    db = env["Session"]()
    filing = db.get(TaxFiling, ids["filing"])
    client_acc = db.query(AuthAccount).filter(AuthAccount.email == "client@x.test").one()
    _doc(db, filing, 4, "client", client_acc.id, minutes=120)  # after Mark all as read
    db.commit()
    db.close()
    assert _chip(staff.get("/staff/notifications").text, "new") == 1


def test_staff_bell_counts_the_same_unread_rows(env):  # noqa: F811
    _setup(env)
    staff = as_(env, "staff")
    page = staff.get("/staff/cases").text  # any staff page: the sidebar bell
    assert re.search(r'notifications[^>]*>.*?6', page, re.S)
    from app.platform.services import notification_reads
    db = env["Session"]()
    s = db.query(Staff).join(AuthAccount, AuthAccount.id == Staff.account_id).filter(AuthAccount.email == "staff@x.test").one()
    assert notification_reads.staff_unread_count(db, s.account_id, s.notifications_seen_at, s.id) == 6
    db.close()
    staff.post("/staff/notifications/read-all")
    db = env["Session"]()
    s = db.query(Staff).join(AuthAccount, AuthAccount.id == Staff.account_id).filter(AuthAccount.email == "staff@x.test").one()
    assert notification_reads.staff_unread_count(db, s.account_id, s.notifications_seen_at, s.id) == 0
    db.close()


def test_your_own_draft_is_already_read(env):  # noqa: F811
    _setup(env)
    db = env["Session"]()
    me = db.query(AuthAccount).filter(AuthAccount.email == "staff@x.test").one()
    filing = db.query(TaxFiling).one()
    _doc(db, filing, 5, "staff", me.id, category=REVIEW_CATEGORY, minutes=6)
    db.commit()
    db.close()
    rows = _rows(as_(env, "staff").get("/staff/notifications").text)
    assert rows.count(("draft", "no")) == 1 and rows.count(("draft", "yes")) == 2


def test_open_link_only_goes_to_this_portal(env):  # noqa: F811
    _setup(env)
    staff = as_(env, "staff")
    for bad in ("https://evil.test/x", "//evil.test/x", "/admin/cases", "javascript:alert(1)"):
        r = staff.get("/staff/notifications/open", params={"key": "filing:abc", "to": bad}, follow_redirects=False)
        assert r.headers["location"] == "/staff/notifications", bad
    r = staff.get("/staff/notifications/open", params={"key": "<script>", "to": "/staff/cases"}, follow_redirects=False)
    assert r.headers["location"] == "/staff/cases"
    db = env["Session"]()
    assert db.query(NotificationRead).filter(NotificationRead.event_key == "<script>").count() == 0  # bad keys aren't stored
    db.close()


def test_admin_filters_latest_and_mark_all_read(env):  # noqa: F811
    _setup(env)
    admin = _admin()
    page = admin.get("/admin/notifications").text
    for label in ("Latest", "Registered", "Uploads", "Drafts", "Stage moves", "New accounts"):
        assert f">{label} <span>" in page, label
    assert ">Re-uploads <span>" not in page and ">Replies <span>" not in page and ">New <span>" not in page
    uploads = admin.get("/admin/notifications?kind=upload").text
    assert "Re-uploaded" in uploads and "Uploaded" in uploads and "Draft sent" not in uploads
    drafts = admin.get("/admin/notifications?kind=draft").text
    assert "Draft sent" in drafts and "Approved draft" in drafts and "Re-uploaded" not in drafts
    latest = len(re.findall(r'class="admin-row-new"', admin.get("/admin/notifications?kind=new").text))
    assert latest > 0
    assert latest == len(re.findall(r'class="admin-row-new"', admin.get("/admin/notifications").text))  # visiting didn't read
    link = re.search(r'href="(/admin/notifications/open\?[^"]+)" class="admin-open-btn"', page).group(1).replace("&amp;", "&")
    assert admin.get(link, follow_redirects=False).headers["location"].startswith("/admin/")
    assert len(re.findall(r'class="admin-row-new"', admin.get("/admin/notifications?kind=new").text)) == latest - 1
    admin.post("/admin/notifications/read-all")
    assert 'class="admin-row-new"' not in admin.get("/admin/notifications").text
