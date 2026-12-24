"""The service token that every /v1 call needs (SEC-7, SDD 10)."""

import hmac

from fastapi import Header, HTTPException

from src.config import get_settings


def require_service_token(authorization: str | None = Header(default=None)) -> None:
    """Refuse the call unless the header is "Bearer <a configured token>". Nothing here is ever logged."""
    scheme, _, token = (authorization or "").partition(" ")
    # Bytes, because compare_digest refuses text that is not ASCII and a header can hold any byte.
    given = token.encode("utf-8")
    # A list, not a generator: every configured token is compared, whichever one matches.
    matches = [
        hmac.compare_digest(given, configured.encode("utf-8"))
        for configured in get_settings().scraper_service_tokens
    ]
    if scheme != "Bearer" or not token or not any(matches):
        raise HTTPException(401, "Unauthorized")
