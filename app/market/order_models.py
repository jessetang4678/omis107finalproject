"""Orders: buying a listing inside the app, either at the listed price or by offer.

Kept apart from models.py so other features' changes don't collide.

Status flow:
    Buy now:   pending -> shipped -> completed
    Offer:     offered -> pending (seller accepts) -> shipped -> completed
               offered -> declined (seller declines, or another order took the item)
    Either:    offered or pending -> cancelled
"""
import secrets

from app import db
from app.market.models import Listing, utcnow
from app.models import User


class OrderKind:
    BUY = "buy"
    OFFER = "offer"


class OrderStatus:
    OFFERED = "offered"
    DECLINED = "declined"
    PENDING = "pending"
    SHIPPED = "shipped"
    COMPLETED = "completed"
    CANCELLED = "cancelled"

    # Orders that still hold or are asking for the item.
    OPEN = (OFFERED, PENDING, SHIPPED)


def new_payment_ref():
    """A fake payment reference like SIM-7F3A9C. No card data is ever collected."""
    return "SIM-" + secrets.token_hex(3).upper()


class Order(db.Model):
    __tablename__ = "orders"
    __table_args__ = (db.Index("ix_orders_listing_status", "listing_id", "status"),)

    id = db.Column(db.Integer, primary_key=True)
    listing_id = db.Column(db.Integer, db.ForeignKey("listings.id"), nullable=False)
    buyer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    seller_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)
    status = db.Column(db.String(10), nullable=False)
    # Prices are copied at order time so a later listing edit can't change them.
    # For an offer, item_price is the buyer's offered price.
    item_price = db.Column(db.Numeric(10, 2), nullable=False)
    shipping_fee = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    total = db.Column(db.Numeric(10, 2), nullable=False)
    payment_ref = db.Column(db.String(12), nullable=True)  # set once the order is placed or accepted
    cancelled_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    listing = db.relationship(Listing)
    buyer = db.relationship(User, foreign_keys=[buyer_id])
    seller = db.relationship(User, foreign_keys=[seller_id])
    cancelled_by = db.relationship(User, foreign_keys=[cancelled_by_id])

    @property
    def is_open(self):
        return self.status in OrderStatus.OPEN
