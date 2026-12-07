from datetime import datetime

from sqlalchemy import Column, DateTime, String, Text

from app.db import Base


class SolutionShowcase(Base):
    """A solution an administrator has shared with every signed-in user, to view, run and download."""

    __tablename__ = "solution_showcases"

    solution_id = Column(String, primary_key=True)
    summary = Column(Text, nullable=True)
    published_by_user_id = Column(String, nullable=True)
    published_at = Column(DateTime, default=datetime.utcnow)