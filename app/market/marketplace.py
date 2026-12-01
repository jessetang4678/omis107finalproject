from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_

from app import db
from app.decorators import role_chosen_required
from app.market import market_bp as bp
from app.market.forms import MarketFilterForm, MessageForm, ReportForm
from app.market.models import (
    Listing,
    ListingPhoto,
    ListingStatus,
    Message,
    Report,
    ReportPhoto,
    ReportStatus,
    Review,
    ReviewStatus,
)
from app.market.order_models import Order, OrderStatus
from app.market.permissions import role_required
from app.market.uploads import (
    UPLOAD_FAILED,
    commit_or_delete,
    image_response,
    read_uploads,
    serve_stored,
    upload_images,
)
from app.models import Role, User
from app.storage import StorageError

PER_PAGE = 12


def _can_see_listing(listing):
    """Removed listings are visible only to their seller and to admins."""
    if listing.status != ListingStatus.REMOVED:
        return True
    return current_user.role == Role.ADMIN or listing.seller_id == current_user.id


def _get_visible_listing(listing_id):
    listing = db.get_or_404(Listing, listing_id)
    if not _can_see_listing(listing):
        abort(404)
    return listing


# ---------- Marketplace ----------

@bp.route("/marketplace")
@role_chosen_required
def index():
    form = MarketFilterForm(request.args)
    # Pending listings stay visible, marked Pending, until the order completes or is cancelled.
    query = Listing.query.filter(Listing.status.in_((ListingStatus.ACTIVE, ListingStatus.PENDING)))

    if form.validate():
        if form.q.data:
            term = f"%{form.q.data}%"
            query = query.filter(or_(Listing.title.ilike(term), Listing.description.ilike(term)))
        if form.category.data:
            query = query.filter(Listing.category == form.category.data)
        if form.min_price.data is not None:
            query = query.filter(Listing.price >= form.min_price.data)
        if form.max_price.data is not None:
            query = query.filter(Listing.price <= form.max_price.data)
        if form.location.data:
            query = query.filter(Listing.location.ilike(f"%{form.location.data}%"))
        if form.no_shipping_fee.data:
            query = query.filter(or_(Listing.shipping_fee.is_(None), Listing.shipping_fee == 0))

    order = {
        "price_asc": Listing.price.asc(),
        "price_desc": Listing.price.desc(),
    }.get(form.sort.data, Listing.created_at.desc())
    page = query.order_by(order, Listing.id.desc()).paginate(per_page=PER_PAGE, error_out=False)

    # Keep the current filters when moving between pages.
    filter_args = {k: v for k, v in request.args.items() if k != "page" and v}
    return render_template("market/index.html", form=form, page=page, filter_args=filter_args)


@bp.route("/listings/<int:listing_id>")
@role_chosen_required
def listing_detail(listing_id):
    listing = _get_visible_listing(listing_id)
    my_order = None
    if current_user.role == Role.BUYER:
        # The buyer's newest open order or offer on this item, if any.
        my_order = (
            Order.query.filter(
                Order.listing_id == listing.id,
                Order.buyer_id == current_user.id,
                Order.status.in_(OrderStatus.OPEN),
            )
            .order_by(Order.created_at.desc())
            .first()
        )
    return render_template(
        "market/listing.html", listing=listing, seller_rating=_seller_rating(listing.seller_id), my_order=my_order
    )


def _serve_photo(photo):
    return serve_stored(photo.object_name, photo.mimetype)


# The bucket is private: photos are only reachable through these routes, which
# apply the same visibility rules as the listing page (removed listings stay hidden).

@bp.route("/listings/<int:listing_id>/image")
@role_chosen_required
def listing_image(listing_id):
    """The listing's cover photo: its first photo, or the old database photo."""
    listing = _get_visible_listing(listing_id)
    if listing.photos:
        return _serve_photo(listing.photos[0])
    if listing.image_data:
        return image_response(listing.image_data, listing.image_mimetype)
    abort(404)


@bp.route("/listings/<int:listing_id>/photos/<int:photo_id>")
@role_chosen_required
def listing_photo(listing_id, photo_id):
    listing = _get_visible_listing(listing_id)
    photo = db.get_or_404(ListingPhoto, photo_id)
    if photo.listing_id != listing.id:
        abort(404)
    return _serve_photo(photo)


# ---------- Seller profiles and reviews ----------

def _seller_rating(seller_id):
    avg, count = (
        db.session.query(func.avg(Review.rating), func.count(Review.id))
        .filter(Review.seller_id == seller_id, Review.status == ReviewStatus.ACTIVE)
        .one()
    )
    return {"average": round(float(avg), 1) if avg else None, "count": count}


def _get_seller(seller_id):
    seller = db.get_or_404(User, seller_id)
    if seller.role != Role.SELLER:
        abort(404)
    return seller


@bp.route("/sellers/<int:seller_id>")
@role_chosen_required
def seller_profile(seller_id):
    seller = _get_seller(seller_id)
    listings = (
        Listing.query.filter_by(seller_id=seller.id, status=ListingStatus.ACTIVE)
        .order_by(Listing.created_at.desc())
        .all()
    )
    reviews_q = Review.query.filter_by(seller_id=seller.id)
    if current_user.role != Role.ADMIN:
        reviews_q = reviews_q.filter_by(status=ReviewStatus.ACTIVE)
    reviews = reviews_q.order_by(Review.created_at.desc()).all()

    return render_template(
        "market/seller.html",
        seller=seller,
        listings=listings,
        reviews=reviews,
        rating=_seller_rating(seller.id),
    )


# ---------- Messages ----------

def _conversation_access(listing, buyer):
    """Only the buyer and the listing's seller can use a conversation. Admins can read it."""
    if current_user.id == buyer.id and current_user.role == Role.BUYER:
        return "participant"
    if current_user.id == listing.seller_id:
        return "participant"
    if current_user.role == Role.ADMIN:
        return "read_only"
    return None


@bp.route("/messages")
@role_required(Role.BUYER, Role.SELLER)
def inbox():
    if current_user.role == Role.BUYER:
        messages_q = Message.query.filter(Message.buyer_id == current_user.id)
    else:
        messages_q = Message.query.join(Listing, Message.listing_id == Listing.id).filter(
            Listing.seller_id == current_user.id
        )
    # Newest message first, then keep one entry per conversation.
    conversations = {}
    for msg in messages_q.order_by(Message.created_at.desc(), Message.id.desc()).all():
        conversations.setdefault((msg.listing_id, msg.buyer_id), msg)
    return render_template("market/inbox.html", conversations=list(conversations.values()))


@bp.route("/messages/<int:listing_id>/<int:buyer_id>", methods=["GET", "POST"])
@role_chosen_required
def conversation(listing_id, buyer_id):
    listing = db.get_or_404(Listing, listing_id)
    buyer = db.get_or_404(User, buyer_id)
    access = _conversation_access(listing, buyer)
    if access is None or buyer.role != Role.BUYER:
        abort(404)

    messages = (
        Message.query.filter_by(listing_id=listing.id, buyer_id=buyer.id)
        .order_by(Message.created_at.asc(), Message.id.asc())
        .all()
    )

    # Buyers can start a conversation only on an active listing.
    # Sellers can only reply to a conversation a buyer already started.
    can_send = access == "participant" and (
        (current_user.id == buyer.id and listing.status == ListingStatus.ACTIVE)
        or (current_user.id == listing.seller_id and messages)
    )
    form = MessageForm()
    if request.method == "POST":
        if not can_send:
            abort(403)
        if form.validate_on_submit():
            images = read_uploads(form.photo)
            if images is not None:
                message = Message(listing_id=listing.id, buyer_id=buyer.id, sender_id=current_user.id, body=form.body.data)
                try:
                    uploaded = upload_images(images, "messages")
                except StorageError as e:
                    current_app.logger.error("Message photo upload failed: %s", e)
                    form.photo.errors.append(UPLOAD_FAILED)
                else:
                    if uploaded:
                        message.photo_object_name, message.photo_mimetype = uploaded[0]
                    db.session.add(message)
                    commit_or_delete([name for name, _ in uploaded])
                    return redirect(url_for("market.conversation", listing_id=listing.id, buyer_id=buyer.id))

    other_user = listing.seller if current_user.id == buyer.id else buyer
    return render_template(
        "market/conversation.html",
        listing=listing,
        buyer=buyer,
        other_user=other_user,
        messages=messages,
        form=form,
        can_send=can_send,
        read_only=access == "read_only",
    )


@bp.route("/messages/<int:listing_id>/<int:buyer_id>/photos/<int:message_id>")
@role_chosen_required
def message_photo(listing_id, buyer_id, message_id):
    """A message's photo: only for the conversation's buyer and seller, plus admins."""
    listing = db.get_or_404(Listing, listing_id)
    buyer = db.get_or_404(User, buyer_id)
    if _conversation_access(listing, buyer) is None or buyer.role != Role.BUYER:
        abort(404)
    message = db.get_or_404(Message, message_id)
    if message.listing_id != listing.id or message.buyer_id != buyer.id or not message.photo_object_name:
        abort(404)
    if message.is_removed and current_user.role != Role.ADMIN:
        abort(404)  # removed by a moderator: only admins can still see it
    return serve_stored(message.photo_object_name, message.photo_mimetype)


# ---------- Reports ----------

@bp.route("/report", methods=["GET", "POST"])
@role_required(Role.BUYER, Role.SELLER)
def report():
    """Report a user, optionally about one of their listings, reviews, or messages.

    Query string: user=<id>, plus optional listing=<id>, review=<id>, or message=<id>.
    """
    target = db.get_or_404(User, request.args.get("user", type=int))
    if target.id == current_user.id or target.role == Role.ADMIN:
        abort(404)

    listing = review = message = None
    if request.args.get("message"):
        message = db.get_or_404(Message, request.args.get("message", type=int))
        # Only a message the other person sent, in a conversation you're part of.
        in_conversation = current_user.id in (message.buyer_id, message.listing.seller_id)
        if message.sender_id != target.id or not in_conversation or message.is_removed:
            abort(404)
    if request.args.get("listing"):
        listing = db.get_or_404(Listing, request.args.get("listing", type=int))
        if listing.seller_id != target.id or not _can_see_listing(listing):
            abort(404)
    if request.args.get("review"):
        review = db.get_or_404(Review, request.args.get("review", type=int))
        if review.buyer_id != target.id or review.status != ReviewStatus.ACTIVE:
            abort(404)

    form = ReportForm()
    if form.validate_on_submit():
        duplicate = Report.query.filter_by(
            reporter_id=current_user.id,
            target_user_id=target.id,
            listing_id=listing.id if listing else None,
            review_id=review.id if review else None,
            message_id=message.id if message else None,
            status=ReportStatus.OPEN,
        ).first()
        if duplicate:
            flash("You already reported this. A moderator will review it.", "info")
            return redirect(url_for("market.index"))
        images = read_uploads(form.evidence_photos)
        max_photos = current_app.config["MAX_REPORT_PHOTOS"]
        if images is not None and len(images) > max_photos:
            form.evidence_photos.errors.append(f"You can attach up to {max_photos} photos.")
        elif images is not None:
            new_report = Report(
                reporter_id=current_user.id,
                target_user_id=target.id,
                listing_id=listing.id if listing else None,
                review_id=review.id if review else None,
                message_id=message.id if message else None,
                reason=form.reason.data,
                details=form.details.data,
            )
            try:
                uploaded = upload_images(images, "reports")
            except StorageError as e:
                current_app.logger.error("Report photo upload failed: %s", e)
                form.evidence_photos.errors.append(UPLOAD_FAILED)
            else:
                for position, (name, mimetype) in enumerate(uploaded):
                    new_report.photos.append(ReportPhoto(object_name=name, mimetype=mimetype, position=position))
                db.session.add(new_report)
                commit_or_delete([name for name, _ in uploaded])
                flash("Report sent. A moderator will review it.", "success")
                return redirect(url_for("market.index"))

    return render_template(
        "market/report.html", form=form, target=target, listing=listing, review=review, message=message
    )
