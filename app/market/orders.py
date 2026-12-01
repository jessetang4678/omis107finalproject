"""Checkout, offers, order history and order-based reviews.

What happens when a buyer clicks Place order (POST /listings/<id>/checkout):
1. A single conditional UPDATE flips the listing from active to pending.
   If two buyers click at the same moment, only one UPDATE changes a row;
   the other buyer is told the item is no longer available.
2. An Order is saved with the price and shipping copied from the listing,
   so a later edit by the seller can't change what the buyer agreed to.
3. Any open offers from other buyers on that listing are declined.
4. Payment is simulated: the order gets a fake reference like SIM-7F3A9C.
   No card data is collected or stored.

Every status change goes through _transition, which checks the current status
and who is allowed to make that change before anything is saved. A request that
arrives after the order already moved on, such as a double click or a resubmit
from the back button, gets a message and is sent back to the order page.
"""
from decimal import Decimal

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm
from sqlalchemy import update
from wtforms import DecimalField, SubmitField
from wtforms.validators import DataRequired, NumberRange

from app import db
from app.decorators import role_chosen_required
from app.market import market_bp as bp
from app.market import seller_bp
from app.market.forms import ReviewForm
from app.market.models import Listing, ListingStatus, Review, ReviewStatus
from app.market.order_models import Order, OrderKind, OrderStatus, new_payment_ref
from app.market.permissions import role_required
from app.models import Role


class OfferForm(FlaskForm):
    amount = DecimalField(
        "Your offer ($)", places=2,
        validators=[DataRequired(message="Enter an amount."), NumberRange(min=0.01, message="Offers must be at least $0.01.")],
    )
    submit = SubmitField("Send offer")


class PlaceOrderForm(FlaskForm):
    submit = SubmitField("Place order")


# ---------- Shared helpers ----------

def _claim_listing(listing_id):
    """Flip a listing from active to pending in one statement. True if this call won."""
    result = db.session.execute(
        update(Listing)
        .where(Listing.id == listing_id, Listing.status == ListingStatus.ACTIVE)
        .values(status=ListingStatus.PENDING)
    )
    return result.rowcount == 1


def _decline_other_offers(listing_id, keep_order_id=None):
    others = Order.query.filter(
        Order.listing_id == listing_id, Order.status == OrderStatus.OFFERED, Order.id != keep_order_id
    ).all()
    for order in others:
        order.status = OrderStatus.DECLINED


def _release_listing(listing):
    """Put a pending listing back on the market after its order is cancelled."""
    if listing.status == ListingStatus.PENDING:
        listing.status = ListingStatus.ACTIVE


def cancel_open_orders_for_listing(listing, admin_id):
    """Used when an admin removes a listing. Shipped orders are left alone."""
    for order in Order.query.filter(
        Order.listing_id == listing.id, Order.status.in_((OrderStatus.OFFERED, OrderStatus.PENDING))
    ):
        order.status = OrderStatus.DECLINED if order.status == OrderStatus.OFFERED else OrderStatus.CANCELLED
        order.cancelled_by_id = admin_id


def _get_order_for_participant(order_id):
    """Buyers and sellers see only their own orders. Admins see all. Others get a 404."""
    order = db.get_or_404(Order, order_id)
    if current_user.role == Role.ADMIN:
        return order
    if current_user.id not in (order.buyer_id, order.seller_id):
        abort(404)
    return order


# Which status each action needs, which status it moves to, and who may do it.
TRANSITIONS = {
    "accept": (OrderStatus.OFFERED, OrderStatus.PENDING, "seller"),
    "decline": (OrderStatus.OFFERED, OrderStatus.DECLINED, "seller"),
    "ship": (OrderStatus.PENDING, OrderStatus.SHIPPED, "seller"),
    "complete": (OrderStatus.SHIPPED, OrderStatus.COMPLETED, "buyer"),
}


STALE_MESSAGE = "This order has already been updated."


def _back_to_order(order):
    """Used when an order has already moved on, e.g. a double click or back-button resubmit."""
    flash(STALE_MESSAGE, "info")
    return redirect(url_for("market.order_detail", order_id=order.id))


def _transition(order, action):
    """Return the new status if the action is allowed now, or None if the order already moved on.

    The wrong person still gets a 403, since that's a permissions problem, not a stale page.
    """
    needed, new_status, actor = TRANSITIONS[action]
    actor_id = order.seller_id if actor == "seller" else order.buyer_id
    if current_user.id != actor_id:
        abort(403)
    if order.status != needed:
        return None
    return new_status


# ---------- Buying ----------

def _buyable_listing(listing_id):
    listing = db.get_or_404(Listing, listing_id)
    if listing.status == ListingStatus.REMOVED:
        abort(404)
    return listing


@bp.route("/listings/<int:listing_id>/checkout", methods=["GET", "POST"])
@role_required(Role.BUYER)
def checkout(listing_id):
    listing = _buyable_listing(listing_id)
    form = PlaceOrderForm()

    if form.validate_on_submit():
        if not _claim_listing(listing.id):
            db.session.rollback()
            flash("Sorry, this item is no longer available.", "error")
            return redirect(url_for("market.listing_detail", listing_id=listing.id))

        db.session.refresh(listing)
        shipping = listing.shipping_fee or Decimal("0")
        order = Order(
            listing_id=listing.id,
            buyer_id=current_user.id,
            seller_id=listing.seller_id,
            kind=OrderKind.BUY,
            status=OrderStatus.PENDING,
            item_price=listing.price,
            shipping_fee=shipping,
            total=listing.price + shipping,
            payment_ref=new_payment_ref(),
        )
        db.session.add(order)
        db.session.flush()
        _decline_other_offers(listing.id, keep_order_id=order.id)
        db.session.commit()
        flash(f"Order placed. Demo payment reference {order.payment_ref}.", "success")
        return redirect(url_for("market.order_detail", order_id=order.id))

    if listing.status != ListingStatus.ACTIVE:
        flash("Sorry, this item is no longer available.", "error")
        return redirect(url_for("market.listing_detail", listing_id=listing.id))
    shipping = listing.shipping_fee or Decimal("0")
    return render_template(
        "orders/checkout.html", listing=listing, form=form, shipping=shipping, total=listing.price + shipping
    )


@bp.route("/listings/<int:listing_id>/offer", methods=["GET", "POST"])
@role_required(Role.BUYER)
def make_offer(listing_id):
    listing = _buyable_listing(listing_id)
    if listing.status != ListingStatus.ACTIVE:
        flash("This item isn't taking offers right now.", "error")
        return redirect(url_for("market.listing_detail", listing_id=listing.id))

    existing = Order.query.filter_by(
        listing_id=listing.id, buyer_id=current_user.id, status=OrderStatus.OFFERED
    ).first()
    if existing:
        flash("You already have an offer waiting on this item.", "info")
        return redirect(url_for("market.order_detail", order_id=existing.id))

    form = OfferForm()
    if form.validate_on_submit():
        if form.amount.data >= listing.price:
            form.amount.errors.append("An offer must be below the listed price. Use Buy now to pay the full price.")
        else:
            shipping = listing.shipping_fee or Decimal("0")
            order = Order(
                listing_id=listing.id,
                buyer_id=current_user.id,
                seller_id=listing.seller_id,
                kind=OrderKind.OFFER,
                status=OrderStatus.OFFERED,
                item_price=form.amount.data,
                shipping_fee=shipping,
                total=form.amount.data + shipping,
            )
            db.session.add(order)
            db.session.commit()
            flash("Offer sent. The seller can accept or decline it.", "success")
            return redirect(url_for("market.order_detail", order_id=order.id))

    return render_template("orders/offer.html", listing=listing, form=form)


# ---------- Status changes ----------

@bp.route("/orders/<int:order_id>/accept", methods=["POST"])
@role_required(Role.SELLER)
def accept_offer(order_id):
    order = _get_order_for_participant(order_id)
    new_status = _transition(order, "accept")
    if new_status is None:
        return _back_to_order(order)
    if not _claim_listing(order.listing_id):
        db.session.rollback()
        order.status = OrderStatus.DECLINED
        db.session.commit()
        flash("This item already has an open order, so the offer was declined.", "error")
        return redirect(url_for("market.order_detail", order_id=order.id))
    order.status = new_status
    order.payment_ref = new_payment_ref()
    _decline_other_offers(order.listing_id, keep_order_id=order.id)
    db.session.commit()
    flash("Offer accepted. Other offers on this item were declined.", "success")
    return redirect(url_for("market.order_detail", order_id=order.id))


@bp.route("/orders/<int:order_id>/<any(decline, ship, complete):action>", methods=["POST"])
@role_chosen_required
def update_order(order_id, action):
    order = _get_order_for_participant(order_id)
    new_status = _transition(order, action)
    if new_status is None:
        return _back_to_order(order)
    order.status = new_status
    if action == "complete":
        order.listing.status = ListingStatus.SOLD
    db.session.commit()
    messages = {
        "decline": "Offer declined.",
        "ship": "Marked as shipped. The buyer will confirm when it arrives.",
        "complete": "Order complete. You can now review the seller.",
    }
    flash(messages[action], "success")
    return redirect(url_for("market.order_detail", order_id=order.id))


@bp.route("/orders/<int:order_id>/cancel", methods=["POST"])
@role_chosen_required
def cancel_order(order_id):
    order = _get_order_for_participant(order_id)
    if current_user.id not in (order.buyer_id, order.seller_id):
        abort(403)
    if order.status == OrderStatus.OFFERED and current_user.id == order.buyer_id:
        order.status = OrderStatus.CANCELLED  # buyer withdraws the offer
    elif order.status == OrderStatus.PENDING:
        order.status = OrderStatus.CANCELLED
        _release_listing(order.listing)
    else:
        return _back_to_order(order)  # shipped, finished or already closed orders can't be cancelled
    order.cancelled_by_id = current_user.id
    db.session.commit()
    flash("Order cancelled.", "success")
    return redirect(url_for("market.order_detail", order_id=order.id))


# ---------- Reviews ----------

@bp.route("/orders/<int:order_id>/review", methods=["POST"])
@role_required(Role.BUYER)
def review_order(order_id):
    order = _get_order_for_participant(order_id)
    if order.buyer_id != current_user.id or order.status != OrderStatus.COMPLETED:
        abort(403)
    review = Review.query.filter_by(order_id=order.id).first()
    if review and review.status == ReviewStatus.REMOVED:
        abort(403)

    form = ReviewForm()
    if not form.validate_on_submit():
        flash("Pick a rating and write a review.", "error")
        return redirect(url_for("market.order_detail", order_id=order.id))

    if review is None:
        review = Review(seller_id=order.seller_id, buyer_id=order.buyer_id, order_id=order.id)
        db.session.add(review)
        message = "Review posted."
    else:
        message = "Review updated."
    review.rating = form.rating.data
    review.body = form.body.data
    db.session.commit()
    flash(message, "success")
    return redirect(url_for("market.order_detail", order_id=order.id))


# ---------- Pages ----------

@bp.route("/orders/<int:order_id>")
@role_chosen_required
def order_detail(order_id):
    order = _get_order_for_participant(order_id)
    review = Review.query.filter_by(order_id=order.id).first()
    review_form = None
    if (
        current_user.id == order.buyer_id
        and order.status == OrderStatus.COMPLETED
        and not (review and review.status == ReviewStatus.REMOVED)
    ):
        review_form = ReviewForm(obj=review) if review else ReviewForm()
    return render_template("orders/detail.html", order=order, review=review, review_form=review_form)


@bp.route("/orders")
@role_required(Role.BUYER)
def my_orders():
    orders = Order.query.filter_by(buyer_id=current_user.id).order_by(Order.created_at.desc(), Order.id.desc()).all()
    return render_template("orders/list.html", orders=orders, heading="Your orders", view="buyer")


@seller_bp.route("/sales")
@role_required(Role.SELLER)
def sales():
    orders = Order.query.filter_by(seller_id=current_user.id).order_by(Order.created_at.desc(), Order.id.desc()).all()
    waiting = sum(1 for o in orders if o.status in (OrderStatus.OFFERED, OrderStatus.PENDING))
    return render_template("orders/list.html", orders=orders, heading="Sales", view="seller", waiting=waiting)
