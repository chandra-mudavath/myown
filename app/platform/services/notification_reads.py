"""Read / unread state of the staff and admin notification rows (Dec 2026).

A row is read when this person opened it (a NotificationRead row), when they did it themselves (a draft they sent,
a stage they moved), or when it is no newer than their "Mark all as read" (notifications_seen_at). Opening the
Notifications page no longer marks anything: "Latest" is what is new and not read yet.

Filters (both portals): All = read and unread; Latest = unread; Registered = new filings; Uploads = uploads and
re-uploads; Drafts = drafts sent to the client and the client's decisions on them; Assigned to me (staff) = cases
given to this person; Stage moves and New accounts (admin). Replies show under All only.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.platform.models.case_workflow import CaseAssignment
from app.platform.models.filing_document import DocumentComment, FilingDocument
from app.platform.models.system import NotificationRead
from app.platform.models.tax_filing import TaxFiling
from app.platform.services.activity_feed import AUTO_REUPLOAD_NOTE, DECISION_KINDS, aware
from app.platform.services.document_review import REVIEW_CATEGORY

# event kind → filter button
GROUPS = {"filing": "filing", "upload": "upload", "reupload": "upload", "draft": "draft", "review": "draft",
          "assigned": "assigned", "stage": "stage", "account": "account", "reply": "reply"}
_KEY = re.compile(r"^(filing|doc|comment|draft|stage|account|assigned):[A-Za-z0-9-]{1,40}$")
_FEED_LIMIT = 1000  # what the staff page shows per source


def valid_key(key: str) -> bool:
    return bool(_KEY.fullmatch(key or ""))


def safe_target(to: str, prefix: str, fallback: str) -> str:
    """Only a page of this portal: no other site, no //host."""
    to = (to or "").strip()
    return to if to.startswith(prefix) and not to.startswith("//") and "\\" not in to else fallback


def _read_keys(db: Session, account_id: str) -> set[str]:
    return {k for (k,) in db.query(NotificationRead.event_key).filter(NotificationRead.account_id == account_id)}


def _is_read(at: datetime | None, key: str, by: str | None, account_id: str, keys: set[str], cutoff: datetime | None) -> bool:
    return key in keys or (by is not None and by == account_id) or (cutoff is not None and at is not None and at <= cutoff)


def apply(db: Session, events: list[dict], account_id: str, cutoff: datetime | None) -> None:
    """Set is_new (= not read) and group on every event."""
    keys, cutoff = _read_keys(db, account_id), aware(cutoff)
    for e in events:
        e["group"] = GROUPS.get(e["kind"], e["kind"])
        e["is_new"] = not _is_read(e["at"], e["key"], e.get("by"), account_id, keys, cutoff)


def mark_read(db: Session, account_id: str, key: str) -> None:
    if not valid_key(key):
        return
    if db.query(NotificationRead.id).filter(NotificationRead.account_id == account_id, NotificationRead.event_key == key).first():
        return
    db.add(NotificationRead(account_id=account_id, event_key=key))
    try:
        db.commit()
    except IntegrityError:  # the same row opened twice at once
        db.rollback()


def mark_all_read(db: Session, account_id: str, owner) -> None:
    """Everything up to now is read; the per-row marks before it aren't needed any more."""
    owner.notifications_seen_at = datetime.now(timezone.utc)
    db.query(NotificationRead).filter(NotificationRead.account_id == account_id).delete(synchronize_session=False)
    db.commit()


def staff_unread_count(db: Session, account_id: str, cutoff: datetime | None, staff_id: str | None) -> int:
    """The bell's number on staff pages: the same rows the Notifications page shows as Latest, from ids and times only."""
    cutoff = aware(cutoff)

    def rows(query, at_col):
        if cutoff is not None:
            query = query.filter(at_col > cutoff)
        return query.order_by(at_col.desc()).limit(_FEED_LIMIT).all()

    found: list[tuple[str, datetime | None, str | None]] = []
    found += [(f"filing:{i}", at, None) for i, at in rows(db.query(TaxFiling.id, TaxFiling.created_at), TaxFiling.created_at)]
    found += [(f"doc:{i}", at, None) for i, at in rows(
        db.query(FilingDocument.id, FilingDocument.uploaded_at).filter(FilingDocument.uploaded_by_type == "client"),
        FilingDocument.uploaded_at)]
    found += [(f"draft:{i}", at, by) for i, at, by in rows(
        db.query(FilingDocument.id, FilingDocument.uploaded_at, FilingDocument.uploaded_by_id)
        .filter(FilingDocument.uploaded_by_type == "staff", FilingDocument.category == REVIEW_CATEGORY),
        FilingDocument.uploaded_at)]
    found += [(f"comment:{i}", at, None) for i, at in rows(
        db.query(DocumentComment.id, DocumentComment.created_at)
        .filter(DocumentComment.author_type == "client", DocumentComment.kind.in_(("reply", "reupload")),
                ~DocumentComment.body.like(f"{AUTO_REUPLOAD_NOTE}%")),
        DocumentComment.created_at)]
    found += [(f"comment:{i}", at, None) for i, at in rows(
        db.query(DocumentComment.id, DocumentComment.created_at)
        .filter(DocumentComment.author_type == "client", DocumentComment.kind.in_(DECISION_KINDS)),
        DocumentComment.created_at)]
    if staff_id:
        found += [(f"assigned:{i}", at, None) for i, at in rows(
            db.query(CaseAssignment.id, CaseAssignment.assigned_at).filter(CaseAssignment.staff_id == staff_id),
            CaseAssignment.assigned_at)]
    keys = _read_keys(db, account_id)
    return sum(1 for key, at, by in found if not _is_read(aware(at), key, by, account_id, keys, cutoff))
