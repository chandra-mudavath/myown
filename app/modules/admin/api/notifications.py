"""Admin notifications: client activity, drafts, stage moves and new accounts, newest first.

Same filters as staff (Dec 2026) plus Stage moves and New accounts; read / unread per admin (notification_reads).
"""
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import AdminAccount
from app.core.templates import templates
from app.modules.admin.services.profile_service import current_admin
from app.modules.client.models.client import Client
from app.modules.staff.models.staff import Staff
from app.platform.models.auth import AccountType
from app.platform.services import notification_reads
from app.platform.services.activity_feed import internal_activity

router = APIRouter(prefix="/admin", tags=["admin"])

# Filter chips after All and Latest; Replies show under All only (like staff)
KINDS = [("filing", "Registered"), ("upload", "Uploads"), ("draft", "Drafts"), ("stage", "Stage moves"), ("account", "New accounts")]


@router.get("/notifications", response_class=HTMLResponse, name="admin_notifications")
def admin_notifications(request: Request, account: AdminAccount, db: Session = Depends(get_db), kind: str = "all"):
    admin = current_admin(db, account)
    clients = {c.account_id: c.id for c in db.query(Client.account_id, Client.id).all()}
    staff = {s.account_id: s.id for s in db.query(Staff.account_id, Staff.id).all()}

    def account_link(a):
        if a.account_type == AccountType.CLIENT and a.id in clients:
            return f"/admin/clients/{clients[a.id]}"
        if a.account_type == AccountType.STAFF and a.id in staff:
            return f"/admin/staff/{staff[a.id]}"
        return None

    events = internal_activity(
        db,
        case_link=lambda f: f"/admin/cases/{f.id}",
        doc_link=lambda f, _doc: f"/admin/cases/{f.id}",
        account_link=account_link,
    )
    # Latest = new and not read: a row stays there until this admin opens it or marks all as read (Dec 2026)
    notification_reads.apply(db, events, account.id, admin.notifications_seen_at if admin else None)
    counts = {k: sum(1 for e in events if e["group"] == k) for k, _ in KINDS}
    new_count = sum(1 for e in events if e["is_new"])
    total = len(events)
    if kind == "new":
        events = [e for e in events if e["is_new"]]
    elif kind in counts:
        events = [e for e in events if e["group"] == kind]
    else:
        kind = "all"
    return templates.TemplateResponse(request, "admin/notifications.html", {
        "request": request, "account": account, "admin": admin, "app_name": settings.APP_NAME,
        "active_nav": "notifications", "events": events, "kinds": KINDS, "kind": kind,
        "counts": counts, "new_count": new_count, "total": total,
    })


@router.get("/notifications/open", name="admin_notification_open")
def admin_notification_open(account: AdminAccount, db: Session = Depends(get_db), key: str = "", to: str = ""):
    """A notification row's link: mark the row read, then go to its page."""
    notification_reads.mark_read(db, account.id, key)
    return RedirectResponse(notification_reads.safe_target(to, "/admin/", "/admin/notifications"), status_code=status.HTTP_303_SEE_OTHER)


@router.post("/notifications/read-all", name="admin_notifications_read_all")
def admin_notifications_read_all(account: AdminAccount, db: Session = Depends(get_db)):
    admin = current_admin(db, account)
    if admin:
        notification_reads.mark_all_read(db, account.id, admin)
    return RedirectResponse("/admin/notifications", status_code=status.HTTP_303_SEE_OTHER)
