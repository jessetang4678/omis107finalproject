"""Table for AI search. Kept apart from models.py so other features' changes don't collide."""
from app import db
from app.market.models import utcnow
from app.models import User


class AISearchStatus:
    OK = "ok"
    FAILED = "failed"  # Claude couldn't answer; still counts toward the limit


class AISearch(db.Model):
    """One AI search: who ran it, what they asked, and how it went.

    Doubles as the rate limit: the number of rows a user has in the last hour
    decides whether they can search again.
    """

    __tablename__ = "ai_searches"
    __table_args__ = (db.Index("ix_ai_searches_user_created", "user_id", "created_at"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    request_text = db.Column(db.String(300), nullable=False)  # what the user typed
    status = db.Column(db.String(10), nullable=False)
    result_count = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship(User)
