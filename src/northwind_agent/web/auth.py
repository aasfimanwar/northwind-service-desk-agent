"""OpenID Connect sign-in: authorization code flow with PKCE (ADR-0051).

The application is a standard relying party, so the local development provider can be
replaced by Microsoft Entra ID through the issuer and client id. Sessions live in memory:
a restart signs everyone out.
"""

import base64
import hashlib
import secrets
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx2
import jwt

Json = dict[str, Any]
# (url, form fields or None) -> parsed JSON; None means GET
Fetch = Callable[[str, Mapping[str, str] | None], Json]
SESSION_SECONDS = 8 * 3600
LOGIN_SECONDS = 600
MAX_PENDING = 100
LOCAL = {"127.0.0.1", "localhost"}


class AuthError(Exception):
    pass


def http_fetch(url: str, form: Mapping[str, str] | None) -> Json:
    if form is None:
        response = httpx2.get(url, timeout=10)
    else:
        response = httpx2.post(url, data=dict(form), timeout=10)
    response.raise_for_status()
    data: Json = response.json()
    return data


def s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class OidcAuth:
    def __init__(
        self, *, issuer: str, client_id: str, redirect_uri: str, fetch: Fetch = http_fetch
    ) -> None:
        parts = urlsplit(issuer)
        if parts.scheme != "https" and parts.hostname not in LOCAL:
            raise ValueError("the issuer must use https unless it is on this machine")
        self.issuer, self.client_id, self.redirect_uri = issuer, client_id, redirect_uri
        self._fetch = fetch
        self._pending: dict[str, tuple[str, str, float]] = {}
        self._sessions: dict[str, tuple[str, float]] = {}

    def _discover(self) -> Json:
        found = self._fetch(f"{self.issuer.rstrip('/')}/.well-known/openid-configuration", None)
        if found.get("issuer") != self.issuer:
            raise AuthError("the provider reports a different issuer")
        return found

    def start(self) -> tuple[str, str]:
        """The provider URL to send the browser to, and the state to bind to that browser."""
        now = time.time()
        self._pending = {k: v for k, v in self._pending.items() if now - v[2] < LOGIN_SECONDS}
        while len(self._pending) >= MAX_PENDING:
            del self._pending[next(iter(self._pending))]
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        self._pending[state] = (verifier, nonce, now)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "scope": "openid profile email",
                "state": state,
                "nonce": nonce,
                "code_challenge": s256(verifier),
                "code_challenge_method": "S256",
            }
        )
        return f"{self._discover()['authorization_endpoint']}?{query}", state

    def finish(self, code: str, state: str, cookie_state: str) -> str:
        """Exchange the code, check the ID token, and return a new session id."""
        pending = self._pending.pop(state, None)
        if pending is None or not secrets.compare_digest(state.encode(), cookie_state.encode()):
            raise AuthError("this sign-in attempt is unknown or has expired")
        verifier, nonce, started = pending
        if time.time() - started > LOGIN_SECONDS:
            raise AuthError("this sign-in attempt is unknown or has expired")
        found = self._discover()
        token = self._fetch(
            found["token_endpoint"],
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "client_id": self.client_id,
                "code_verifier": verifier,
            },
        ).get("id_token", "")
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            keys = jwt.PyJWKSet.from_dict(self._fetch(found["jwks_uri"], None))
            claims = jwt.decode(
                token,
                keys[str(kid)].key,
                algorithms=["RS256"],
                audience=self.client_id,
                issuer=self.issuer,
                options={"require": ["exp", "iat", "aud", "iss"]},
            )
        except (jwt.PyJWTError, KeyError) as exc:
            raise AuthError(f"the identity token was refused: {type(exc).__name__}") from None
        if claims.get("nonce") != nonce:
            raise AuthError("the identity token belongs to another sign-in")
        user = str(claims.get("preferred_username") or claims.get("email") or "").casefold()
        if not user:
            raise AuthError("the identity token names no user")
        session = secrets.token_urlsafe(32)
        self._sessions[session] = (user, time.time() + SESSION_SECONDS)
        return session

    def user(self, session: str) -> str | None:
        found = self._sessions.get(session)
        if found is None or found[1] < time.time():
            return None
        return found[0]

    def end(self, session: str) -> None:
        self._sessions.pop(session, None)
