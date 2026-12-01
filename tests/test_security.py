"""Tests for the security review fixes: redirects, login lockout, sessions, cookies, headers."""
from datetime import timedelta

import pytest

import app as app_module
from app import create_app, db
from app.market.models import utcnow
from app.models import FailedLogin, User, load_user
from config import Config
from tests.test_market import app, client_for, create_listing, users  # noqa: F401  (fixtures)


def login(c, username="bob", password="password123", next_url=None):
    url = "/login" + (f"?next={next_url}" if next_url else "")
    return c.post(url, data={"username": username, "password": password})


def logged_in(c):
    r = c.get("/marketplace")
    return r.status_code == 200


# ---------- Open redirect after login ----------

@pytest.mark.parametrize("next_url", ["/\\evil.com", "//evil.com", "https://evil.com", "/\\/evil.com", "evil.com"])
def test_login_ignores_next_pointing_off_site(app, users, next_url):
    r = login(app.test_client(), next_url=next_url)
    assert r.status_code == 302
    assert "evil.com" not in r.headers["Location"]


def test_login_follows_next_on_this_site(app, users):
    r = login(app.test_client(), next_url="/orders")
    assert r.headers["Location"] == "/orders"


# ---------- Login lockout ----------

def test_five_wrong_passwords_lock_the_username(app, users):
    c = app.test_client()
    for _ in range(5):
        assert b"Incorrect username or password" in login(c, password="wrong-guess").data
    # Even the right password is refused while locked.
    r = login(c)
    assert r.status_code == 429 and b"Too many failed attempts" in r.data
    assert not logged_in(c)


def test_lockout_is_per_username(app, users):
    c = app.test_client()
    for _ in range(5):
        login(c, password="wrong-guess")
    other = app.test_client()
    login(other, username="bea")
    assert logged_in(other)


def test_lockout_ignores_username_case(app, users):
    c = app.test_client()
    for name in ["bob", "BOB", "Bob", " bob ", "bOb"]:
        login(c, username=name, password="wrong-guess")
    assert login(c).status_code == 429


def test_successful_login_resets_the_count(app, users):
    c = app.test_client()
    for _ in range(4):
        login(c, password="wrong-guess")
    login(c)
    with app.app_context():
        assert FailedLogin.query.count() == 0


def test_old_failures_dont_count(app, users):
    with app.app_context():
        for _ in range(5):
            db.session.add(FailedLogin(username_lower="bob", created_at=utcnow() - timedelta(minutes=16)))
        db.session.commit()
    c = app.test_client()
    login(c)
    assert logged_in(c)


def test_failed_login_clears_rows_older_than_the_window(app, users):
    with app.app_context():
        db.session.add_all([
            FailedLogin(username_lower="ghost", created_at=utcnow() - timedelta(minutes=16)),
            FailedLogin(username_lower="bob", created_at=utcnow() - timedelta(days=3)),
            FailedLogin(username_lower="bea", created_at=utcnow() - timedelta(minutes=5)),
        ])
        db.session.commit()
    login(app.test_client(), username="nobody", password="wrong-guess")
    with app.app_context():
        # Old rows are gone for every username; rows still inside the window stay.
        remaining = sorted(f.username_lower for f in FailedLogin.query.all())
        assert remaining == ["bea", "nobody"]


def test_unknown_usernames_lock_the_same_way(app, users):
    # Same behavior for made-up names, so the lockout doesn't reveal which accounts exist.
    c = app.test_client()
    for _ in range(5):
        login(c, username="nobody", password="wrong-guess")
    assert login(c, username="nobody", password="wrong-guess").status_code == 429


# ---------- Sessions end when the password changes ----------

def change_password(c, current="password123", new="newpassword456"):
    return c.post("/settings/", data={
        "pw-current_password": current,
        "pw-new_password": new,
        "pw-confirm_new_password": new,
        "pw-submit_password": "Change password",
    })


def test_password_change_logs_out_other_sessions(app, users):
    laptop, phone = client_for(app, "bob"), client_for(app, "bob")
    assert logged_in(laptop) and logged_in(phone)
    change_password(laptop)
    assert logged_in(laptop), "the session that changed the password stays logged in"
    assert not logged_in(phone), "every other session is logged out"


def test_failed_password_change_keeps_sessions(app, users):
    laptop, phone = client_for(app, "bob"), client_for(app, "bob")
    change_password(laptop, current="not-my-password")
    assert logged_in(laptop) and logged_in(phone)


def test_session_ids_without_a_matching_token_are_rejected(app, users):
    with app.app_context():
        user = db.session.get(User, users["buyer"])
        assert load_user(user.get_id()) == user
        assert load_user(str(user.id)) is None  # cookie format from before this fix
        assert load_user(f"{user.id}:0000000000000000") is None
        assert load_user("not-a-number:abc") is None


# ---------- Cookies, headers, secret key ----------

def test_session_cookie_flags(app, users):
    r = login(app.test_client())
    cookie = r.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_security_headers_on_every_page(app):
    r = app.test_client().get("/login")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Referrer-Policy"] == "same-origin"


def test_cloud_run_refuses_the_dev_secret_key(monkeypatch):
    monkeypatch.setattr(app_module, "ON_CLOUD_RUN", True)

    class NoKey(Config):
        SECRET_KEY = app_module.DEV_SECRET_KEY

    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(NoKey)

    class RealKey(Config):
        SECRET_KEY = "a-real-secret"
        SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"

    assert create_app(RealKey).config["SECRET_KEY"] == "a-real-secret"


# ---------- Confirm popups ----------

def test_confirm_popup_text_is_a_safe_javascript_string(app, users):
    sam = client_for(app, "sam")
    create_listing(sam)
    page = sam.get("/seller/").data.decode()
    # The apostrophe in "can't" used to end the JavaScript string early, which
    # broke the popup so Delete ran without asking.
    assert "onsubmit='return confirm(\"Delete this listing? This can\\u0027t be undone.\")'" in page
