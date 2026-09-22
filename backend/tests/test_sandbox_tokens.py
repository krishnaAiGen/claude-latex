"""Token separation between user sessions and sandbox LLM-gateway credentials.

Code mode puts a credential inside an untrusted container: the sandbox holds a
token so it can reach our LLM gateway without ever holding the OpenRouter key.
That is only safe while the two token families stay strictly separate in BOTH
directions:

  * a user's session token must not authenticate as a sandbox — otherwise any
    logged-in user could drive the gateway directly and bill an arbitrary
    project;
  * a sandbox's token must not authenticate as a user session — otherwise
    anything that reads the config file inside the container (model-written
    code, a malicious dependency's postinstall) gets the owner's whole account.

The first direction had a real bug: python-jose treats a token with NO `aud`
claim as satisfying any expected audience, so passing `audience=` alone let a
plain session token through. `verify_gateway_token` now asserts the claim
itself. These tests pin both directions.

Run:
    pytest backend/tests/test_sandbox_tokens.py
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest
from jose import jwt

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings  # noqa: E402
from app.services.auth import create_token, decode_token  # noqa: E402
from app.services.sandbox_client import (  # noqa: E402
    GATEWAY_AUDIENCE,
    mint_gateway_token,
    sandbox_id_for,
    verify_gateway_token,
)


def test_gateway_token_is_accepted_by_the_gateway():
    claims = verify_gateway_token(mint_gateway_token("user-1", "project-1"))
    assert claims is not None
    assert claims["sub"] == "user-1"
    assert claims["project_id"] == "project-1"
    assert claims["aud"] == GATEWAY_AUDIENCE


def test_user_session_token_is_rejected_by_the_gateway():
    """The regression this file exists for."""
    assert verify_gateway_token(create_token("user-1")) is None


def test_gateway_token_is_rejected_by_user_auth():
    """A token leaked out of a sandbox must not unlock the rest of the API."""
    assert decode_token(mint_gateway_token("user-1", "project-1")) is None


def test_user_session_token_still_works():
    payload = decode_token(create_token("user-1"))
    assert payload is not None and payload["sub"] == "user-1"


@pytest.mark.parametrize("token", ["", "garbage", "a.b.c"])
def test_malformed_tokens_are_rejected(token):
    assert verify_gateway_token(token) is None


def test_token_signed_with_a_different_key_is_rejected():
    forged = jwt.encode(
        {"sub": "user-1", "project_id": "p", "aud": GATEWAY_AUDIENCE,
         "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        "not-the-real-secret", algorithm=settings.jwt_algorithm,
    )
    assert verify_gateway_token(forged) is None


def test_expired_gateway_token_is_rejected():
    expired = jwt.encode(
        {"sub": "user-1", "project_id": "p", "aud": GATEWAY_AUDIENCE,
         "exp": datetime.now(timezone.utc) - timedelta(seconds=1)},
        settings.jwt_secret, algorithm=settings.jwt_algorithm,
    )
    assert verify_gateway_token(expired) is None


def test_gateway_token_without_a_project_is_rejected():
    """Every gateway call must name a project, because every call is billed."""
    no_project = jwt.encode(
        {"sub": "user-1", "aud": GATEWAY_AUDIENCE,
         "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        settings.jwt_secret, algorithm=settings.jwt_algorithm,
    )
    assert verify_gateway_token(no_project) is None


def test_sandbox_id_is_stable_and_scoped():
    """The backend derives sandbox ids without asking the orchestrator, so the
    two derivations must agree — see orchestrator/app/docker_runtime.py."""
    a = sandbox_id_for("user-1", "project-1")
    assert a == sandbox_id_for("user-1", "project-1")
    assert a != sandbox_id_for("user-2", "project-1")
    assert a != sandbox_id_for("user-1", "project-2")
    assert len(a) == 24


def test_sandbox_id_matches_the_orchestrator_derivation():
    """Pinned against orchestrator/app/docker_runtime.py:sandbox_id_for.

    If someone changes either side, this fails instead of the backend silently
    addressing a sandbox that does not exist.
    """
    import hashlib
    expected = hashlib.sha256(b"user-1:project-1").hexdigest()[:24]
    assert sandbox_id_for("user-1", "project-1") == expected
