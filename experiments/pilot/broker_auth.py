"""Owner-only Moomoo OAuth using documented dynamic client registration and PKCE."""

import base64
import ctypes
import fcntl
import hashlib
import json
import os
import secrets
import stat
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import webbrowser

BASE = "https://webapi.moomoo.com"
SCOPES = {"quote:read", "trade:read", "trade:write"}
AUTH_HOME = Path.home() / "Library/Application Support/EquityLivePilotAuthorization"
SERVICE = b"org.equity.live-pilot.moomoo"
ACCOUNT = b"limited-experimental-pilot"


READ_SCOPES = frozenset({"quote:read", "trade:read"})
READ_AUTH_HOME = (
    Path.home() / "Library/Application Support/EquityPublisherAuthorization"
)
READ_SERVICE = b"org.equity.publisher.moomoo.readonly"
READ_ACCOUNT = b"publisher-readonly"
READ_RESOURCE = "https://mcp.moomoo.com"
PUBLISHER_GRANT = ContextVar("publisher_grant", default=False)


@contextmanager
def publisher_grant():
    token = PUBLISHER_GRANT.set(True)
    try:
        yield
    finally:
        PUBLISHER_GRANT.reset(token)


class Unavailable(RuntimeError):
    """Diagnostic safe for publication without broker or credential values."""


class OwnerConfirmationRequired(Unavailable):
    """The brokerage requests an additional owner action."""


class OrderRejected(Unavailable):
    """The broker definitively refused this request without creating an order."""


class BeforeSubmission(Unavailable):
    """Checks failed before any order request was sent."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(path, *, method="GET", query=None, form=None, payload=None, token=None):
    if not path.startswith(("/oauth2/", "/api/v1.0/")) or ".." in path:
        raise Unavailable("invalid_moomoo_endpoint")
    headers = {"Accept": "application/json", "User-Agent": "Equity-Limited-Pilot/1.0"}
    url = BASE + path
    if query:
        url += "?" + urlencode(query)
    data = None
    if form is not None:
        data = urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if payload is not None:
        data = json.dumps(payload, allow_nan=False).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with build_opener(NoRedirect()).open(
            Request(url, data=data, method=method, headers=headers), timeout=12
        ) as resp:
            raw = resp.read(5_000_001)
            if len(raw) > 5_000_000:
                raise Unavailable("broker_response_too_large")
            return json.loads(raw)
    except HTTPError as err:
        raise Unavailable(f"moomoo_http_{err.code}") from None
    except (URLError, OSError, ValueError):
        raise Unavailable("moomoo_response_unavailable") from None


def _keychain(value=None):
    lib = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    ptr = ctypes.c_void_p
    count = ctypes.c_uint32
    find = lib.SecKeychainFindGenericPassword
    find.argtypes = [
        ptr,
        count,
        ctypes.c_char_p,
        count,
        ctypes.c_char_p,
        ctypes.POINTER(count),
        ctypes.POINTER(ptr),
        ctypes.POINTER(ptr),
    ]
    length, secret, item = count(), ptr(), ptr()
    service, account = (
        (READ_SERVICE, READ_ACCOUNT) if PUBLISHER_GRANT.get() else (SERVICE, ACCOUNT)
    )
    args = [None, len(service), service, len(account), account]
    result = find(*args, ctypes.byref(length), ctypes.byref(secret), ctypes.byref(item))
    if result not in (0, -25300):
        raise Unavailable("pilot_keychain_locked_or_denied")
    try:
        if value is None:
            return (
                json.loads(ctypes.string_at(secret, length.value))
                if not result
                else None
            )
        raw = json.dumps(value).encode()
        if result == -25300:
            add = lib.SecKeychainAddGenericPassword
            add.argtypes = [
                ptr,
                count,
                ctypes.c_char_p,
                count,
                ctypes.c_char_p,
                count,
                ctypes.c_char_p,
                ptr,
            ]
            status = add(*args, len(raw), raw, None)
        else:
            mod = lib.SecKeychainItemModifyAttributesAndData
            mod.argtypes = [ptr, ptr, count, ctypes.c_char_p]
            status = mod(item, None, len(raw), raw)
        if status:
            raise Unavailable("pilot_keychain_save_failed")
    finally:
        if secret:
            lib.SecKeychainItemFreeContent(None, secret)
        if item:
            ctypes.CDLL(
                "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
            ).CFRelease(item)


@contextmanager
def lock(name):
    home = READ_AUTH_HOME if PUBLISHER_GRANT.get() else AUTH_HOME
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = home.lstat()
    if (
        not stat.S_ISDIR(st.st_mode)
        or stat.S_IMODE(st.st_mode) != 0o700
        or st.st_uid != os.getuid()
        or home.resolve() != home
    ):
        raise Unavailable("unsafe_pilot_credential_directory")
    fd = os.open(home / name, os.O_NOFOLLOW | os.O_RDWR | os.O_CREAT, 0o600)
    try:
        # Token rotation is a short critical section shared by the read collector
        # and the order monitor. Concurrent requests reopen the settled grant.
        wait_until = time.monotonic() + (15 if name == "token.lock" else 0)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= wait_until:
                    raise Unavailable("another_authorization_in_progress") from None
                time.sleep(0.025)
        yield
    finally:
        os.close(fd)


def checked_token(raw, previous):
    if (
        not raw.get("access_token")
        or str(raw.get("token_type", "")).lower() != "bearer"
    ):
        raise Unavailable("invalid_token_response")
    scope = set(str(raw.get("scope", previous.get("scope", ""))).split())
    financial = {s for s in scope if not s.startswith("accid:")}
    expected = READ_SCOPES if PUBLISHER_GRANT.get() else SCOPES
    if financial != expected:
        raise Unavailable("pilot_grant_scope_mismatch")
    accounts = scope - financial
    if len(accounts) != 1 or not next(iter(accounts)).removeprefix("accid:").isdigit():
        raise Unavailable("one_specific_account_consent_required")
    prior_accounts = {
        s for s in previous.get("scope", "").split() if s.startswith("accid:")
    }
    if prior_accounts and prior_accounts != accounts:
        raise Unavailable("renewal_account_changed")
    return {
        **previous,
        "scope": " ".join(sorted(scope)),
        "access_token": raw["access_token"],
        "refresh_token": raw.get("refresh_token") or previous.get("refresh_token"),
        "expires": time.time() + int(raw["expires_in"]),
    }


def credential(*, rejected=None):
    with lock("token.lock"):
        record = _keychain()
        if not record:
            raise Unavailable("awaiting_moomoo_consent")
        if PUBLISHER_GRANT.get():
            checked_token({**record, "token_type": "bearer", "expires_in": 0}, record)
        needs_refresh = record["expires"] <= time.time() + 60 or (
            rejected is not None and record["access_token"] == rejected
        )
        if needs_refresh:
            if not record.get("refresh_token"):
                raise Unavailable("moomoo_reauthorization_required")
            raw = request(
                "/oauth2/token",
                method="POST",
                form={
                    "grant_type": "refresh_token",
                    "refresh_token": record["refresh_token"],
                    "client_id": record["client_id"],
                    **({"resource": READ_RESOURCE} if PUBLISHER_GRANT.get() else {}),
                },
            )
            record = checked_token(raw, record)
            if PUBLISHER_GRANT.get() and not record.get("refresh_token"):
                raise Unavailable("moomoo_reauthorization_required")
            _keychain(record)
        return record


def authorize(renew=False):
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            valid = url.path == "/callback" and secrets.compare_digest(
                query.get("state", [""])[0], state
            )
            if valid:
                result.update(
                    code=query.get("code", [""])[0], error=bool(query.get("error"))
                )
            self.send_response(200 if valid else 400)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                b"Received Moomoo authorization response. You can close this window."
                if valid
                else b"Invalid callback."
            )

    with lock("authorize.lock"), HTTPServer(("127.0.0.1", 0), Callback) as server:
        previous = _keychain()
        if previous and not renew:
            raise Unavailable("existing_pilot_grant_present")
        redirect = f"http://127.0.0.1:{server.server_port}/callback"
        publisher = PUBLISHER_GRANT.get()
        requested = " ".join(sorted(READ_SCOPES if publisher else SCOPES))
        audience = {"resource": READ_RESOURCE} if publisher else {}
        reg = request(
            "/oauth2/register",
            method="POST",
            payload={
                "client_name": "Equity Research Publisher (read-only)"
                if publisher
                else "Equity Limited Live Pilot",
                **(
                    {
                        "grant_types": ["authorization_code", "refresh_token"],
                        "response_types": ["code"],
                    }
                    if publisher
                    else {}
                ),
                "redirect_uris": [redirect],
                "token_endpoint_auth_method": "none",
                "scope": requested,
            },
        )
        if not reg.get("client_id") or reg.get("redirect_uris") != [redirect]:
            raise Unavailable("provider_client_registration_unverified")
        auth = (
            BASE
            + "/oauth2/authorize/confirm?"
            + urlencode(
                {
                    "client_id": reg["client_id"],
                    "redirect_uri": redirect,
                    "response_type": "code",
                    "scope": requested,
                    **audience,
                    "state": state,
                    "code_challenge_method": "S256",
                    "code_challenge": base64.urlsafe_b64encode(
                        hashlib.sha256(verifier.encode()).digest()
                    )
                    .rstrip(b"=")
                    .decode(),
                }
            )
        )
        if not webbrowser.open(auth, new=2):
            raise Unavailable("owner_browser_unavailable")
        print(
            "Moomoo consent opened in the owner browser. The loopback callback is waiting for 30 minutes.",
            flush=True,
        )
        deadline = time.monotonic() + 1800
        server.timeout = 1
        while not result and time.monotonic() < deadline:
            server.handle_request()
        if not result.get("code") or result["error"]:
            raise Unavailable("moomoo_consent_incomplete")
        raw = request(
            "/oauth2/token",
            method="POST",
            form={
                "grant_type": "authorization_code",
                "client_id": reg["client_id"],
                "code": result["code"],
                "redirect_uri": redirect,
                "code_verifier": verifier,
                **audience,
            },
        )
        with lock("token.lock"):
            updated = checked_token(
                raw,
                {
                    "client_id": reg["client_id"],
                    "created": previous["created"] if previous else time.time(),
                },
            )
            accounts = {s for s in updated["scope"].split() if s.startswith("accid:")}
            if (
                len(accounts) != 1
                or not next(iter(accounts)).removeprefix("accid:").isdigit()
            ):
                raise Unavailable("grant_one_specific_account_required")
            if previous and accounts != {
                s for s in previous["scope"].split() if s.startswith("accid:")
            }:
                raise Unavailable("renewal_account_changed")
            if publisher and not updated.get("refresh_token"):
                raise Unavailable("publisher_refresh_token_missing")
            _keychain(updated)
        print(
            "Broker grant stored in the macOS Keychain. Account and market verification remain independently required."
        )


if __name__ == "__main__":
    try:
        if sys.argv[1:] in (
            ["authorize-publisher"],
            ["authorize-publisher", "--renew"],
        ):
            with publisher_grant():
                authorize(renew="--renew" in sys.argv[1:])
        elif sys.argv[1:] == ["authorize"]:
            authorize()
        elif sys.argv[1:] == ["authorize", "--renew"]:
            authorize(renew=True)
        elif sys.argv[1:] == ["status"]:
            credential()
            print("Required pilot OAuth scopes granted.")
        else:
            raise SystemExit("Use authorize or status.")
    except Unavailable as exc:
        raise SystemExit(str(exc))
