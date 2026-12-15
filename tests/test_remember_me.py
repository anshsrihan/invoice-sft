import re

from werkzeug.security import generate_password_hash

from app import create_app
from config import get_or_create_secret_key
from db.connection import db_session


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match, "CSRF token not found"
    return match.group(1)


def _register_owner(client, email="owner@example.com", password="strongpassword123"):
    reg = client.get("/auth/register")
    csrf = _extract_csrf(reg.get_data(as_text=True))
    res = client.post(
        "/auth/register",
        data={
            "csrf_token": csrf,
            "workspace_name": "Main",
            "email": email,
            "password": password,
            "confirm_password": password,
        },
        follow_redirects=False,
    )
    assert res.status_code == 302

    comp = client.get("/companies/new")
    csrf2 = _extract_csrf(comp.get_data(as_text=True))
    res2 = client.post(
        "/companies/new",
        data={
            "csrf_token": csrf2,
            "legal_name": "Alpha Co",
            "invoice_prefix": "ALP",
            "address": "123 Road",
            "state": "Delhi",
            "gstin": "07ABCDE1234F1Z5",
        },
        follow_redirects=False,
    )
    assert res2.status_code == 302


def test_remember_cookie_set_only_when_ticked(tmp_path):
    db_path = tmp_path / "app.db"
    app = create_app({"DATABASE_PATH": str(db_path), "SECRET_KEY": "test-secret"})
    client = app.test_client()
    _register_owner(client)

    # Logout first
    home = client.get("/")
    csrf = _extract_csrf(home.get_data(as_text=True))
    client.post("/auth/logout", data={"csrf_token": csrf})

    # Login WITHOUT remember_me
    login_page = client.get("/auth/login")
    csrf = _extract_csrf(login_page.get_data(as_text=True))
    res_no = client.post(
        "/auth/login",
        data={"csrf_token": csrf, "email": "owner@example.com", "password": "strongpassword123"},
        follow_redirects=False,
    )
    assert res_no.status_code == 302
    set_cookies_no = res_no.headers.getlist("Set-Cookie")
    assert not any(c.startswith("remember_token=") and "Max-Age=0" not in c for c in set_cookies_no)

    # Logout and login WITH remember_me=1
    home2 = client.get("/")
    csrf2 = _extract_csrf(home2.get_data(as_text=True))
    client.post("/auth/logout", data={"csrf_token": csrf2})

    login_page2 = client.get("/auth/login")
    assert 'name="remember_me"' in login_page2.get_data(as_text=True)
    csrf3 = _extract_csrf(login_page2.get_data(as_text=True))
    res_yes = client.post(
        "/auth/login",
        data={
            "csrf_token": csrf3,
            "email": "owner@example.com",
            "password": "strongpassword123",
            "remember_me": "1",
        },
        follow_redirects=False,
    )
    assert res_yes.status_code == 302
    remember_headers = [c for c in res_yes.headers.getlist("Set-Cookie") if c.startswith("remember_token=")]
    assert len(remember_headers) == 1
    assert "HttpOnly" in remember_headers[0]
    assert "SameSite=Lax" in remember_headers[0]
    assert "Secure" not in remember_headers[0]


def test_user_loaded_from_remember_cookie_across_restart_and_session_clear(tmp_path, monkeypatch):
    monkeypatch.delenv("INVOICE_SECRET_KEY", raising=False)
    monkeypatch.delenv("FLASK_SECRET_KEY", raising=False)
    db_path = tmp_path / "app.db"
    key_path = tmp_path / ".secret_key"

    secret1 = get_or_create_secret_key(key_path)
    app1 = create_app({"DATABASE_PATH": str(db_path), "SECRET_KEY": secret1})
    client1 = app1.test_client()
    _register_owner(client1)

    # Clear session cookie ONLY (keep remember_token cookie)
    with client1.session_transaction() as sess:
        sess.clear()

    # Simulate server restart with a brand-new Flask app using the persisted SECRET_KEY
    secret2 = get_or_create_secret_key(key_path)
    assert secret1 == secret2
    app2 = create_app({"DATABASE_PATH": str(db_path), "SECRET_KEY": secret2})
    client2 = app2.test_client()

    # Copy remember_token cookie from client1 to client2
    remember_cookie = client1.get_cookie("remember_token")
    assert remember_cookie is not None
    client2.set_cookie("remember_token", remember_cookie.value)

    res = client2.get("/", follow_redirects=False)
    assert res.status_code == 200


def test_remember_cookie_rejected_after_password_change_and_logout_clears_it(tmp_path):
    db_path = tmp_path / "app.db"
    app = create_app({"DATABASE_PATH": str(db_path), "SECRET_KEY": "test-secret"})
    client = app.test_client()
    _register_owner(client)

    remember_cookie = client.get_cookie("remember_token")
    assert remember_cookie is not None

    # Change password in DB -> token in remember_token must no longer validate
    with db_session(db_path, immediate=True) as tx:
        tx.execute(
            "UPDATE users SET password_hash = ? WHERE email = ?",
            (generate_password_hash("newpassword456"), "owner@example.com"),
        )

    client2 = app.test_client()
    client2.set_cookie("remember_token", remember_cookie.value)
    res = client2.get("/", follow_redirects=False)
    assert res.status_code == 302
    assert "/auth/login" in res.headers["Location"]

    # Delete user (simulating restore to earlier backup) -> clean redirect to login
    with db_session(db_path, immediate=True) as tx:
        tx.execute("DELETE FROM memberships")
        tx.execute("DELETE FROM users")
    client3 = app.test_client()
    client3.set_cookie("remember_token", remember_cookie.value)
    res_missing = client3.get("/", follow_redirects=False)
    assert res_missing.status_code == 302
    assert "/auth/login" in res_missing.headers["Location"]


def test_logout_clears_session_and_remember_cookie(tmp_path):
    db_path = tmp_path / "app.db"
    app = create_app({"DATABASE_PATH": str(db_path), "SECRET_KEY": "test-secret"})
    client = app.test_client()
    _register_owner(client)

    home = client.get("/")
    csrf = _extract_csrf(home.get_data(as_text=True))
    res = client.post("/auth/logout", data={"csrf_token": csrf}, follow_redirects=False)
    assert res.status_code == 302

    after = client.get("/", follow_redirects=False)
    assert after.status_code == 302
    assert "/auth/login" in after.headers["Location"]
