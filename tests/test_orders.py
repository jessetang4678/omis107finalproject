"""Checkout, offers, order statuses, order history and order-based reviews."""
import io
import re
from decimal import Decimal

import pytest

from app import create_app, db
from app.market.models import Listing, ListingStatus, Review, ReviewStatus
from app.market.order_models import Order, OrderStatus
from app.models import Role, User
from config import TestConfig

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def app():
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
    yield app
    with app.app_context():
        db.drop_all()


def make_user(app, username, role):
    with app.app_context():
        user = User(username=username, display_name=username.title(), password="password123")
        user.role = role
        db.session.add(user)
        db.session.commit()
        return user.id


def client_for(app, username):
    c = app.test_client()
    c.post("/login", data={"username": username, "password": "password123"})
    return c


@pytest.fixture
def users(app):
    return {
        "buyer": make_user(app, "bob", Role.BUYER),
        "buyer2": make_user(app, "bea", Role.BUYER),
        "seller": make_user(app, "sam", Role.SELLER),
        "seller2": make_user(app, "sue", Role.SELLER),
        "admin": make_user(app, "ada", Role.ADMIN),
    }


@pytest.fixture
def listing_id(app, users):
    resp = client_for(app, "sam").post(
        "/seller/listings/new",
        data={
            "title": "Desk lamp", "description": "Works great.", "category": "home",
            "price": "40.00", "shipping_fee": "5.00", "location": "San Jose, CA",
            "new_photos": (io.BytesIO(PNG), "lamp.png"),
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code == 302
    with app.app_context():
        return Listing.query.one().id


def listing_status(app, listing_id):
    with app.app_context():
        return db.session.get(Listing, listing_id).status


def only_order(app):
    with app.app_context():
        order = Order.query.one()
        db.session.expunge(order)
        return order


def buy(client, listing_id):
    return client.post(f"/listings/{listing_id}/checkout")


def completed_order(app, listing_id):
    """Run a full buy-now order to completion. Returns the order id."""
    buy(client_for(app, "bob"), listing_id)
    order_id = only_order(app).id
    client_for(app, "sam").post(f"/orders/{order_id}/ship")
    client_for(app, "bob").post(f"/orders/{order_id}/complete")
    return order_id


# ---------- Buy now ----------

def test_checkout_page_shows_summary_without_card_fields(app, users, listing_id):
    page = client_for(app, "bob").get(f"/listings/{listing_id}/checkout").get_data(as_text=True)
    assert "$45.00" in page and "Demo payment, no card is charged" in page
    # No payment fields of any kind are collected.
    assert "cvv" not in page.lower() and 'name="card' not in page and 'type="number"' not in page


def test_buy_now_creates_pending_order_with_copied_prices(app, users, listing_id):
    resp = buy(client_for(app, "bob"), listing_id)
    assert resp.status_code == 302
    order = only_order(app)
    assert order.status == OrderStatus.PENDING
    assert order.item_price == Decimal("40.00") and order.shipping_fee == Decimal("5.00")
    assert order.total == Decimal("45.00")
    assert re.fullmatch(r"SIM-[0-9A-F]{6}", order.payment_ref)
    assert listing_status(app, listing_id) == ListingStatus.PENDING


def test_second_buyer_cannot_buy_pending_item(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    resp = buy(client_for(app, "bea"), listing_id)
    assert resp.status_code == 302
    with app.app_context():
        assert Order.query.count() == 1


def test_price_edit_after_order_does_not_change_order(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    with app.app_context():
        db.session.get(Listing, listing_id).price = Decimal("999.00")
        db.session.commit()
    assert only_order(app).total == Decimal("45.00")


def test_seller_cannot_edit_pending_listing(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    resp = client_for(app, "sam").get(f"/seller/listings/{listing_id}/edit")
    assert resp.status_code == 302


def test_only_buyers_can_checkout(app, users, listing_id):
    assert buy(client_for(app, "sam"), listing_id).status_code == 403
    assert buy(client_for(app, "ada"), listing_id).status_code == 403


def test_pending_listing_shows_as_pending_in_marketplace(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    page = client_for(app, "bea").get("/marketplace").get_data(as_text=True)
    assert "Desk lamp" in page and "Pending" in page


# ---------- Full status flow ----------

def test_full_flow_ship_then_complete_marks_sold(app, users, listing_id):
    order_id = completed_order(app, listing_id)
    with app.app_context():
        assert db.session.get(Order, order_id).status == OrderStatus.COMPLETED
    assert listing_status(app, listing_id) == ListingStatus.SOLD
    assert b"Desk lamp" not in client_for(app, "bea").get("/marketplace").data


def test_wrong_person_or_wrong_order_of_steps_is_rejected(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    order_id = only_order(app).id
    # Buyer can't ship, and nothing can be completed before it ships.
    assert client_for(app, "bob").post(f"/orders/{order_id}/ship").status_code == 403
    resp = client_for(app, "bob").post(f"/orders/{order_id}/complete")
    assert resp.status_code == 302 and resp.headers["Location"].endswith(f"/orders/{order_id}")
    assert only_order(app).status == OrderStatus.PENDING
    # Seller can't confirm delivery for the buyer.
    client_for(app, "sam").post(f"/orders/{order_id}/ship")
    assert client_for(app, "sam").post(f"/orders/{order_id}/complete").status_code == 403


def test_cancel_pending_order_relists_item(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    order_id = only_order(app).id
    client_for(app, "sam").post(f"/orders/{order_id}/cancel")
    assert only_order(app).status == OrderStatus.CANCELLED
    assert listing_status(app, listing_id) == ListingStatus.ACTIVE


def test_cannot_cancel_after_shipping(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    order_id = only_order(app).id
    client_for(app, "sam").post(f"/orders/{order_id}/ship")
    resp = client_for(app, "bob").post(f"/orders/{order_id}/cancel", follow_redirects=True)
    assert "This order has already been updated." in resp.get_data(as_text=True)
    assert only_order(app).status == OrderStatus.SHIPPED


def test_double_click_ship_shows_message_instead_of_error(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    order_id = only_order(app).id
    sam = client_for(app, "sam")
    sam.post(f"/orders/{order_id}/ship")
    resp = sam.post(f"/orders/{order_id}/ship", follow_redirects=True)
    assert resp.status_code == 200
    assert "This order has already been updated." in resp.get_data(as_text=True)
    assert only_order(app).status == OrderStatus.SHIPPED


# ---------- Offers ----------

def test_offer_must_be_below_listed_price(app, users, listing_id):
    bob = client_for(app, "bob")
    page = bob.post(f"/listings/{listing_id}/offer", data={"amount": "40.00"}).get_data(as_text=True)
    assert "below the listed price" in page
    bob.post(f"/listings/{listing_id}/offer", data={"amount": "-3"})
    with app.app_context():
        assert Order.query.count() == 0


def test_offer_accept_reserves_item_and_declines_others(app, users, listing_id):
    client_for(app, "bob").post(f"/listings/{listing_id}/offer", data={"amount": "30.00"})
    client_for(app, "bea").post(f"/listings/{listing_id}/offer", data={"amount": "25.00"})
    assert listing_status(app, listing_id) == ListingStatus.ACTIVE
    with app.app_context():
        bob_offer = Order.query.filter_by(buyer_id=users["buyer"]).one()
        assert bob_offer.total == Decimal("35.00")
        bob_id = bob_offer.id
    client_for(app, "sam").post(f"/orders/{bob_id}/accept")
    with app.app_context():
        statuses = {o.buyer_id: o.status for o in Order.query.all()}
        assert statuses[users["buyer"]] == OrderStatus.PENDING
        assert statuses[users["buyer2"]] == OrderStatus.DECLINED
        assert db.session.get(Order, bob_id).payment_ref.startswith("SIM-")
    assert listing_status(app, listing_id) == ListingStatus.PENDING


def test_buy_now_declines_open_offers(app, users, listing_id):
    client_for(app, "bea").post(f"/listings/{listing_id}/offer", data={"amount": "20.00"})
    buy(client_for(app, "bob"), listing_id)
    with app.app_context():
        offer = Order.query.filter_by(buyer_id=users["buyer2"]).one()
        assert offer.status == OrderStatus.DECLINED


def test_seller_declines_offer(app, users, listing_id):
    client_for(app, "bob").post(f"/listings/{listing_id}/offer", data={"amount": "30.00"})
    order_id = only_order(app).id
    client_for(app, "sam").post(f"/orders/{order_id}/decline")
    assert only_order(app).status == OrderStatus.DECLINED
    assert listing_status(app, listing_id) == ListingStatus.ACTIVE


def test_other_seller_cannot_accept_offer(app, users, listing_id):
    client_for(app, "bob").post(f"/listings/{listing_id}/offer", data={"amount": "30.00"})
    order_id = only_order(app).id
    assert client_for(app, "sue").post(f"/orders/{order_id}/accept").status_code == 404


# ---------- Order history and privacy ----------

def test_order_pages_are_private(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    order_id = only_order(app).id
    assert client_for(app, "bob").get(f"/orders/{order_id}").status_code == 200
    assert client_for(app, "sam").get(f"/orders/{order_id}").status_code == 200
    assert client_for(app, "ada").get(f"/orders/{order_id}").status_code == 200
    assert client_for(app, "bea").get(f"/orders/{order_id}").status_code == 404
    assert client_for(app, "sue").get(f"/orders/{order_id}").status_code == 404


def test_order_history_pages(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    assert b"Desk lamp" in client_for(app, "bob").get("/orders").data
    assert b"Desk lamp" not in client_for(app, "bea").get("/orders").data
    assert b"Desk lamp" in client_for(app, "sam").get("/seller/sales").data
    assert b"Desk lamp" not in client_for(app, "sue").get("/seller/sales").data
    assert client_for(app, "sam").get("/orders").status_code == 403
    assert client_for(app, "bob").get("/seller/sales").status_code == 403


def test_missing_order_returns_404(app, users):
    assert client_for(app, "bob").get("/orders/9999").status_code == 404


# ---------- Reviews ----------

def test_review_only_after_completed_order(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    order_id = only_order(app).id
    bob = client_for(app, "bob")
    assert bob.post(f"/orders/{order_id}/review", data={"rating": "5", "body": "Great"}).status_code == 403
    client_for(app, "sam").post(f"/orders/{order_id}/ship")
    bob.post(f"/orders/{order_id}/complete")
    bob.post(f"/orders/{order_id}/review", data={"rating": "5", "body": "Great"})
    bob.post(f"/orders/{order_id}/review", data={"rating": "3", "body": "Okay actually"})
    with app.app_context():
        review = Review.query.one()
        assert review.rating == 3 and review.order_id == order_id


def test_only_the_buyer_can_review(app, users, listing_id):
    order_id = completed_order(app, listing_id)
    assert client_for(app, "bea").post(f"/orders/{order_id}/review", data={"rating": "1", "body": "x"}).status_code == 404
    assert client_for(app, "sam").post(f"/orders/{order_id}/review", data={"rating": "5", "body": "x"}).status_code == 403


def test_review_shows_on_seller_profile_and_admin_can_remove(app, users, listing_id):
    order_id = completed_order(app, listing_id)
    client_for(app, "bob").post(f"/orders/{order_id}/review", data={"rating": "1", "body": "Fake review"})
    assert b"Fake review" in client_for(app, "bea").get(f"/sellers/{users['seller']}").data
    with app.app_context():
        review_id = Review.query.one().id
    client_for(app, "ada").post(f"/admin/reviews/{review_id}/remove")
    with app.app_context():
        assert db.session.get(Review, review_id).status == ReviewStatus.REMOVED
    assert b"Fake review" not in client_for(app, "bea").get(f"/sellers/{users['seller']}").data
    # A removed review can't be rewritten.
    resp = client_for(app, "bob").post(f"/orders/{order_id}/review", data={"rating": "5", "body": "Again"})
    assert resp.status_code == 403


# ---------- Admin removal ----------

def test_admin_removing_listing_cancels_open_order(app, users, listing_id):
    buy(client_for(app, "bob"), listing_id)
    client_for(app, "ada").post(f"/admin/listings/{listing_id}/remove", data={"reason": "Counterfeit"})
    assert only_order(app).status == OrderStatus.CANCELLED
    assert listing_status(app, listing_id) == ListingStatus.REMOVED
