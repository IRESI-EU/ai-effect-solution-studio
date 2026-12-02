from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Column, DateTime, String
from sqlalchemy.dialects.postgresql import JSONB

from app.db import Base


class RunRecord(Base):
    """What a run was started with: the request, and the services and versions it used.

    Saved when a workflow is submitted, so a run can be repeated, compared with
    another run, and traced back to the solution and service versions behind it.
    """

    __tablename__ = "run_records"

    id = Column(String, primary_key=True, default=lambda: str(uuid4()))
    workflow_id = Column(String, nullable=False, unique=True, index=True)
    solution_id = Column(String, nullable=True, index=True)
    name = Column(String, nullable=False)
    # The submitted WorkflowSubmitRequest (nodes with their settings, edges, run input).
    request = Column(JSONB, nullable=False)
    # One entry per service step: id, name, version, image, provider, hosting at run time.
    services = Column(JSONB, nullable=False)
    # The solution's last change before the run, to tell whether it changed since.
    solution_updated_at = Column(DateTime, nullable=True)
    rerun_of = Column(String, nullable=True)
    created_by_user_id = Column(String, nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
