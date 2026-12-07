"""Showcases: solutions an administrator shares with every signed-in user (docs/DEPLOYMENT_OPTIONS.md).

Anyone signed in may view a showcase, run it on the platform (as their own run) and download it
for Docker, Kubernetes or a cloud VM. Only its owner or an administrator may change it.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.dependencies.auth import can_manage_owned_record
from app.models.solution import Solution
from app.models.solution_showcase import SolutionShowcase
from app.models.user import User


def get_showcase(db: Session, solution_id: str) -> SolutionShowcase | None:
    return db.query(SolutionShowcase).filter(SolutionShowcase.solution_id == solution_id).first()


def can_use_solution(db: Session, user: User, solution: Solution) -> bool:
    """View, run and download: the owner, an administrator, or anyone when it is a showcase."""
    if can_manage_owned_record(user, solution.created_by_user_id):
        return True
    return solution.status != "archived" and get_showcase(db, solution.id) is not None