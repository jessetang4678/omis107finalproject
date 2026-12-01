"""Reporting a single message, and admins removing messages."""
import io

import pytest

from app import db
from app.market.models import Message, ModerationNote, Report, ReportStatus
from tests.test_market import PNG, app, client_for, listing_id, users  # noqa: F401  (fixtures)

PLACEHOLDER = "This message was removed by a moderator."


def conv_url(listing_id, buyer_id):
    return f"/messages/{listing_id}/{buyer_id}"


@pytest.fixture
def rude_message(app, users, listing_id):
    """Sam (seller) replies to Bob (buyer) with an abusive message and a photo."""
    bob, sam = client_for(app, "bob"), client_for(app, "sam")
    bob.post(conv_url(listing_id, users["buyer"]), data={"body": "Is this available?"})
    sam.post(conv_url(listing_id, users["buyer"]), data={"body": "Rude insult here", "photo": (io.BytesIO(PNG), "x.png")},
             content_type="multipart/form-data")
    with app.app_context():
        return Message.query.filter_by(sender_id=users["seller"]).one().id


def report_message(c, user_id, message_id, reason="harassment"):
    return c.post(f"/report?user={user_id}&message={message_id}", data={"reason": reason, "details": "Abusive."})


def resolve(c, report_id, outcome, remove_content=False):
    data = {"outcome": outcome, "note": "Abusive language.", "ban_days": ""}
    if remove_content:
        data["remove_content"] = "y"
    return c.post(f"/admin/reports/{report_id}", data=data)


def only_report_id(app):
    with app.app_context():
        return Report.query.one().id


def is_removed(app, message_id):
    with app.app_context():
        return db.session.get(Message, message_id).is_removed


# ---------- Reporting a message ----------

def test_report_link_only_on_the_other_persons_messages(app, users, listing_id, rude_message):
    page = client_for(app, "bob").get(conv_url(listing_id, users["buyer"])).data.decode()
    assert f"message={rude_message}" in page
    assert page.count("Report message") == 1  # not on Bob's own message


def test_buyer_reports_a_message(app, users, rude_message):
    bob = client_for(app, "bob")
    assert b"About their message" in bob.get(f"/report?user={users['seller']}&message={rude_message}").data
    assert report_message(bob, users["seller"], rude_message).status_code == 302
    with app.app_context():
        assert Report.query.one().message_id == rude_message


def test_cant_report_a_message_you_cant_see(app, users, rude_message):
    # Bea isn't in Bob and Sam's conversation.
    assert report_message(client_for(app, "bea"), users["seller"], rude_message).status_code == 404


def test_message_must_be_from_the_reported_user(app, users, listing_id, rude_message):
    with app.app_context():
        bobs_message = Message.query.filter_by(sender_id=users["buyer"]).one().id
    # Sam tries to report Bob, attaching Sam's own message.
    assert report_message(client_for(app, "sam"), users["buyer"], rude_message).status_code == 404
    # Bob can't report himself over his own message.
    assert report_message(client_for(app, "bob"), users["buyer"], bobs_message).status_code == 404


# ---------- Removing through a report ----------

def test_remove_content_only_hides_the_message(app, users, listing_id, rude_message):
    report_message(client_for(app, "bob"), users["seller"], rude_message)
    ada = client_for(app, "ada")
    assert b"Rude insult here" in ada.get(f"/admin/reports/{only_report_id(app)}").data
    assert resolve(ada, only_report_id(app), "content_only").status_code == 302
    assert is_removed(app, rude_message)

    photo_url = f"{conv_url(listing_id, users['buyer'])}/photos/{rude_message}"
    for name in ["bob", "sam"]:
        c = client_for(app, name)
        page = c.get(conv_url(listing_id, users["buyer"])).data.decode()
        assert PLACEHOLDER in page and "Rude insult here" not in page
        assert "Is this available?" in page  # other messages untouched
        assert c.get(photo_url).status_code == 404

    # Admins still see the original, marked as removed.
    admin_page = ada.get(conv_url(listing_id, users["buyer"])).data.decode()
    assert "Rude insult here" in admin_page and "Removed by a moderator" in admin_page
    assert ada.get(photo_url).status_code == 200


def test_warning_with_remove_content_also_removes_the_message(app, users, rude_message):
    report_message(client_for(app, "bob"), users["seller"], rude_message)
    resolve(client_for(app, "ada"), only_report_id(app), "warning", remove_content=True)
    assert is_removed(app, rude_message)


def test_warning_alone_keeps_the_message(app, users, rude_message):
    report_message(client_for(app, "bob"), users["seller"], rude_message)
    resolve(client_for(app, "ada"), only_report_id(app), "warning")
    assert not is_removed(app, rude_message)


def test_removed_message_cant_be_reported_again(app, users, rude_message):
    report_message(client_for(app, "bob"), users["seller"], rude_message)
    resolve(client_for(app, "ada"), only_report_id(app), "content_only")
    assert report_message(client_for(app, "bob"), users["seller"], rude_message).status_code == 404


# ---------- Reports with nothing to remove ----------

def test_content_only_not_offered_without_content(app, users):
    client_for(app, "bob").post(f"/report?user={users['seller']}", data={"reason": "scam", "details": "Shady."})
    report_id = only_report_id(app)
    ada = client_for(app, "ada")
    page = ada.get(f"/admin/reports/{report_id}").data.decode()
    assert 'value="content_only"' not in page and "no content to remove" in page
    # Posting it anyway is rejected, and the report stays open.
    resolve(ada, report_id, "content_only")
    with app.app_context():
        assert db.session.get(Report, report_id).status == ReportStatus.OPEN


# ---------- Direct removal by an admin ----------

def test_admin_removes_a_message_directly(app, users, listing_id, rude_message):
    ada = client_for(app, "ada")
    assert f"/admin/messages/{rude_message}/remove" in ada.get(conv_url(listing_id, users["buyer"])).data.decode()
    r = ada.post(f"/admin/messages/{rude_message}/remove")
    assert r.status_code == 302 and conv_url(listing_id, users["buyer"]) in r.headers["Location"]
    assert is_removed(app, rude_message)
    with app.app_context():
        note = ModerationNote.query.one()
        assert note.target_user_id == users["seller"] and f"#{rude_message}" in note.body


@pytest.mark.parametrize("username", ["bob", "sam", "bea"])
def test_only_admins_can_remove_messages(app, users, rude_message, username):
    assert client_for(app, username).post(f"/admin/messages/{rude_message}/remove").status_code == 403
    assert not is_removed(app, rude_message)
