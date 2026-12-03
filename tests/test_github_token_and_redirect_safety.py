from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from app.extensions import db
from app.models import GithubAccount, User


def _login_user(client) -> User:
    user = User(username="securitytester", email="security-test@example.com")
    user.set_password("StrongPassword123!")
    db.session.add(user)
    db.session.commit()
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user.id)
        sess["user_id"] = user.id
    return user


def test_github_access_token_is_encrypted_at_rest_and_never_exposed(app) -> None:
    plaintext_token = "gho_synthetic_token_never_store_plain_12345"
    user = User(username="tokenrestuser", email="token-rest@example.com")
    user.set_password("StrongPassword123!")
    db.session.add(user)
    db.session.commit()

    account = GithubAccount(
        user_id=user.id,
        github_user_id=987654,
        github_username="synthetic-dev",
        scopes="read:user,repo",
    )
    account.set_access_token(plaintext_token)
    db.session.add(account)
    db.session.commit()

    stored = db.session.get(GithubAccount, account.id)
    assert stored is not None
    assert stored.access_token_encrypted != plaintext_token
    assert plaintext_token not in stored.access_token_encrypted
    assert plaintext_token not in str(stored.to_dict())
    assert plaintext_token not in repr(stored)


def test_github_oauth_connect_uses_allowed_callback_and_rejects_external_redirect(
    app, client
) -> None:
    allowed_callback = "http://localhost:5000/github/callback"
    app.config["GITHUB_CLIENT_ID"] = "synthetic-client-id"
    app.config["GITHUB_REDIRECT_URI"] = allowed_callback
    _login_user(client)

    resp = client.get(
        "/github/connect?redirect_uri=https://evil.example",
        follow_redirects=False,
    )
    assert resp.status_code == 302
    parsed = urlparse(resp.headers["Location"])
    query = parse_qs(parsed.query)

    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == (
        "https://github.com/login/oauth/authorize"
    )
    assert query["redirect_uri"] == [allowed_callback]
    assert "evil.example" not in resp.headers["Location"]


def test_github_oauth_callback_rejects_mismatched_state_without_network_call(
    app, client, monkeypatch
) -> None:
    app.config["GITHUB_CLIENT_ID"] = "synthetic-client-id"
    _login_user(client)

    def _fail_if_called(*args, **kwargs):
        raise AssertionError("External token exchange must not run on invalid state")

    monkeypatch.setattr("app.github.routes.requests.post", _fail_if_called)

    resp = client.get(
        "/github/callback?code=synthetic-code&state=forged-state",
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert urlparse(resp.headers["Location"]).path == "/github/"
