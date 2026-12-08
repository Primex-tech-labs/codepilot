"""Regression tests for GitHub OAuth token-at-rest encryption and redirect safety (#45)."""

from __future__ import annotations

import base64
import json
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import text

from app.extensions import db
from app.models import GithubAccount
from app.services.crypto import decrypt_secret


class _FakeOAuthResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)
        self.content = self.text.encode("utf-8")
        self.headers: dict[str, str] = {}

    def json(self) -> dict:
        return self._payload


class _FakeGitHubUserSession:
    def __init__(self, user_payload: dict) -> None:
        self.headers = {"Authorization": "", "X-GitHub-Api-Version": "2022-11-28"}
        self._user_payload = user_payload

    def request(self, method: str, url: str, params=None, timeout=None, **kwargs):
        assert method == "GET"
        assert url.endswith("/user")
        return _FakeOAuthResponse(200, self._user_payload)

    def get(self, url: str, params=None, timeout=None, **kwargs):
        return self.request("GET", url, params=params, timeout=timeout)


def test_github_access_token_is_ciphertext_at_rest_and_never_plaintext_on_row(
    app, client, make_user, login, monkeypatch
) -> None:
    app.config["GITHUB_CLIENT_ID"] = "offline-client-id"
    app.config["GITHUB_CLIENT_SECRET"] = "offline-client-secret"
    app.config["GITHUB_REDIRECT_URI"] = "http://localhost:5000/github/callback"

    user = make_user(username="tokenowner", email="tokenowner@example.com")
    login(email=user.email)

    connect_resp = client.get("/github/connect")
    assert connect_resp.status_code == 302
    with client.session_transaction() as sess:
        oauth_state = sess["github_oauth_state"]

    plaintext_token = "gho_offline_regression_secret_987654321"

    monkeypatch.setattr(
        "app.github.routes.requests.post",
        lambda *a, **k: _FakeOAuthResponse(
            200,
            {
                "access_token": plaintext_token,
                "token_type": "bearer",
                "scope": "read:user repo",
            },
        ),
    )
    monkeypatch.setattr(
        "app.services.github.requests.Session",
        lambda: _FakeGitHubUserSession({"id": 7001, "login": "tokenowner-gh"}),
    )

    cb_resp = client.get(f"/github/callback?code=test-code&state={oauth_state}")
    assert cb_resp.status_code == 302

    account = GithubAccount.query.filter_by(user_id=user.id).one()

    # Model must not expose a plaintext access_token attribute or column.
    assert not hasattr(account, "access_token")
    column_names = {col.name for col in GithubAccount.__table__.columns}
    assert "access_token" not in column_names
    assert "access_token_encrypted" in column_names

    # Inspect every raw column persisted in SQLite to prove plaintext never touches disk/storage.
    raw_row = (
        db.session.execute(
            text("SELECT * FROM github_accounts WHERE id = :id"),
            {"id": account.id},
        )
        .mappings()
        .one()
    )
    for col_name, col_val in raw_row.items():
        if col_val is not None:
            assert plaintext_token not in str(col_val), f"Plaintext leaked in column {col_name}"

    stored_ciphertext = raw_row["access_token_encrypted"]
    assert isinstance(stored_ciphertext, str) and len(stored_ciphertext) > len(plaintext_token)

    # Confirm stored value is genuine Fernet ciphertext (version byte 0x80), not plain base64.
    decoded_fernet = base64.urlsafe_b64decode(stored_ciphertext.encode("ascii"))
    assert decoded_fernet[0] == 0x80
    assert plaintext_token.encode("utf-8") not in decoded_fernet

    # Public serialization, repr, and status endpoint never expose plaintext or ciphertext.
    serialized = json.dumps(account.to_dict())
    assert plaintext_token not in serialized
    assert stored_ciphertext not in serialized
    assert plaintext_token not in repr(account)
    assert stored_ciphertext not in repr(account)

    status_body = client.get("/github/api/status").get_data(as_text=True)
    assert plaintext_token not in status_body
    assert stored_ciphertext not in status_body

    # Ciphertext decrypts only under the active SECRET_KEY and fails if SECRET_KEY changes.
    assert decrypt_secret(stored_ciphertext) == plaintext_token
    original_secret = app.config["SECRET_KEY"]
    try:
        app.config["SECRET_KEY"] = "rotated-different-secret-key"
        with pytest.raises(ValueError, match="Could not decrypt"):
            decrypt_secret(stored_ciphertext)
    finally:
        app.config["SECRET_KEY"] = original_secret


def test_oauth_flow_pins_documented_callback_and_ignores_external_redirect_params(
    app, client, make_user, login, monkeypatch
) -> None:
    documented_callback = "http://localhost:5000/github/callback"
    app.config["GITHUB_CLIENT_ID"] = "offline-client-id"
    app.config["GITHUB_CLIENT_SECRET"] = "offline-client-secret"
    app.config["GITHUB_REDIRECT_URI"] = documented_callback

    user = make_user(username="oauthredir", email="oauthredir@example.com")
    login(email=user.email)

    # Attacker-supplied redirect_uri/next query parameters on /github/connect must be ignored.
    connect_resp = client.get(
        "/github/connect?redirect_uri=https://evil.example/cb&next=https://evil.example/pwn"
    )
    assert connect_resp.status_code == 302
    parsed_authorize = urlparse(connect_resp.headers["Location"])
    assert parsed_authorize.scheme == "https"
    assert parsed_authorize.netloc == "github.com"
    assert parsed_authorize.path == "/login/oauth/authorize"
    authorize_qs = parse_qs(parsed_authorize.query)
    assert authorize_qs["redirect_uri"] == [documented_callback]

    with client.session_transaction() as sess:
        oauth_state = sess["github_oauth_state"]

    captured_token_post: dict = {}

    def _fake_post(url: str, headers=None, data=None, timeout=None):
        captured_token_post["url"] = url
        captured_token_post["data"] = dict(data or {})
        return _FakeOAuthResponse(
            200,
            {"access_token": "gho_cb_token", "token_type": "bearer", "scope": "read:user"},
        )

    monkeypatch.setattr("app.github.routes.requests.post", _fake_post)
    monkeypatch.setattr(
        "app.services.github.requests.Session",
        lambda: _FakeGitHubUserSession({"id": 7002, "login": "oauthredir-gh"}),
    )

    # Successful callback must exchange with the pinned callback URI and redirect internally.
    ok_cb = client.get(
        f"/github/callback?code=valid-code&state={oauth_state}"
        "&next=https://evil.example/steal&redirect_uri=https://evil.example/steal"
    )
    assert ok_cb.status_code == 302
    assert captured_token_post["data"]["redirect_uri"] == documented_callback
    ok_loc = urlparse(ok_cb.headers["Location"])
    assert ok_loc.netloc in ("", "localhost")
    assert ok_loc.path == "/github/"

    # Failed callback (state mismatch / OAuth error) must also stay strictly internal.
    bad_cb = client.get(
        "/github/callback?code=valid-code&state=wrong-state&next=https://evil.example/steal"
    )
    assert bad_cb.status_code == 302
    bad_loc = urlparse(bad_cb.headers["Location"])
    assert bad_loc.netloc in ("", "localhost")
    assert bad_loc.path == "/github/"


@pytest.mark.parametrize(
    "unsafe_next",
    [
        "https://evil.example/github/callback",
        "http://evil.example/steal",
        "//evil.example/github/callback",
        "javascript:alert(1)",
    ],
)
def test_auth_login_and_register_allow_internal_oauth_next_and_reject_external_redirects(
    client, make_user, unsafe_next: str
) -> None:
    # Unauthenticated /github/connect sends user to login with safe internal `next`.
    unauth = client.get("/github/connect")
    assert unauth.status_code == 302
    unauth_loc = urlparse(unauth.headers["Location"])
    assert unauth_loc.path == "/auth/login"
    assert parse_qs(unauth_loc.query).get("next") == ["/github/connect"]

    user = make_user(username="rediruser", email="rediruser@example.com", password="password123")

    # Allowed internal OAuth path redirects to /github/connect after login.
    safe_login = client.post(
        "/auth/login?next=/github/connect",
        data={"email": user.email, "password": "password123"},
    )
    assert safe_login.status_code == 302
    safe_loc = urlparse(safe_login.headers["Location"])
    assert safe_loc.netloc in ("", "localhost")
    assert safe_loc.path == "/github/connect"

    client.post("/auth/logout")

    # Unsafe external `next` target on login must be rejected and fall back to `/`.
    unsafe_login = client.post(
        "/auth/login",
        data={"email": user.email, "password": "password123", "next": unsafe_next},
    )
    assert unsafe_login.status_code == 302
    rejected_login_loc = urlparse(unsafe_login.headers["Location"])
    assert rejected_login_loc.netloc in ("", "localhost")
    assert rejected_login_loc.path == "/"

    client.post("/auth/logout")

    # Unsafe external `next` target on registration must also be rejected and fall back to `/`.
    slug = abs(hash(unsafe_next)) % 100000
    unsafe_reg = client.post(
        "/auth/register",
        data={
            "username": f"reguser{slug}",
            "email": f"reguser{slug}@example.com",
            "password": "password123",
            "password_confirm": "password123",
            "next": unsafe_next,
        },
    )
    assert unsafe_reg.status_code == 302
    rejected_reg_loc = urlparse(unsafe_reg.headers["Location"])
    assert rejected_reg_loc.netloc in ("", "localhost")
    assert rejected_reg_loc.path == "/"
