import base64
import hashlib
import json
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from cortex import signin, store

TENANT = "aaaaaaaa-0000-0000-0000-000000000001"
CLIENT = "bbbbbbbb-0000-0000-0000-000000000002"
USER = "cccccccc-0000-0000-0000-000000000003"
SECRET = "synthetic-client-secret"
LOCAL = "http://localhost:18600"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def configure(monkeypatch, url=LOCAL):
    values = (TENANT, CLIENT, SECRET, url)
    for name, value in zip(signin.SETTINGS, values):
        monkeypatch.setenv(name, value)


class Microsoft:
    """The token and key endpoints."""

    def __init__(self, monkeypatch):
        self.claims = {}
        self.header = {"kid": "k1"}
        self.key = KEY
        self.status = 200
        self.token = None
        self.sent = []
        self.key_fetches = 0
        monkeypatch.setattr(signin.httpx, "post", self.post)
        monkeypatch.setattr(signin.httpx, "get", self.get)

    def post(self, url, data, timeout):
        assert url == f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token" and timeout == 15
        self.sent.append(data)
        token = self.token or jwt.encode(self.claims, self.key, algorithm="RS256", headers=self.header)
        return httpx.Response(self.status, json={"id_token": token}, request=httpx.Request("POST", url))

    def get(self, url, timeout):
        assert url == f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys"
        self.key_fetches += 1
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
        return httpx.Response(
            200, json={"keys": [dict(public, kid="k1", use="sig")]}, request=httpx.Request("GET", url)
        )


@pytest.fixture
def microsoft(monkeypatch):
    configure(monkeypatch)
    signin.keys_cache.clear()
    return Microsoft(monkeypatch)


def begin(client, microsoft, **claims):
    """Start a sign-in and prepare the token Microsoft would answer with. Returns the state."""
    client.cookies.clear()
    r = client.get("/auth/login", follow_redirects=False)
    assert r.status_code == 302
    query = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    now = int(time.time())
    microsoft.claims = {
        "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
        "aud": CLIENT,
        "tid": TENANT.upper(),
        "oid": USER,
        "nonce": query["nonce"],
        "iat": now,
        "exp": now + 600,
        "name": "Synthetic Person",
        "preferred_username": "person@example.invalid",
        **claims,
    }
    microsoft.query = query
    return query["state"]


def finish(client, state, **params):
    return client.get("/auth/callback", params={"state": state, "code": "the-code", **params}, follow_redirects=False)


def rows(table):
    with store.db() as c:
        return [dict(x) for x in c.execute(f"SELECT * FROM {table}")]


def cookies(response):
    return {x.split("=")[0]: x for x in response.headers.get_list("set-cookie")}


def test_login_request(client, microsoft):
    state = begin(client, microsoft)
    r = client.get("/auth/login", follow_redirects=False)
    url = urlsplit(r.headers["location"])
    assert url.netloc == "login.microsoftonline.com" and url.path == f"/{TENANT}/oauth2/v2.0/authorize"
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert q["response_type"] == "code" and q["response_mode"] == "query" and q["scope"] == "openid profile"
    assert q["code_challenge_method"] == "S256" and q["prompt"] == "select_account"
    assert q["redirect_uri"] == LOCAL + "/auth/callback" and q["state"] != state
    cookie = cookies(r)["cortex_login"]
    for part in ("HttpOnly", "SameSite=lax", "Path=/auth", "Max-Age=600"):
        assert part in cookie
    assert r.headers["cache-control"] == "no-store"
    verifier = cookie.split(";")[0].split("=", 1)[1].split(".")[2]
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert len(verifier) >= 43 and q["code_challenge"] == digest
    assert rows("users") == [] and rows("audit") == []


def test_host_header_is_not_used(client, microsoft):
    r = client.get("/auth/login", headers={"Host": "evil.invalid"}, follow_redirects=False)
    assert parse_qs(urlsplit(r.headers["location"]).query)["redirect_uri"] == [LOCAL + "/auth/callback"]


def test_sign_in(client, microsoft):
    state = begin(client, microsoft)
    r = finish(client, state)
    assert r.status_code == 302 and r.headers["location"] == "/"
    sent = microsoft.sent[0]
    assert sent["grant_type"] == "authorization_code" and sent["client_secret"] == SECRET
    assert sent["code"] == "the-code" and sent["redirect_uri"] == LOCAL + "/auth/callback"
    assert sent["code_verifier"] and sent["scope"] == "openid profile"
    session = cookies(r)["cortex_session"]
    for part in ("HttpOnly", "SameSite=strict", "Path=/", "Max-Age=28800"):
        assert part in session
    assert "Secure" not in session and "Max-Age=0" in cookies(r)["cortex_login"]
    token = session.split(";")[0].split("=", 1)[1]
    assert [x["token_hash"] for x in rows("sessions")] == [hashlib.sha256(token.encode()).hexdigest()]
    # A new person has no access.
    me = client.get("/api/me").json()
    assert me == {"id": USER, "name": "Synthetic Person", "role": "none", "signed_in": True}
    assert client.get("/api/communications").status_code == 403
    assert [(x["actor"], x["event"]) for x in rows("audit")] == [(USER, "signin")]


def test_signing_in_again_keeps_the_role(client, microsoft):
    finish(client, begin(client, microsoft))
    store.set_role(USER, "manager")
    finish(client, begin(client, microsoft, name="New Name"))
    assert [(x["name"], x["role"]) for x in rows("users")] == [("New Name", "manager")]
    assert client.get("/api/communications").status_code == 200


def test_https_cookie(client, monkeypatch, microsoft):
    configure(monkeypatch, "https://cortex.example.com/")
    r = finish(client, begin(client, microsoft))
    # The test client speaks http, so it does not send Secure cookies back by itself.
    assert microsoft.query["redirect_uri"] == "https://cortex.example.com/auth/callback"
    assert r.headers["location"] == "/?signin=failed"
    login = client.get("/auth/login", follow_redirects=False)
    value = cookies(login)["cortex_login"].split(";")[0]
    assert "Secure" in cookies(login)["cortex_login"]
    q = {k: v[0] for k, v in parse_qs(urlsplit(login.headers["location"]).query).items()}
    microsoft.claims["nonce"] = q["nonce"]
    r = client.get(
        "/auth/callback", params={"state": q["state"], "code": "c"}, headers={"Cookie": value}, follow_redirects=False
    )
    assert r.headers["location"] == "/"
    session = cookies(r)["__Host-cortex"]
    for part in ("HttpOnly", "SameSite=strict", "Path=/", "Secure"):
        assert part in session
    assert "Domain" not in session
    client.cookies.clear()
    token = session.split(";")[0].split("=", 1)[1]
    assert client.get("/api/me", headers={"Cookie": "__Host-cortex=" + token}).status_code == 200
    assert client.get("/api/me", headers={"Cookie": "cortex_session=" + token}).status_code == 401


def refused(client, microsoft, response, capsys):
    assert response.status_code == 302 and response.headers["location"] == "/?signin=failed"
    assert "cortex_session" not in cookies(response) and "Max-Age=0" in cookies(response)["cortex_login"]
    assert rows("users") == [] and rows("sessions") == []
    out = capsys.readouterr().out
    assert out.startswith("Sign-in failed: ")
    for secret in ("the-code", SECRET, "eyJ", "provider text"):
        assert secret not in out + response.text


def public_pem():
    return KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def forged(claims, alg):
    def part(value):
        return base64.urlsafe_b64encode(value).rstrip(b"=").decode()

    head = part(json.dumps({"alg": alg, "kid": "k1", "typ": "JWT"}).encode())
    body = head + "." + part(json.dumps(claims).encode())
    if alg == "none":
        return body + "."
    import hmac

    return body + "." + part(hmac.new(public_pem(), body.encode(), hashlib.sha256).digest())


@pytest.mark.parametrize(
    "claims",
    [
        {"nonce": "wrong"},
        {"aud": str(uuid.uuid4())},
        {"aud": [CLIENT, "other"]},
        {"iss": "https://login.microsoftonline.com/other/v2.0"},
        {"tid": str(uuid.uuid4())},
        {"exp": int(time.time()) - 120},
        {"iat": int(time.time()) + 600},
        {"oid": "admin-token"},
        {"oid": None},
    ],
)
def test_bad_claims_are_refused(client, microsoft, capsys, claims):
    refused(client, microsoft, finish(client, begin(client, microsoft, **claims)), capsys)


@pytest.mark.parametrize("missing", ["exp", "iat", "iss", "aud", "nonce", "oid", "tid"])
def test_every_claim_is_required(client, microsoft, capsys, missing):
    state = begin(client, microsoft)
    del microsoft.claims[missing]
    refused(client, microsoft, finish(client, state), capsys)


@pytest.mark.parametrize("alg", ["none", "HS256"])
def test_other_algorithms_are_refused(client, microsoft, capsys, alg):
    state = begin(client, microsoft)
    microsoft.token = forged(microsoft.claims, alg)
    refused(client, microsoft, finish(client, state), capsys)


def test_wrong_key_and_unknown_key_are_refused(client, microsoft, capsys, monkeypatch):
    microsoft.key = OTHER_KEY
    refused(client, microsoft, finish(client, begin(client, microsoft)), capsys)
    microsoft.header = {"kid": "unknown"}
    for _ in range(3):
        refused(client, microsoft, finish(client, begin(client, microsoft)), capsys)
    assert microsoft.key_fetches == 1
    later = time.monotonic() + 61
    monkeypatch.setattr(signin.time, "monotonic", lambda: later)
    for _ in range(2):
        refused(client, microsoft, finish(client, begin(client, microsoft)), capsys)
    assert microsoft.key_fetches == 2


def test_state_cookie_and_errors(client, microsoft, capsys):
    begin(client, microsoft)
    refused(client, microsoft, finish(client, "wrong"), capsys)
    state = begin(client, microsoft)
    client.cookies.clear()
    refused(client, microsoft, finish(client, state), capsys)
    refused(client, microsoft, finish(client, ""), capsys)
    state = begin(client, microsoft)
    refused(client, microsoft, finish(client, state, error="access_denied", error_description="provider text"), capsys)
    assert microsoft.sent == []
    microsoft.status = 400
    refused(client, microsoft, finish(client, begin(client, microsoft)), capsys)


def signed_in(client, microsoft):
    finish(client, begin(client, microsoft))
    store.set_role(USER, "admin")
    assert client.get("/api/communications").status_code == 200


def test_session_expires(client, microsoft):
    signed_in(client, microsoft)
    with store.db() as c:
        c.execute("UPDATE sessions SET expires=?", (time.time() - 1,))
    assert client.get("/api/communications").status_code == 401
    # Expired sessions are removed at the next sign-in.
    finish(client, begin(client, microsoft))
    assert len(rows("sessions")) == 1


def test_logout(client, microsoft):
    signed_in(client, microsoft)
    token = client.cookies["cortex_session"]
    assert client.post("/auth/logout").status_code == 403
    assert len(rows("sessions")) == 1
    r = client.post("/auth/logout", headers={"X-Cortex": "1"})
    assert r.status_code == 200 and "Max-Age=0" in cookies(r)["cortex_session"]
    assert rows("sessions") == [] and rows("audit")[-1]["event"] == "signout"
    assert client.get("/api/me", headers={"Cookie": "cortex_session=" + token}).status_code == 401


def test_switched_off_sessions_are_refused(client, microsoft, monkeypatch):
    signed_in(client, microsoft)
    monkeypatch.delenv("CORTEX_SIGNIN_CLIENT_SECRET")
    assert client.get("/api/communications").status_code == 401


def test_off_by_default(client):
    assert client.get("/auth/status").json() == {"enabled": False, "misconfigured": False}
    assert client.get("/auth/login", follow_redirects=False).status_code == 404
    assert client.get("/auth/callback?code=x&state=y", follow_redirects=False).status_code == 404


@pytest.mark.parametrize(
    "name,value",
    [
        ("CORTEX_SIGNIN_TENANT_ID", "common"),
        ("CORTEX_SIGNIN_CLIENT_ID", "not-a-guid"),
        ("CORTEX_SIGNIN_CLIENT_SECRET", ""),
        ("CORTEX_PUBLIC_URL", ""),
        ("CORTEX_PUBLIC_URL", "http://cortex.example.com"),
        ("CORTEX_PUBLIC_URL", "http://127.0.0.1:18600"),
        ("CORTEX_PUBLIC_URL", "https://cortex.example.com/app"),
        ("CORTEX_PUBLIC_URL", "https://user@cortex.example.com"),
        ("CORTEX_PUBLIC_URL", "https://cortex.example.com?x=1"),
        ("CORTEX_PUBLIC_URL", "http://localhost:port"),
        ("CORTEX_PUBLIC_URL", "cortex.example.com"),
    ],
)
def test_partial_or_malformed_settings(client, monkeypatch, name, value):
    configure(monkeypatch)
    assert client.get("/auth/status").json() == {"enabled": True, "misconfigured": False}
    monkeypatch.setenv(name, value)
    assert client.get("/auth/status").json() == {"enabled": False, "misconfigured": True}
    assert client.get("/auth/login", follow_redirects=False).status_code == 404
