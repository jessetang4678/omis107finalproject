"""AI search tests. Claude is always faked here: no API key, network, or cost."""
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app import ai, db
from app.market.ai_models import AISearch, AISearchStatus
from app.market.models import Listing, ListingStatus, utcnow
from app.models import User
from tests.test_market import app, client_for, create_listing, users  # noqa: F401  (fixtures)

URL = "/marketplace/ai-search"


@pytest.fixture
def listings(app, users):
    """Three active listings from two sellers. Returns {title: id}."""
    sam, sue = client_for(app, "sam"), client_for(app, "sue")
    create_listing(sam, title="Road bike", description="Disc brakes, 54cm frame.", category="sports", price="250.00")
    create_listing(sam, title="Desk lamp", description="Warm light.", price="25.00")
    create_listing(sue, title="Mountain bike", description="Front suspension.", category="sports", price="400.00",
                   location="Oakland, CA")
    with app.app_context():
        return {listing.title: listing.id for listing in Listing.query.all()}


@pytest.fixture
def fake_rank(monkeypatch):
    """Replace the Claude call. Set fake.reply to (id, reason) pairs or an exception."""
    fake = SimpleNamespace(reply=[], calls=[])

    def rank(query, candidates):
        fake.calls.append((query, [c.id for c in candidates]))
        if isinstance(fake.reply, Exception):
            raise fake.reply
        return fake.reply() if callable(fake.reply) else fake.reply

    monkeypatch.setattr(ai, "rank_listings", rank)
    return fake


def search(c, query="a road bike under $300"):
    return c.post(URL, data={"query": query})


# ---------- Who can use it ----------

def test_ai_search_requires_login(app):
    r = app.test_client().get(URL)
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_ai_search_requires_chosen_role(app):
    with app.app_context():
        db.session.add(User(username="norole", display_name="No Role", password="password123"))
        db.session.commit()
    r = client_for(app, "norole").get(URL)
    assert r.status_code == 302 and "/choose-role" in r.headers["Location"]


@pytest.mark.parametrize("username", ["bob", "sam", "ada"])
def test_buyers_sellers_and_admins_can_search(app, users, listings, fake_rank, username):
    fake_rank.reply = [(listings["Road bike"], "Under budget.")]
    c = client_for(app, username)
    assert c.get(URL).status_code == 200
    r = search(c)
    assert r.status_code == 200 and b"Road bike" in r.data


def test_marketplace_links_to_ai_search(app, users):
    r = client_for(app, "bob").get("/marketplace")
    assert URL.encode() in r.data


# ---------- Results ----------

def test_results_in_claudes_order_with_reasons(app, users, listings, fake_rank):
    fake_rank.reply = [
        (listings["Road bike"], "Disc brakes and $250, under your budget."),
        (listings["Mountain bike"], "A bike, but over budget."),
    ]
    r = search(client_for(app, "bob"))
    page = r.data.decode()
    assert "Disc brakes and $250, under your budget." in page
    assert page.index("Road bike") < page.index("Mountain bike")
    assert "Desk lamp" not in page
    query, candidate_ids = fake_rank.calls[0]
    assert query == "a road bike under $300"
    assert sorted(candidate_ids) == sorted(listings.values())


def test_made_up_duplicate_and_inactive_ids_are_dropped(app, users, listings, fake_rank):
    removed_id = listings["Desk lamp"]
    with app.app_context():
        db.session.get(Listing, removed_id).status = ListingStatus.REMOVED
        db.session.commit()
    fake_rank.reply = [
        (99999, "Doesn't exist."),
        (removed_id, "Removed by an admin."),
        (listings["Road bike"], "Real match."),
        (listings["Road bike"], "Duplicate."),
    ]
    page = search(client_for(app, "bob")).data.decode()
    assert "Real match." in page
    assert "Doesn't exist." not in page and "Removed by an admin." not in page and "Duplicate." not in page
    # Removed listings are never even sent to Claude.
    assert removed_id not in fake_rank.calls[0][1]


def test_listing_sold_during_search_is_dropped(app, users, listings, fake_rank):
    def sell_then_reply():
        db.session.get(Listing, listings["Road bike"]).status = ListingStatus.SOLD
        db.session.commit()
        return [(listings["Road bike"], "Just sold."), (listings["Mountain bike"], "Still available.")]

    fake_rank.reply = sell_then_reply
    page = search(client_for(app, "bob")).data.decode()
    assert "Still available." in page and "Just sold." not in page


def test_no_matches_shows_message(app, users, listings, fake_rank):
    fake_rank.reply = []
    r = search(client_for(app, "bob"), "a grand piano")
    assert b"No listings match that closely" in r.data


def test_invalid_query_is_rejected_without_calling_claude(app, users, listings, fake_rank):
    c = client_for(app, "bob")
    assert b"Describe the item you want." in search(c, "   ").data
    assert b"between 3 and 300 characters" in search(c, "x" * 301).data
    assert fake_rank.calls == []


# ---------- Failures, logging, rate limit ----------

def test_claude_unavailable_shows_friendly_error(app, users, listings, fake_rank):
    fake_rank.reply = ai.AIUnavailable("Couldn't reach the Claude API.")
    r = search(client_for(app, "bob"))
    assert r.status_code == 200 and b"AI search is unavailable right now" in r.data
    with app.app_context():
        logged = AISearch.query.one()
        assert logged.status == AISearchStatus.FAILED


def test_searches_are_logged_per_user(app, users, listings, fake_rank):
    fake_rank.reply = [(listings["Road bike"], "Match.")]
    search(client_for(app, "bob"), "road bike")
    with app.app_context():
        logged = AISearch.query.one()
        assert (logged.user_id, logged.request_text, logged.status, logged.result_count) == (
            users["buyer"], "road bike", AISearchStatus.OK, 1)


def test_rate_limit_per_user_per_hour(app, users, listings, fake_rank):
    app.config["AI_SEARCHES_PER_HOUR"] = 2
    fake_rank.reply = []
    bob = client_for(app, "bob")
    search(bob)
    search(bob)
    r = search(bob)
    assert b"used all 2 AI searches" in r.data
    assert len(fake_rank.calls) == 2
    # The limit is per user: another buyer can still search.
    search(client_for(app, "bea"))
    assert len(fake_rank.calls) == 3


def test_searches_older_than_an_hour_dont_count(app, users, listings, fake_rank):
    app.config["AI_SEARCHES_PER_HOUR"] = 1
    with app.app_context():
        db.session.add(AISearch(user_id=users["buyer"], request_text="old", status=AISearchStatus.OK,
                                created_at=utcnow() - timedelta(hours=2)))
        db.session.commit()
    search(client_for(app, "bob"))
    assert len(fake_rank.calls) == 1


# ---------- The Claude call itself (fake API client) ----------

def fake_client(monkeypatch, stop_reason="end_turn", text='{"matches": []}'):
    sent = {}

    def create(**kwargs):
        sent.update(kwargs)
        return SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)])

    monkeypatch.setattr(ai, "_client", SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create))))
    return sent


def test_rank_listings_sends_listings_as_data_and_parses_reply(app, users, listings, monkeypatch):
    reply = {"matches": [{"listing_id": listings["Road bike"], "reason": " Good match. "},
                         {"listing_id": "not-an-id", "reason": "bad"}]}
    sent = fake_client(monkeypatch, text=json.dumps(reply))
    with app.test_request_context():
        candidates = Listing.query.all()
        result = ai.rank_listings("road bike", candidates)
    assert result == [(listings["Road bike"], "Good match.")]
    assert sent["model"] == app.config["AI_MODEL"]
    assert sent["output_config"]["effort"] == "low"
    content = sent["messages"][0]["content"]
    assert content.startswith("<request>\nroad bike\n</request>")
    assert "Disc brakes, 54cm frame." in content and "Oakland, CA" in content


def test_rank_listings_returns_at_most_three(app, users, listings, monkeypatch):
    reply = {"matches": [{"listing_id": i, "reason": "r"} for i in range(1, 6)]}
    fake_client(monkeypatch, text=json.dumps(reply))
    with app.test_request_context():
        assert len(ai.rank_listings("anything", Listing.query.all())) == 3


@pytest.mark.parametrize("stop_reason,text", [("refusal", ""), ("max_tokens", '{"mat'), ("end_turn", "not json")])
def test_rank_listings_unusable_reply_raises(app, users, listings, monkeypatch, stop_reason, text):
    fake_client(monkeypatch, stop_reason=stop_reason, text=text)
    with app.test_request_context(), pytest.raises(ai.AIUnavailable):
        ai.rank_listings("anything", Listing.query.all())


def test_rank_listings_without_api_key_raises(app, monkeypatch):
    monkeypatch.setattr(ai, "_client", None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with app.test_request_context(), pytest.raises(ai.AIUnavailable):
        ai.rank_listings("anything", [SimpleNamespace()])


def test_rank_listings_with_no_listings_skips_claude(app, monkeypatch):
    monkeypatch.setattr(ai, "_client", None)
    with app.test_request_context():
        assert ai.rank_listings("anything", []) == []
