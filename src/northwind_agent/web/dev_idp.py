"""A development identity provider for this machine only (ADR-0051).

It signs in whoever is picked, without a password, so it must never be exposed. It exists to
exercise the real OpenID Connect flow without a paid or external tenant.
"""

import html
import secrets
import time
from collections.abc import Sequence
from typing import Any
from urllib.parse import parse_qsl, urlencode

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from jwt.algorithms import RSAAlgorithm

from northwind_agent.web.auth import s256

Json = dict[str, Any]


def create_idp(issuer: str, client_id: str, redirect_uri: str, users: Sequence[str]) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = secrets.token_hex(8)
    codes: dict[str, tuple[str, str, str, float]] = {}

    def check(query: dict[str, str]) -> None:
        if query.get("client_id") != client_id or query.get("redirect_uri") != redirect_uri:
            raise HTTPException(400, "Unknown client or redirect address.")
        if query.get("code_challenge_method") != "S256" or not query.get("code_challenge"):
            raise HTTPException(400, "PKCE with S256 is required.")

    @app.get("/.well-known/openid-configuration")
    def discovery() -> Json:
        return {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/authorize",
            "token_endpoint": f"{issuer}/token",
            "jwks_uri": f"{issuer}/jwks",
        }

    @app.get("/jwks")
    def jwks() -> Json:
        public = RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
        return {"keys": [{**public, "kid": kid, "use": "sig", "alg": "RS256"}]}

    @app.get("/authorize", response_class=HTMLResponse)
    def authorize(request: Request) -> str:
        query = dict(request.query_params)
        check(query)
        links = "".join(
            f'<li><a href="/pick?{html.escape(urlencode({**query, "user": u}))}">'
            f"{html.escape(u)}</a></li>"
            for u in users
        )
        return (
            "<!doctype html><title>Development sign-in</title><h1>Development sign-in</h1>"
            f"<p>No password: for this machine only.</p><ul>{links}</ul>"
        )

    @app.get("/pick")
    def pick(request: Request) -> RedirectResponse:
        query = dict(request.query_params)
        check(query)
        if query.get("user") not in users:
            raise HTTPException(400, "Unknown user.")
        code = secrets.token_urlsafe(24)
        codes[code] = (
            query["user"],
            query.get("nonce", ""),
            query["code_challenge"],
            time.time() + 60,
        )
        back = urlencode({"code": code, "state": query.get("state", "")})
        return RedirectResponse(f"{redirect_uri}?{back}", status_code=302)

    @app.post("/token")
    async def token(request: Request) -> Json:
        form = dict(parse_qsl((await request.body()).decode("utf-8")))
        found = codes.pop(form.get("code", ""), None)
        if (
            found is None
            or found[3] < time.time()
            or form.get("client_id") != client_id
            or form.get("redirect_uri") != redirect_uri
            or s256(form.get("code_verifier", "")) != found[2]
        ):
            raise HTTPException(400, "invalid_grant")
        now = int(time.time())
        claims = {
            "iss": issuer,
            "aud": client_id,
            "sub": found[0],
            "preferred_username": found[0],
            "nonce": found[1],
            "iat": now,
            "exp": now + 300,
        }
        return {"id_token": jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})}

    return app
