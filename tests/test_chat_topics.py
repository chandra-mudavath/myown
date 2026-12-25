"""Admin > Settings > Chat query topics: a new topic is added before "Other question", which stays last."""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.db_models  # noqa: F401
from app.core.database import Base
from app.modules.admin.services import system_settings as svc
from app.platform.models.lookups import ChatQueryTopic
from app.platform.services import chat_service


def _db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    for i, (code, name) in enumerate([("FILING_STATUS", "Return status"), ("REFUND", "Refund"), ("GENERAL", "Other question")], 1):
        db.add(ChatQueryTopic(id=i, code=code, name=name, sort_order=i, is_active=True))
    db.commit()
    return db


def test_new_topic_goes_before_other_question(monkeypatch):
    db = _db()
    monkeypatch.setattr(svc, "_audit", lambda *a, **k: None)
    assert svc.add_chat_topic(db, "admin-1", "Amendment filing") is None
    assert [t.name for t in chat_service.topics(db)] == ["Return status", "Refund", "Amendment filing", "Other question"]
    assert svc.add_chat_topic(db, "admin-1", "Extension request") is None
    assert [t.name for t in chat_service.topics(db)][-2:] == ["Extension request", "Other question"]
    assert "already exists" in svc.add_chat_topic(db, "admin-1", "Amendment filing")
