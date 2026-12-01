from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user

from app import db
from app.market import seller_bp as bp
from app.market.forms import ListingForm
from app.market.models import Listing, ListingPhoto, ListingStatus, Message, Report
from app.market.order_models import Order
from app.market.permissions import role_required
from app.models import Role
from app.storage import StorageError, new_object_name, photos

BAD_IMAGE = "{name} isn't a valid JPG, PNG, or WebP image."
UPLOAD_FAILED = "Couldn't save your photos right now. Please try again."

# Check the file's first bytes, not just its name, so a renamed file can't pass as a photo.
IMAGE_SIGNATURES = {
    b"\xff\xd8\xff": "image/jpeg",
    b"\x89PNG\r\n\x1a\n": "image/png",
}


def _read_image(file_storage):
    data = file_storage.read()
    for signature, mimetype in IMAGE_SIGNATURES.items():
        if data.startswith(signature):
            return data, mimetype
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return data, "image/webp"
    return None, None


def _read_uploads(form):
    """Check every uploaded file's bytes. Returns [(data, mimetype)], or None after adding a form error."""
    images = []
    for upload in form.new_photos.data or []:
        data, mimetype = _read_image(upload)
        if data is None:
            form.new_photos.errors.append(BAD_IMAGE.format(name=upload.filename or "That file"))
            return None
        images.append((data, mimetype))
    return images


def _upload_photos(listing, images):
    """Upload images to storage and attach them after the listing's current photos.

    Returns the uploaded names so they can be deleted if the database save fails.
    If any upload fails, the ones already uploaded are deleted and StorageError is raised.
    """
    start = max((p.position for p in listing.photos), default=-1) + 1
    uploaded = []
    try:
        for offset, (data, mimetype) in enumerate(images):
            name = new_object_name("listings")
            photos().save(name, data, mimetype)
            uploaded.append(name)
            listing.photos.append(ListingPhoto(object_name=name, mimetype=mimetype, position=start + offset))
    except StorageError:
        for name in uploaded:
            photos().delete(name)
        raise
    return uploaded


def _commit_or_delete(uploaded):
    """Save to the database; if that fails, don't leave orphaned files in the bucket."""
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        for name in uploaded:
            photos().delete(name)
        raise


def _own_listing(listing_id):
    listing = db.get_or_404(Listing, listing_id)
    if listing.seller_id != current_user.id:
        abort(404)  # don't reveal other sellers' listings exist
    return listing


def _fill_listing(listing, form):
    listing.title = form.title.data
    listing.description = form.description.data
    listing.category = form.category.data
    listing.price = form.price.data
    listing.shipping_fee = form.shipping_fee.data
    listing.location = form.location.data


@bp.route("/")
@role_required(Role.SELLER)
def index():
    listings = Listing.query.filter_by(seller_id=current_user.id).order_by(Listing.created_at.desc()).all()
    return render_template("seller/index.html", listings=listings)


@bp.route("/listings/new", methods=["GET", "POST"])
@role_required(Role.SELLER)
def new_listing():
    form = ListingForm(require_photo=True)
    max_photos = current_app.config["MAX_LISTING_PHOTOS"]
    if form.validate_on_submit():
        images = _read_uploads(form)
        if images is not None and len(images) > max_photos:
            form.new_photos.errors.append(f"You can add up to {max_photos} photos.")
        elif images is not None:
            listing = Listing(seller_id=current_user.id)
            _fill_listing(listing, form)
            try:
                uploaded = _upload_photos(listing, images)
            except StorageError as e:
                current_app.logger.error("Photo upload failed: %s", e)
                form.new_photos.errors.append(UPLOAD_FAILED)
            else:
                db.session.add(listing)
                _commit_or_delete(uploaded)
                flash("Listing published.", "success")
                return redirect(url_for("market.listing_detail", listing_id=listing.id))
    return render_template("seller/listing_form.html", form=form, listing=None, max_photos=max_photos)


@bp.route("/listings/<int:listing_id>/edit", methods=["GET", "POST"])
@role_required(Role.SELLER)
def edit_listing(listing_id):
    listing = _own_listing(listing_id)
    if listing.status == ListingStatus.REMOVED:
        flash("A moderator removed this listing, so it can't be edited.", "error")
        return redirect(url_for("seller.index"))
    if listing.status != ListingStatus.ACTIVE:
        flash("This listing has an order, so it can't be edited.", "error")
        return redirect(url_for("seller.index"))

    form = ListingForm(obj=listing, require_photo=False)
    max_photos = current_app.config["MAX_LISTING_PHOTOS"]
    if form.validate_on_submit():
        images = _read_uploads(form)
        if images is not None:
            # Ticked "Remove" boxes. Only this listing's own photos can be removed.
            remove_ids = {int(v) for v in request.form.getlist("remove_photo") if v.isdigit()}
            to_remove = [p for p in listing.photos if p.id in remove_ids]
            # A listing from before the move to Cloud Storage has its one photo in the database.
            old_db_photo = bool(listing.image_data) and not listing.photos
            after = len(listing.photos) - len(to_remove) + len(images)

            if after > max_photos:
                form.new_photos.errors.append(f"A listing can have up to {max_photos} photos.")
            elif after == 0 and not old_db_photo:
                form.new_photos.errors.append("A listing needs at least one photo.")
            else:
                try:
                    uploaded = _upload_photos(listing, images)
                except StorageError as e:
                    current_app.logger.error("Photo upload failed: %s", e)
                    form.new_photos.errors.append(UPLOAD_FAILED)
                else:
                    if images and old_db_photo:
                        listing.image_data = listing.image_mimetype = None  # replaced by the new photos
                    removed_names = [p.object_name for p in to_remove]
                    for photo in to_remove:
                        listing.photos.remove(photo)
                    _fill_listing(listing, form)
                    _commit_or_delete(uploaded)
                    # Delete files only once the database no longer points at them.
                    for name in removed_names:
                        photos().delete(name)
                    flash("Listing saved.", "success")
                    return redirect(url_for("market.listing_detail", listing_id=listing.id))
    return render_template("seller/listing_form.html", form=form, listing=listing, max_photos=max_photos)


@bp.route("/listings/<int:listing_id>/delete", methods=["POST"])
@role_required(Role.SELLER)
def delete_listing(listing_id):
    listing = _own_listing(listing_id)
    # Keep listings that have messages, reports or orders so the history stays intact.
    has_history = (
        Message.query.filter_by(listing_id=listing.id).first() is not None
        or Report.query.filter_by(listing_id=listing.id).first() is not None
        or Order.query.filter_by(listing_id=listing.id).first() is not None
    )
    if has_history or listing.status == ListingStatus.REMOVED:
        flash("This listing has messages, reports or orders attached, so it can't be deleted.", "error")
        return redirect(url_for("seller.index"))
    photo_names = [p.object_name for p in listing.photos]
    db.session.delete(listing)  # its photo rows go with it
    db.session.commit()
    for name in photo_names:
        photos().delete(name)
    flash("Listing deleted.", "success")
    return redirect(url_for("seller.index"))
