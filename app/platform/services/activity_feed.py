"""Activity feeds for the staff and admin notification pages.

client_activity() is what staff see: new filings, client uploads / re-uploads, client replies (also the
message sent with a corrected file), drafts the team sent for review and the client's decisions on them.
Admin see the same plus stage moves and new accounts (internal_activity()). Each portal passes its
own link builders, so the events point at that portal's pages.

Every event has a "key" ("<source>:<id>") that NotificationRead rows point at, so each person's read / unread state
survives (Dec 2026: "Latest" = new and not read), and "by" = the account that did it (your own actions are read).
"""
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.modules.client.models.client import Client
from app.platform.models.auth import AccountType, AuthAccount
from app.platform.models.case_workflow import CaseStageHistory
from app.platform.models.filing_document import DocumentComment, FilingDocument
from app.platform.models.tax_filing import TaxFiling
from app.platform.services.catalog import stage_labels
from app.platform.services.document_review import REVIEW_CATEGORY, account_names

CaseLink = Callable[[TaxFiling], str]
DocLink = Callable[[TaxFiling, str | None], str]

_EPOCH = datetime.min.replace(tzinfo=timezone.utc)
AUTO_REUPLOAD_NOTE = "Uploaded a new version: "  # client.py writes this when a corrected file comes with no message
DECISION_KINDS = ("client_rejection", "client_approval")


def aware(dt: datetime | None) -> datetime | None:
    """SQLite/MySQL hand back naive datetimes; treat them as UTC so comparisons work."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _filing_events(db: Session, case_link: CaseLink, doc_link: DocLink, limit: int) -> list[dict]:
    events: list[dict] = []
    for f in db.query(TaxFiling).order_by(TaxFiling.created_at.desc()).limit(limit).all():
        events.append({
            "at": aware(f.created_at), "kind": "filing", "label": "New filing", "key": f"filing:{f.id}", "by": None,
            "filing": f, "detail": f"Tax year {f.tax_year} · {f.filing_type.capitalize()} filing submitted",
            "href": case_link(f),
        })
    uploads = (
        db.query(FilingDocument, TaxFiling)
        .join(TaxFiling, TaxFiling.id == FilingDocument.filing_id)
        .filter(FilingDocument.uploaded_by_type == "client")
        .order_by(FilingDocument.uploaded_at.desc())
        .limit(limit)
        .all()
    )
    for d, f in uploads:
        reupload = d.version > 1
        events.append({
            "at": aware(d.uploaded_at), "kind": "reupload" if reupload else "upload", "key": f"doc:{d.id}", "by": None,
            "label": "Re-uploaded" if reupload else "Uploaded",
            "filing": f, "detail": f"{d.document_name} ({d.original_filename}){f' · v{d.version}' if reupload else ''}",
            "href": doc_link(f, d.id),
        })
    replies = (
        db.query(DocumentComment, TaxFiling)
        .join(TaxFiling, TaxFiling.id == DocumentComment.filing_id)
        # "reupload" comments carry the message the client wrote with a corrected file (WF-05); one with no message
        # only says "Uploaded a new version: …", which the Re-uploaded row already shows
        .filter(DocumentComment.author_type == "client", DocumentComment.kind.in_(("reply", "reupload")),
                ~DocumentComment.body.like(f"{AUTO_REUPLOAD_NOTE}%"))
        .order_by(DocumentComment.created_at.desc())
        .limit(limit)
        .all()
    )
    for c, f in replies:
        events.append({
            "at": aware(c.created_at), "kind": "reply", "label": "Replied", "key": f"comment:{c.id}", "by": None,
            "filing": f, "detail": c.body,
            "href": doc_link(f, c.document_id),
        })
    # The client approved or rejected a draft the team sent for review (WF-04)
    decisions = (
        db.query(DocumentComment, TaxFiling, FilingDocument.document_name)
        .join(TaxFiling, TaxFiling.id == DocumentComment.filing_id)
        .join(FilingDocument, FilingDocument.id == DocumentComment.document_id)
        .filter(DocumentComment.author_type == "client", DocumentComment.kind.in_(DECISION_KINDS))
        .order_by(DocumentComment.created_at.desc())
        .limit(limit)
        .all()
    )
    for c, f, name in decisions:
        rejected = c.kind == "client_rejection"
        events.append({
            "at": aware(c.created_at), "kind": "review", "label": "Rejected draft" if rejected else "Approved draft",
            "key": f"comment:{c.id}", "by": None,
            "filing": f, "detail": f"{name}: {c.body}" if rejected else f"{name} approved by the client",
            "href": doc_link(f, None) + "#review-docs",
        })
    # Drafts the team sent to the client to approve or reject (Review Documents)
    drafts = (
        db.query(FilingDocument, TaxFiling)
        .join(TaxFiling, TaxFiling.id == FilingDocument.filing_id)
        .filter(FilingDocument.uploaded_by_type == "staff", FilingDocument.category == REVIEW_CATEGORY)
        .order_by(FilingDocument.uploaded_at.desc())
        .limit(limit)
        .all()
    )
    names = account_names(db, {d.uploaded_by_id for d, _ in drafts})
    for d, f in drafts:
        by = names.get(d.uploaded_by_id, {}).get("name") or "the team"
        events.append({
            "at": aware(d.uploaded_at), "kind": "draft", "label": "Draft sent", "key": f"draft:{d.id}", "by": d.uploaded_by_id,
            "filing": f, "detail": f"{d.document_name}{f' · v{d.version}' if d.version > 1 else ''} · sent by {by}",
            "href": doc_link(f, None) + "#review-docs",
        })
    return events


def _stage_events(db: Session, case_link: CaseLink, limit: int) -> list[dict]:
    rows = (
        db.query(CaseStageHistory, TaxFiling)
        .join(TaxFiling, TaxFiling.id == CaseStageHistory.case_id)
        .order_by(CaseStageHistory.created_at.desc())
        .limit(limit)
        .all()
    )
    labels = stage_labels(db)
    names = account_names(db, {h.changed_by_account_id for h, _ in rows})
    events = []
    for h, f in rows:
        to = labels.get(h.to_stage_code, h.to_stage_code)
        frm = labels.get(h.from_stage_code, h.from_stage_code) if h.from_stage_code else None
        by = names.get(h.changed_by_account_id, {}).get("name") or "System"
        events.append({
            "at": aware(h.created_at), "kind": "stage", "label": "Stage moved", "key": f"stage:{h.id}", "by": h.changed_by_account_id,
            "filing": f, "detail": f"{frm} → {to} · by {by}" if frm else f"Moved to {to} · by {by}",
            "href": case_link(f),
        })
    return events


def _with_case_details(db: Session, events: list[dict]) -> list[dict]:
    """Add client / case columns shared by every filing event."""
    filing_events = [e for e in events if e.get("filing") is not None]
    clients = {
        c.id: c for c in db.query(Client).filter(Client.id.in_({e["filing"].client_id for e in filing_events})).all()
    } if filing_events else {}
    case_ids: dict[str, str] = {}
    for e in filing_events:
        f = e["filing"]
        if f.id not in case_ids:
            case_ids[f.id] = f.get_case_id(db)
        client = clients.get(f.client_id)
        e.update({
            "client_id": f.client_id,
            "client_name": f"{f.first_name} {f.last_name}",
            "customer_no": client.client_number if client else None,
            "email": f.email,
            "case_id": case_ids[f.id],
            "filing_id": f.id,
        })
    for e in events:
        e["time"] = e["at"].strftime("%b %d, %Y · %H:%M") if e["at"] else ""
    return events


def _newest(events: list[dict], limit: int) -> list[dict]:
    events.sort(key=lambda e: e["at"] or _EPOCH, reverse=True)
    return events[:limit]


def client_activity(db: Session, case_link: CaseLink, doc_link: DocLink, limit: int = 300) -> list[dict]:
    """Recent client activity: new filings, uploads / re-uploads, and replies on documents."""
    return _with_case_details(db, _newest(_filing_events(db, case_link, doc_link, limit), limit))


def internal_activity(db: Session, case_link: CaseLink, doc_link: DocLink, account_link: Callable[[AuthAccount], str | None],
                      limit: int = 300) -> list[dict]:
    """Client activity plus stage moves and newly created accounts (admin view)."""
    events = _filing_events(db, case_link, doc_link, limit) + _stage_events(db, case_link, limit)
    accounts = db.query(AuthAccount).order_by(AuthAccount.created_at.desc()).limit(limit).all()
    names = account_names(db, {a.id for a in accounts})
    for a in accounts:
        kind = a.account_type.value.lower() if isinstance(a.account_type, AccountType) else str(a.account_type).lower()
        events.append({
            "at": aware(a.created_at), "kind": "account", "label": f"New {kind} account", "key": f"account:{a.id}", "by": None,
            "filing": None, "detail": f"{names.get(a.id, {}).get('name') or a.email} · {a.email}",
            "href": account_link(a), "account_number": a.account_number,
        })
    return _with_case_details(db, _newest(events, limit))
