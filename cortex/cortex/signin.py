"""Sign-in with Microsoft Entra: OpenID Connect authorization code flow with PKCE, and the sessions it starts."""

import base64
import hashlib
import os
import re
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import Header, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from . import access, store

LOGIN = "https://login.microsoftonline.com/"
SCOPE = "openid profile"
LOGIN_COOKIE = "cortex_login"
LOGIN_SECONDS = 600
SESSION_SECONDS = 8 * 3600
SETTINGS = (
    "CORTEX_SIGNIN_TENANT_ID",
    "CORTEX_SIGNIN_CLIENT_ID",
    "CORTEX_SIGNIN_CLIENT_SECRET",
    "CORTEX_PUBLIC_URL",
)
GUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
# Signing keys are fetched again after a day, or for an unknown key at most once a minute.
KEY_AGE = 86400
KEY_RETRY = 60


@dataclass(frozen=True)
class Config:
    tenant: str
    client: str
    secret: str
    url: str

    @property
    def redirect_uri(self):
        return self.url + "/auth/callback"

    @property
    def secure(self):
        return self.url.startswith("https:")

    @property
    def cookie(self):
        return "__Host-cortex" if self.secure else "cortex_session"


def public_url(value):
    """The address without a trailing slash, or None if it is not one that sign-in can use."""
    if not value.isascii() or any(x.isspace() or x in "\\?#@" for x in value):
        return None
    try:
        parts = urlsplit(value)
        _ = parts.port  # raises for a port that is not a number in range
    except ValueError:
        return None
    secure = parts.scheme == "https" or (parts.scheme == "http" and parts.hostname == "localhost")
    if not secure or not parts.hostname or parts.path not in ("", "/"):
        return None
    return f"{parts.scheme}://{parts.netloc}"


def settings():
    """(config or None, misconfigured). The address comes from the settings only, never from a request."""
    values = [os.getenv(name, "").strip() for name in SETTINGS]
    if not any(values):
        return None, False
    tenant, client, secret, url = values
    url = public_url(url)
    if not (GUID.fullmatch(tenant) and GUID.fullmatch(client) and secret and url):
        return None, True
    return Config(tenant.lower(), client.lower(), secret, url), False


def hashed(token):
    return hashlib.sha256(token.encode()).hexdigest()


def session_person(cookies):
    """The signed-in person, with the role they have now, or None."""
    config = settings()[0]
    token = cookies.get(config.cookie) if config else None
    if not token:
        return None
    with store.db() as c:
        row = c.execute(
            "SELECT u.id,u.name,u.username,u.role FROM sessions s JOIN users u ON u.id=s.user_id "
            "WHERE s.token_hash=? AND s.expires>?",
            (hashed(token), time.time()),
        ).fetchone()
    if not row:
        return None
    return access.Person(row["id"], row["name"] or row["username"] or "", row["role"])


keys_lock = threading.Lock()
keys_cache = {}  # tenant: (when fetched, {key id: key})


def signing_key(tenant, kid):
    with keys_lock:
        at, keys = keys_cache.get(tenant, (None, {}))
        age = None if at is None else time.monotonic() - at
        if age is None or age >= KEY_AGE or (kid not in keys and age >= KEY_RETRY):
            at = time.monotonic()
            keys_cache[tenant] = (at, keys)  # noted first, so that failures are limited too
            r = httpx.get(f"{LOGIN}{tenant}/discovery/v2.0/keys", timeout=15)
            r.raise_for_status()
            keys = {k["kid"]: k for k in r.json()["keys"] if k.get("kty") == "RSA" and k.get("use", "sig") == "sig"}
            keys_cache[tenant] = (at, keys)
    return jwt.PyJWK(keys[kid], "RS256").key


def claims(config, code, verifier, nonce):
    """Exchange the code, and return the claims of a fully checked ID token."""
    r = httpx.post(
        f"{LOGIN}{config.tenant}/oauth2/v2.0/token",
        data={
            "client_id": config.client,
            "client_secret": config.secret,
            "code": code,
            "redirect_uri": config.redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
            "scope": SCOPE,
        },
        timeout=15,
    )
    r.raise_for_status()
    token = r.json()["id_token"]
    found = jwt.decode(
        token,
        signing_key(config.tenant, jwt.get_unverified_header(token)["kid"]),
        algorithms=["RS256"],
        audience=config.client,
        issuer=f"{LOGIN}{config.tenant}/v2.0",
        leeway=60,
        options={"require": ["exp", "iat", "iss", "aud", "nonce", "oid", "tid"], "strict_aud": True},
    )
    if not same(str(found["nonce"]), nonce):
        raise ValueError("nonce")
    if str(uuid.UUID(str(found["tid"]))) != config.tenant:
        raise ValueError("tid")
    found["oid"] = str(uuid.UUID(str(found["oid"])))
    return found


def same(a, b):
    return secrets.compare_digest(a.encode(), b.encode())


def start_session(found):
    """Note the person and open a session. A new person has no role; an existing role is never changed here."""
    user, token, when = found["oid"], secrets.token_urlsafe(32), store.now()
    name, username = (str(found.get(k) or "")[:200] for k in ("name", "preferred_username"))
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute(
            "INSERT INTO users(id,name,username,role,created,last_login) VALUES(?,?,?,'none',?,?) ON CONFLICT(id) "
            "DO UPDATE SET name=excluded.name,username=excluded.username,last_login=excluded.last_login",
            (user, name, username, when, when),
        )
        c.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
        c.execute(
            "INSERT INTO sessions(token_hash,user_id,expires) VALUES(?,?,?)",
            (hashed(token), user, time.time() + SESSION_SECONDS),
        )
        store.audit(c, user, "signin", user)
    return token


def status():
    config, misconfigured = settings()
    return {"enabled": config is not None, "misconfigured": misconfigured}


def required():
    config = settings()[0]
    if not config:
        raise HTTPException(404, "Not Found")
    return config


def login():
    config = required()
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urlencode(
        {
            "client_id": config.client,
            "response_type": "code",
            "redirect_uri": config.redirect_uri,
            "response_mode": "query",
            "scope": SCOPE,
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
    )
    response = RedirectResponse(f"{LOGIN}{config.tenant}/oauth2/v2.0/authorize?{query}", 302)
    # Lax, not Strict: it has to come back with the redirect from Microsoft.
    response.set_cookie(
        LOGIN_COOKIE,
        f"{state}.{nonce}.{verifier}",
        max_age=LOGIN_SECONDS,
        path="/auth",
        secure=config.secure,
        httponly=True,
        samesite="lax",
    )
    return response


def callback(request: Request):
    config = required()
    try:
        state, nonce, verifier = request.cookies.get(LOGIN_COOKIE, "").split(".")
        query = request.query_params
        if not state or not same(query.get("state", ""), state):
            raise ValueError("state")
        if "error" in query or not query.get("code"):
            raise ValueError("refused")
        token = start_session(claims(config, query["code"], verifier, nonce))
    except Exception as e:  # noqa: BLE001 - every failure looks the same to the browser
        # The class only: messages can quote codes, tokens or the provider's text.
        print("Sign-in failed:", type(e).__name__, flush=True)
        response = RedirectResponse("/?signin=failed", 302)
    else:
        response = RedirectResponse("/", 302)
        response.set_cookie(
            config.cookie,
            token,
            max_age=SESSION_SECONDS,
            path="/",
            secure=config.secure,
            httponly=True,
            samesite="strict",
        )
    response.delete_cookie(LOGIN_COOKIE, path="/auth", secure=config.secure, httponly=True, samesite="lax")
    return response


def logout(request: Request, x_cortex: str = Header(default="")):
    if x_cortex != "1":
        raise HTTPException(403, "Missing X-Cortex header")
    response = JSONResponse({"ok": True})
    config = settings()[0]
    if config:
        person = session_person(request.cookies)
        if token := request.cookies.get(config.cookie):
            with store.db() as c:
                c.execute("DELETE FROM sessions WHERE token_hash=?", (hashed(token),))
                if person:
                    store.audit(c, person.id, "signout", person.id)
        response.delete_cookie(config.cookie, path="/", secure=config.secure, httponly=True, samesite="strict")
    return response


def register(app):
    app.add_api_route("/auth/status", status, methods=["GET"])
    app.add_api_route("/auth/login", login, methods=["GET"])
    app.add_api_route("/auth/callback", callback, methods=["GET"])
    app.add_api_route("/auth/logout", logout, methods=["POST"])
