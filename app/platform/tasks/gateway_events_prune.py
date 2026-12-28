"""Daily job: delete gateway events (Admin > Gateway events) older than a year. A dispute or failed event nobody has
marked as handled is kept until someone does.

Celery beat runs it daily (see app/core/celery_app.py). It can also be run by hand:

    python -m app.platform.tasks.gateway_events_prune
"""
from __future__ import annotations

from app.core.celery_app import celery_app
from app.core.database import SessionLocal
import app.db_models  # noqa: F401  (registers models)
from app.platform.services.gateway_events import prune


@celery_app.task(name="payments.prune_gateway_events")
def run() -> int:
    db = SessionLocal()
    try:
        return prune(db)
    finally:
        db.close()


if __name__ == "__main__":
    print(f"Deleted {run()} old gateway event(s).")
