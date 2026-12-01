"""Photos attached to messages (seen by the conversation's two people and admins)
and to reports (seen only by admins). Storage is the in-memory test store."""
import io

import pytest

from app import db
from app.market.models import Message, Report, ReportPhoto
from app.storage import StorageError
from tests.test_market import PNG, app, client_for, listing_id, users  # noqa: F401  (fixtures)


def png(tag):
    return PNG + tag.encode()


def store(app):
    """Stored message and report photos (the listing fixture's own photo is left out)."""
    return {k: v for k, v in app.extensions["photo_storage"].objects.items() if not k.startswith("listings/")}


# ---------- Message photos ----------

def conversation_url(listing_id, buyer_id):
    return f"/messages/{listing_id}/{buyer_id}"


def send(c, listing_id, buyer_id, body="It arrived damaged.", photo=None):
    data = {"body": body}
    if photo is not None:
        data["photo"] = photo
    return c.post(conversation_url(listing_id, buyer_id), data=data, content_type="multipart/form-data")


@pytest.fixture
def photo_message(app, users, listing_id):
    """Bob (buyer) messages Sam (seller) with a photo. Returns (message id, photo URL)."""
    r = send(client_for(app, "bob"), listing_id, users["buyer"], photo=(io.BytesIO(png("dent")), "dent.png"))
    assert r.status_code == 302
    with app.app_context():
        message = Message.query.one()
        assert message.photo_object_name.startswith("messages/")
        return message.id, f"{conversation_url(listing_id, users['buyer'])}/photos/{message.id}"


def test_message_photo_is_stored_and_shown(app, users, listing_id, photo_message):
    message_id, photo_url = photo_message
    assert len(store(app)) == 1
    page = client_for(app, "sam").get(conversation_url(listing_id, users["buyer"])).data.decode()
    assert photo_url in page and "It arrived damaged." in page


@pytest.mark.parametrize("username,status", [("bob", 200), ("sam", 200), ("ada", 200), ("bea", 404), ("sue", 404)])
def test_only_the_conversation_and_admins_see_message_photos(app, users, photo_message, username, status):
    _, photo_url = photo_message
    r = client_for(app, username).get(photo_url)
    assert r.status_code == status
    if status == 200:
        assert r.data == png("dent")


def test_message_photo_url_must_match_its_conversation(app, users, listing_id, photo_message):
    message_id, _ = photo_message
    # Bea opens her own (empty) conversation on the same listing but asks for Bob's photo.
    wrong = f"{conversation_url(listing_id, users['buyer2'])}/photos/{message_id}"
    assert client_for(app, "bea").get(wrong).status_code == 404


def test_message_without_photo_still_works(app, users, listing_id):
    assert send(client_for(app, "bob"), listing_id, users["buyer"], body="Is it available?").status_code == 302
    with app.app_context():
        assert Message.query.one().photo_object_name is None
    assert store(app) == {}


def test_message_with_fake_image_is_rejected(app, users, listing_id):
    r = send(client_for(app, "bob"), listing_id, users["buyer"], photo=(io.BytesIO(b"not an image"), "evil.png"))
    assert b"evil.png isn&#39;t a valid" in r.data
    with app.app_context():
        assert Message.query.count() == 0


def test_message_photo_upload_failure(app, users, listing_id, monkeypatch):
    def broken_save(*args):
        raise StorageError("bucket unreachable")

    monkeypatch.setattr(app.extensions["photo_storage"], "save", broken_save)
    r = send(client_for(app, "bob"), listing_id, users["buyer"], photo=(io.BytesIO(png("x")), "x.png"))
    assert b"Couldn&#39;t save your photos" in r.data
    with app.app_context():
        assert Message.query.count() == 0


# ---------- Report photos ----------

def report(c, users, listing_id, tags=()):
    data = {
        "reason": "scam",
        "details": "Item arrived broken and the seller stopped replying.",
        "evidence_photos": [(io.BytesIO(png(t)), f"{t}.png") for t in tags],
    }
    return c.post(f"/report?user={users['seller']}&listing={listing_id}", data=data, content_type="multipart/form-data")


def only_report(app):
    with app.app_context():
        r = Report.query.one()
        return r.id, [p.id for p in r.photos]


def test_report_with_photos(app, users, listing_id):
    assert report(client_for(app, "bob"), users, listing_id, ["box", "crack"]).status_code == 302
    report_id, photo_ids = only_report(app)
    assert len(photo_ids) == 2 and len(store(app)) == 2

    ada = client_for(app, "ada")
    page = ada.get(f"/admin/reports/{report_id}").data.decode()
    assert "Photos from the reporter" in page
    for photo_id, tag in zip(photo_ids, ["box", "crack"]):
        url = f"/admin/reports/{report_id}/photos/{photo_id}"
        assert url in page
        assert ada.get(url).data == png(tag)


@pytest.mark.parametrize("username", ["bob", "sam", "bea"])
def test_report_photos_are_admin_only(app, users, listing_id, username):
    report(client_for(app, "bob"), users, listing_id, ["box"])
    report_id, [photo_id] = only_report(app)
    # Not even the reporter, and certainly not the reported seller.
    assert client_for(app, username).get(f"/admin/reports/{report_id}/photos/{photo_id}").status_code == 403


def test_report_photo_must_belong_to_the_report(app, users, listing_id):
    report(client_for(app, "bob"), users, listing_id, ["box"])
    report_id, [photo_id] = only_report(app)
    assert client_for(app, "ada").get(f"/admin/reports/{report_id + 1}/photos/{photo_id}").status_code == 404


def test_report_without_photos_still_works(app, users, listing_id):
    assert report(client_for(app, "bob"), users, listing_id).status_code == 302
    assert only_report(app)[1] == []


def test_report_more_than_three_photos_rejected(app, users, listing_id):
    r = report(client_for(app, "bob"), users, listing_id, ["1", "2", "3", "4"])
    assert b"up to 3 photos" in r.data
    with app.app_context():
        assert Report.query.count() == 0 and ReportPhoto.query.count() == 0
    assert store(app) == {}


def test_report_with_fake_image_rejected(app, users, listing_id):
    data = {"reason": "scam", "details": "Broken.", "evidence_photos": [(io.BytesIO(b"nope"), "evil.png")]}
    r = client_for(app, "bob").post(f"/report?user={users['seller']}&listing={listing_id}", data=data,
                                    content_type="multipart/form-data")
    assert b"evil.png isn&#39;t a valid" in r.data
    with app.app_context():
        assert Report.query.count() == 0
