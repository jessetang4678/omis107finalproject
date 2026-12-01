"""Listing photos in storage: gallery uploads, editing, permissions, and moving old photos.

Tests use the in-memory store (app.storage.MemoryStorage), never Google Cloud.
"""
import io

import pytest

import app as app_module
from app import create_app, db
from app.market.models import Listing, ListingPhoto, ListingStatus
from app.storage import StorageError
from config import Config
from tests.test_market import PNG, app, client_for, listing_data, users  # noqa: F401  (fixtures)


def png(tag):
    """A distinct fake PNG per photo, so tests can tell them apart."""
    return PNG + tag.encode()


def files(*tags):
    return [(io.BytesIO(png(t)), f"{t}.png") for t in tags]


def store(app):
    return app.extensions["photo_storage"].objects


def new_listing(c, *tags):
    return c.post("/seller/listings/new", data=listing_data(new_photos=files(*tags)), content_type="multipart/form-data")


def edit(c, listing_id, add=(), remove=()):
    data = listing_data(new_photos=files(*add) if add else (io.BytesIO(b""), ""))
    data["remove_photo"] = [str(i) for i in remove]
    return c.post(f"/seller/listings/{listing_id}/edit", data=data, content_type="multipart/form-data")


def only_listing(app):
    with app.app_context():
        listing = Listing.query.one()
        return listing.id, [(p.id, p.object_name) for p in listing.photos]


# ---------- Creating a gallery ----------

def test_gallery_upload_stores_photos_in_order(app, users):
    sam = client_for(app, "sam")
    assert new_listing(sam, "one", "two", "three").status_code == 302
    listing_id, photos = only_listing(app)
    assert len(photos) == 3 and len(store(app)) == 3
    # Only the name is in the database; the bytes are in storage.
    assert all(name.startswith("listings/") for _, name in photos)
    with app.app_context():
        assert db.session.get(Listing, listing_id).image_data is None

    bob = client_for(app, "bob")
    assert bob.get(f"/listings/{listing_id}/image").data == png("one")  # cover is the first photo
    for (photo_id, _), tag in zip(photos, ["one", "two", "three"]):
        r = bob.get(f"/listings/{listing_id}/photos/{photo_id}")
        assert r.data == png(tag) and r.mimetype == "image/png"
    page = bob.get(f"/listings/{listing_id}").data.decode()
    assert all(f"/listings/{listing_id}/photos/{pid}" in page for pid, _ in photos)


def test_listing_page_opens_photos_in_a_popup(app, users):
    new_listing(client_for(app, "sam"), "one", "two")
    listing_id, photos = only_listing(app)
    page = client_for(app, "bob").get(f"/listings/{listing_id}").data.decode()
    assert '<dialog class="lightbox" id="photo-viewer"' in page
    assert "js/gallery.js" in page
    assert 'target="_blank"' not in page, "photos no longer open in a new tab"
    # The cover plus one link per thumbnail, each pointing at the full-size photo.
    assert page.count("data-gallery-photo") == 3
    for photo_id, _ in photos:
        assert f'href="/listings/{listing_id}/photos/{photo_id}" data-gallery-photo' in page
    assert client_for(app, "bob").get("/static/js/gallery.js").status_code == 200


def test_more_than_five_photos_rejected(app, users):
    r = new_listing(client_for(app, "sam"), "1", "2", "3", "4", "5", "6")
    assert b"up to 5 photos" in r.data
    with app.app_context():
        assert Listing.query.count() == 0
    assert store(app) == {}


def test_one_bad_file_rejects_the_whole_upload(app, users):
    data = listing_data(new_photos=files("good") + [(io.BytesIO(b"not an image"), "evil.png")])
    r = client_for(app, "sam").post("/seller/listings/new", data=data, content_type="multipart/form-data")
    assert b"evil.png isn&#39;t a valid" in r.data
    with app.app_context():
        assert Listing.query.count() == 0
    assert store(app) == {}


def test_upload_failure_shows_error_and_leaves_nothing_behind(app, users, monkeypatch):
    backend = app.extensions["photo_storage"]
    real_save, calls = backend.save, []

    def flaky_save(name, data, mimetype):
        calls.append(name)
        if len(calls) == 2:
            raise StorageError("bucket unreachable")
        real_save(name, data, mimetype)

    monkeypatch.setattr(backend, "save", flaky_save)
    r = new_listing(client_for(app, "sam"), "one", "two")
    assert b"Couldn&#39;t save your photos" in r.data
    with app.app_context():
        assert Listing.query.count() == 0
    assert store(app) == {}, "the first photo, already uploaded, is deleted again"


# ---------- Editing ----------

def test_edit_removes_and_adds_photos(app, users):
    sam = client_for(app, "sam")
    new_listing(sam, "one", "two")
    listing_id, [(first_id, first_name), (second_id, _)] = only_listing(app)
    form_page = sam.get(f"/seller/listings/{listing_id}/edit").data.decode()
    assert f'name="remove_photo" value="{first_id}"' in form_page and "(cover)" in form_page

    assert edit(sam, listing_id, add=["three"], remove=[first_id]).status_code == 302
    _, photos = only_listing(app)
    assert [pid for pid, _ in photos][0] == second_id and len(photos) == 2
    assert first_name not in store(app), "removed photo is deleted from storage"
    assert client_for(app, "bob").get(f"/listings/{listing_id}/image").data == png("two")


def test_edit_cant_remove_every_photo(app, users):
    sam = client_for(app, "sam")
    new_listing(sam, "one")
    listing_id, [(photo_id, name)] = only_listing(app)
    assert b"needs at least one photo" in edit(sam, listing_id, remove=[photo_id]).data
    assert name in store(app)


def test_edit_cant_go_over_five(app, users):
    sam = client_for(app, "sam")
    new_listing(sam, "1", "2", "3", "4")
    listing_id, _ = only_listing(app)
    assert b"up to 5 photos" in edit(sam, listing_id, add=["5", "6"]).data
    assert len(only_listing(app)[1]) == 4


def test_cant_remove_another_listings_photo(app, users):
    sam, sue = client_for(app, "sam"), client_for(app, "sue")
    new_listing(sam, "sams")
    new_listing(sue, "sues")
    with app.app_context():
        sams_listing = Listing.query.filter_by(seller_id=users["seller"]).one()
        sues_listing = Listing.query.filter_by(seller_id=users["seller2"]).one()
        sams_photo, sues_photo = sams_listing.photos[0].id, sues_listing.photos[0].id
        sams_id = sams_listing.id
    # Sam ticks Sue's photo id on his own listing's edit form: ignored.
    edit(sam, sams_id, add=["extra"], remove=[sues_photo])
    with app.app_context():
        assert db.session.get(ListingPhoto, sues_photo) is not None
        assert db.session.get(ListingPhoto, sams_photo) is not None


def test_deleting_a_listing_deletes_its_photos(app, users):
    sam = client_for(app, "sam")
    new_listing(sam, "one", "two")
    listing_id, _ = only_listing(app)
    sam.post(f"/seller/listings/{listing_id}/delete")
    with app.app_context():
        assert Listing.query.count() == 0 and ListingPhoto.query.count() == 0
    assert store(app) == {}


# ---------- Who can see photos ----------

def test_removed_listing_photos_hidden_from_buyers(app, users):
    new_listing(client_for(app, "sam"), "one")
    listing_id, [(photo_id, _)] = only_listing(app)
    with app.app_context():
        db.session.get(Listing, listing_id).status = ListingStatus.REMOVED
        db.session.commit()
    url = f"/listings/{listing_id}/photos/{photo_id}"
    assert client_for(app, "bob").get(url).status_code == 404
    assert client_for(app, "bob").get(f"/listings/{listing_id}/image").status_code == 404
    assert client_for(app, "sam").get(url).status_code == 200
    assert client_for(app, "ada").get(url).status_code == 200


def test_photo_must_belong_to_the_listing_in_the_url(app, users):
    new_listing(client_for(app, "sam"), "sams")
    new_listing(client_for(app, "sue"), "sues")
    with app.app_context():
        a, b = Listing.query.order_by(Listing.id).all()
        a_id, b_photo = a.id, b.photos[0].id
    assert client_for(app, "bob").get(f"/listings/{a_id}/photos/{b_photo}").status_code == 404


def test_photos_require_login(app, users):
    new_listing(client_for(app, "sam"), "one")
    listing_id, [(photo_id, _)] = only_listing(app)
    r = app.test_client().get(f"/listings/{listing_id}/photos/{photo_id}")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


# ---------- Listings from before the move ----------

@pytest.fixture
def old_listing(app, users):
    """A listing whose only photo is still in the database."""
    with app.app_context():
        listing = Listing(seller_id=users["seller"], title="Old lamp", description="From before.", category="home",
                          price=10, location="San Jose, CA", image_data=png("old"), image_mimetype="image/png")
        db.session.add(listing)
        db.session.commit()
        return listing.id


def test_old_database_photo_still_shows(app, users, old_listing):
    bob = client_for(app, "bob")
    assert bob.get(f"/listings/{old_listing}/image").data == png("old")
    page = bob.get(f"/listings/{old_listing}").data.decode()
    assert f'href="/listings/{old_listing}/image" data-gallery-photo' in page  # popup works for it too


def test_move_command_copies_old_photos_once(app, users, old_listing):
    runner = app.test_cli_runner()
    assert "Moved 1 photo" in runner.invoke(args=["move-photos-to-gcs"]).output
    assert "Moved 0 photo" in runner.invoke(args=["move-photos-to-gcs"]).output  # safe to run again
    with app.app_context():
        listing = db.session.get(Listing, old_listing)
        assert len(listing.photos) == 1
        assert listing.image_data == png("old"), "kept unless --clear-db-copies is given"
    assert list(store(app).values()) == [(png("old"), "image/png")]
    assert client_for(app, "bob").get(f"/listings/{old_listing}/image").data == png("old")

    assert "Cleared 1 database copies" in runner.invoke(args=["move-photos-to-gcs", "--clear-db-copies"]).output
    with app.app_context():
        assert db.session.get(Listing, old_listing).image_data is None
    assert client_for(app, "bob").get(f"/listings/{old_listing}/image").data == png("old")


def test_new_photos_replace_an_old_database_photo(app, users, old_listing):
    edit(client_for(app, "sam"), old_listing, add=["new"])
    with app.app_context():
        listing = db.session.get(Listing, old_listing)
        assert listing.image_data is None and len(listing.photos) == 1
    assert client_for(app, "bob").get(f"/listings/{old_listing}/image").data == png("new")


def test_edit_old_listing_without_new_photos_keeps_it(app, users, old_listing):
    assert edit(client_for(app, "sam"), old_listing).status_code == 302
    with app.app_context():
        assert db.session.get(Listing, old_listing).image_data == png("old")


# ---------- Configuration ----------

def test_cloud_run_requires_a_bucket(monkeypatch):
    monkeypatch.setattr(app_module, "ON_CLOUD_RUN", True)

    class NoBucket(Config):
        SECRET_KEY = "a-real-secret"
        GCS_BUCKET = None
        SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"

    with pytest.raises(RuntimeError, match="GCS_BUCKET"):
        create_app(NoBucket)
