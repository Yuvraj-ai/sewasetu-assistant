# -*- coding: utf-8 -*-
"""
Cryptographic RS256 JWT Authentication & JWKS Verification for Sewa Setu MCP subsystems.
Validates tokens issued by the Sewa Setu OAuth 2.1 authorization server against JWKS.
"""

import time
import json
import logging
from typing import Optional, Dict, Any, List, Set, Union
from urllib.parse import urljoin

import jwt
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from common.config import (
    PORTAL_URL,
    PUBLIC_BASE_URL,
    ALLOWED_ISSUERS,
)

logger = logging.getLogger("mcp.common.auth")


# ---------------------------------------------------------------------------
# Custom Exceptions
# ---------------------------------------------------------------------------

class AuthError(jwt.PyJWTError):
    """Base authentication error."""
    pass


class TokenExpiredError(AuthError, jwt.ExpiredSignatureError):
    """Token or hard session limit has expired."""
    pass


class InvalidTokenError(AuthError, jwt.InvalidTokenError):
    """Token signature, structure, or claims are invalid."""
    pass


class InsufficientScopeError(AuthError, jwt.InvalidTokenError):
    """Token does not possess the required scope."""
    pass


# ---------------------------------------------------------------------------
# JWKS Cache & Key Resolver
# ---------------------------------------------------------------------------

_JWKS_CACHE: Dict[str, Any] = {
    "keys": {},          # kid -> public key object
    "last_fetched": 0,   # unix timestamp
    "ttl": 300,          # 5 minutes cache TTL
    "jwks_raw": None,
}


def clear_jwks_cache() -> None:
    """Clear cached JWKS keys (useful for testing or key rotation)."""
    global _JWKS_CACHE
    _JWKS_CACHE["keys"] = {}
    _JWKS_CACHE["last_fetched"] = 0
    _JWKS_CACHE["jwks_raw"] = None


def set_jwks_cache(jwks_data: dict) -> None:
    """Manually populate JWKS cache (used in testing or offline environments)."""
    global _JWKS_CACHE
    _JWKS_CACHE["keys"] = {}
    for key_dict in jwks_data.get("keys", []):
        kid = key_dict.get("kid")
        if kid:
            try:
                public_key = jwt.algorithms.RSAAlgorithm.from_jwk(key_dict)
                _JWKS_CACHE["keys"][kid] = public_key
            except Exception as e:
                logger.warning("Failed to parse JWK key %s: %s", kid, e)
    _JWKS_CACHE["last_fetched"] = time.time()
    _JWKS_CACHE["jwks_raw"] = jwks_data


def fetch_jwks_from_portal() -> dict:
    """Fetch public JWKS keys from the portal's well-known endpoint."""
    jwks_url = f"{PORTAL_URL.rstrip('/')}/.well-known/jwks.json"
    try:
        resp = requests.get(jwks_url, timeout=5)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        logger.warning("Failed to fetch JWKS from %s: %s. Attempting DB fallback.", jwks_url, exc)
        # Attempt fallback to oauth_keys table if DB connection is available
        try:
            from common.db import get_db_cursor
            with get_db_cursor(commit=False) as cur:
                cur.execute("SELECT kid, private_pem FROM oauth_keys ORDER BY created_at ASC")
                rows = cur.fetchall()
                if rows:
                    keys = []
                    for row in rows:
                        kid, pem = row[0], row[1]
                        priv_key = serialization.load_pem_private_key(pem.encode("ascii"), password=None)
                        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv_key.public_key()))
                        jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
                        keys.append(jwk)
                    return {"keys": keys}
        except Exception as db_exc:
            logger.debug("DB fallback for JWKS also failed: %s", db_exc)
        raise AuthError(f"Unable to fetch JWKS from portal at {jwks_url}: {exc}") from exc


def get_public_key(kid: str, force_refresh: bool = False) -> Any:
    """Retrieve the RSA public key for a given kid, refreshing cache if necessary."""
    now = time.time()
    if not force_refresh and kid in _JWKS_CACHE["keys"]:
        return _JWKS_CACHE["keys"][kid]

    # Refresh if expired, missing, or forced
    if force_refresh or (now - _JWKS_CACHE["last_fetched"] > _JWKS_CACHE["ttl"]) or (kid not in _JWKS_CACHE["keys"]):
        try:
            jwks_data = fetch_jwks_from_portal()
            set_jwks_cache(jwks_data)
        except Exception:
            if kid in _JWKS_CACHE["keys"]:
                return _JWKS_CACHE["keys"][kid]
            raise

    if kid not in _JWKS_CACHE["keys"]:
        raise InvalidTokenError(f"Key ID '{kid}' not found in JWKS")

    return _JWKS_CACHE["keys"][kid]


# ---------------------------------------------------------------------------
# Subject & Identity Parsing
# ---------------------------------------------------------------------------

def extract_subject_identity(claims: dict) -> str:
    """Extract raw subject identity without scope prefix.

    Examples:
    - 'citizen:9876543210' -> '9876543210'
    - 'officer:sonari_bo'  -> 'sonari_bo'
    - 'admin'              -> 'admin'
    """
    sub = claims.get("sub", "")
    if ":" in sub:
        return sub.split(":", 1)[1]
    return sub


# ---------------------------------------------------------------------------
# JWT Verification
# ---------------------------------------------------------------------------

def verify_jwt_token(
    token: str,
    required_scope: Optional[str] = None,
    audience: Optional[str] = None,
    allowed_issuers: Optional[Union[List[str], Set[str], bool]] = None,
) -> dict:
    """Cryptographically decode and verify an RS256 JWT access token.

    Validates:
    - RS256 algorithm and signature against cached JWKS
    - Token expiration (`exp`)
    - Hard session limit (`session_ends`)
    - Issuer (`iss`) against ALLOWED_ISSUERS
    - Audience (`aud`) if specified
    - Required OAuth scope (`scope`)
    - Valid subject (`sub`) format and binds extracted identity to claims['identity']

    Returns decoded claims dictionary.
    """
    if not token or not isinstance(token, str):
        raise InvalidTokenError("Token must be a non-empty string")

    # Strip optional 'Bearer ' prefix
    token_str = token.strip()
    if token_str.lower().startswith("bearer "):
        token_str = token_str[7:].strip()

    # Read unverified header for kid and alg
    try:
        header = jwt.get_unverified_header(token_str)
    except Exception as e:
        raise InvalidTokenError(f"Invalid token header: {e}") from e

    alg = header.get("alg")
    if alg != "RS256":
        raise InvalidTokenError(f"Unsupported algorithm '{alg}', expected 'RS256'")

    kid = header.get("kid")
    if not kid:
        raise InvalidTokenError("Token header missing 'kid' claim")

    # Resolve public key
    try:
        public_key = get_public_key(kid)
    except InvalidTokenError:
        # Retry with force refresh in case of recent key rotation
        try:
            public_key = get_public_key(kid, force_refresh=True)
        except Exception as e:
            raise InvalidTokenError(f"Unable to find signing key for kid '{kid}': {e}") from e
    except Exception as e:
        raise InvalidTokenError(f"Error fetching signing key: {e}") from e

    # Decode and verify RS256 signature and standard claims
    decode_options = {
        "verify_signature": True,
        "verify_exp": True,
        "verify_aud": audience is not None,
        "verify_iss": False,  # Manual flexible check below
    }

    try:
        claims = jwt.decode(
            token_str,
            public_key,
            algorithms=["RS256"],
            audience=audience,
            options=decode_options,
        )
    except jwt.ExpiredSignatureError as e:
        raise TokenExpiredError("Token has expired") from e
    except jwt.InvalidTokenError as e:
        raise InvalidTokenError(f"Invalid token signature or payload: {e}") from e

    now = time.time()

    # 1. Hard Session Limit Verification (session_ends claim)
    session_ends = claims.get("session_ends")
    if session_ends is not None:
        try:
            session_ends_ts = float(session_ends)
            if now > session_ends_ts:
                raise TokenExpiredError("Hard session limit has expired")
        except (ValueError, TypeError) as e:
            raise InvalidTokenError(f"Invalid session_ends format: {session_ends}") from e

    # 2. Issuer Verification
    if allowed_issuers is not False:
        valid_issuers = ALLOWED_ISSUERS if allowed_issuers is None else set(allowed_issuers)
        token_iss = claims.get("iss")
        if not token_iss or token_iss.rstrip("/") not in {iss.rstrip("/") for iss in valid_issuers}:
            raise InvalidTokenError(f"Token issuer '{token_iss}' is not in allowed issuers: {valid_issuers}")

    # 3. Scope Verification
    if required_scope:
        token_scopes = claims.get("scope", "").split()
        if required_scope not in token_scopes:
            raise InsufficientScopeError(
                f"Token lacks required scope '{required_scope}' (present: {claims.get('scope')})"
            )

    # 4. Subject Verification & Identity Extraction
    sub = claims.get("sub", "").strip()
    if not sub:
        raise InvalidTokenError("Token missing required 'sub' claim")

    if required_scope == "citizen":
        if not sub.startswith("citizen:"):
            raise InvalidTokenError(f"Invalid subject format for citizen scope: '{sub}' (expected 'citizen:<mobile>')")
        mobile = sub.split(":", 1)[1]
        claims["mobile"] = mobile

    elif required_scope == "officer":
        if not sub.startswith("officer:"):
            raise InvalidTokenError(f"Invalid subject format for officer scope: '{sub}' (expected 'officer:<username>')")
        username = sub.split(":", 1)[1]
        claims["username"] = username

    claims["identity"] = extract_subject_identity(claims)
    return claims
