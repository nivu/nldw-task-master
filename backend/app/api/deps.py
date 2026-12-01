"""Authentication and role guards — FR-AUTH-01, FR-AUTH-04, FR-APPR-05.

The backend holds the service-role key and therefore bypasses RLS entirely.
That makes this module the real authorisation boundary: if a check is missing
here, no database policy will catch it. The policies in 004_rls_policies.sql
guard the browser's own connection and are defence in depth, not a substitute
for what follows.

**How a token is verified.** Supabase now signs access tokens with rotating
asymmetric keys (ES256), so there is no shared secret to verify against. The
token is handed to GoTrue, which is authoritative about both its signature and
its revocation. That is a network hop per request, cached briefly — see
`Settings.AUTH_CACHE_SECONDS`. Deliberately chosen over local JWKS
verification: at tens of users (NFR-07) the hop is free, and asking the auth
server means a deactivated session stops working within seconds rather than
whenever a cached key expires.
"""

from __future__ import annotations

import hmac
import logging
import threading
import time
from typing import Annotated, Any

from fastapi import Depends, Request

from app.api.errors import ProblemDetail
from app.config import settings
from app.domain import tokens
from app.domain.approval import Person
from app.domain.dashboard import may_view_dashboard
from app.services import supabase as db

logger = logging.getLogger("nldw-task-master")

_lock = threading.Lock()
_token_cache: dict[str, tuple[float, str]] = {}
# Personal tokens (spec 004) are cached apart from sessions so a revocation
# can drop them all at once — FR-TOK-03 says "the next request", not "within
# AUTH_CACHE_SECONDS", and clearing a dict is cheaper than being precise.
_personal_cache: dict[str, tuple[float, str]] = {}


def forget_personal_tokens() -> None:
    with _lock:
        _personal_cache.clear()


class CurrentUser(Person):
    """The signed-in person, as both an identity and an authorisation subject.

    Subclasses the domain's `Person` so it can be passed straight into
    `can_decide` / `can_view_reason` without the API layer reimplementing those
    rules or the domain importing FastAPI.
    """

    def __init__(self, profile: dict[str, Any]) -> None:
        super().__init__(
            id=profile["id"],
            role=profile["role"],
            lead_id=profile["lead_id"],
            is_active=profile["is_active"],
        )
        self.email: str = profile["email"]
        self.display_name: str = profile["display_name"]
        self.profile = profile

    @property
    def account_type(self) -> str:
        """Spec 007 FR-CRM-ACC-01 — 'staff', or 'crm_only' for a CRM-only seller."""
        return self.profile.get("account_type") or "staff"

    @property
    def is_crm_only(self) -> bool:
        return self.account_type == "crm_only"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def is_manager(self) -> bool:
        """Spec 003 FR-ROLE — runs projects, sees all effort and all money."""
        return self.role in ("manager", "admin")

    @property
    def is_lead(self) -> bool:
        """May see the team view and effort analytics.

        Managers are included: they need to know who is available to allocate.
        This grants *sight*, not approval — `can_decide` still requires being
        the person's `lead_id`, and a manager who leads nobody approves nobody.
        """
        return self.role in ("lead", "manager", "admin")

    @property
    def is_owner(self) -> bool:
        """Spec 003 FR-DASH-01 — set by migration 022 only, never by the app."""
        return self.profile.get("is_owner") is True

    @property
    def may_view_dashboard(self) -> bool:
        """Spec 003 FR-DASH-02 — the owner or someone they authorised. Not a role."""
        return may_view_dashboard(self.profile)


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ProblemDetail(401, "Sign in to continue.")
    return token.strip()


def _verify(token: str) -> str:
    """Resolve an access token to a Supabase user id, or refuse."""
    now = time.monotonic()
    with _lock:
        cached = _token_cache.get(token)
        if cached and cached[0] > now:
            return cached[1]

    try:
        from app.services.supabase import supabase

        response = supabase.auth.get_user(token)
    except Exception:
        # An invalid or expired token raises rather than returning None.
        raise ProblemDetail(401, "Your session has expired. Sign in again.") from None

    user = getattr(response, "user", None)
    if user is None or not getattr(user, "id", None):
        raise ProblemDetail(401, "Your session has expired. Sign in again.")

    user_id = str(user.id)
    with _lock:
        _token_cache[token] = (now + settings.AUTH_CACHE_SECONDS, user_id)
        if len(_token_cache) > 512:
            # Unbounded growth is the only real risk here; tokens are short
            # lived and the cache is per-process. Drop everything expired.
            for key, (expires, _) in list(_token_cache.items()):
                if expires <= now:
                    _token_cache.pop(key, None)
    return user_id


def verify_personal_token(token: str) -> str:
    """Resolve a personal access token (spec 004) to its owner's id, or refuse.

    Same cache as sessions, keyed by the hash so the plaintext is never held
    in memory longer than the request. `last_used_at` is written on a cache
    miss only — once every AUTH_CACHE_SECONDS per token, not once per call.
    """
    digest = tokens.hash_token(token)
    now = time.monotonic()
    with _lock:
        cached = _personal_cache.get(digest)
        if cached and cached[0] > now:
            return cached[1]

    row = db.get_token_by_hash(digest)
    if row is None:
        raise ProblemDetail(401, "That token is not recognised.")
    why = tokens.refusal(row)
    if why:
        raise ProblemDetail(401, why)

    from datetime import UTC, datetime

    db.touch_token(row["id"], datetime.now(UTC).isoformat())
    with _lock:
        _personal_cache[digest] = (now + settings.AUTH_CACHE_SECONDS, row["user_id"])
    return row["user_id"]


def _authenticate(request: Request) -> CurrentUser:
    """FR-AUTH-01 — every authenticated route depends on this, through
    `current_user` (TVA) or `any_account` (the shared allow-list).

    A valid token is not enough. The account must also have a profile and still
    be active: FR-AUTH-06 lets an admin deactivate someone without deleting
    their history, and an unexpired token in that person's browser must stop
    working immediately rather than at expiry.
    """
    request.state.channel = _channel(request)
    bearer = _bearer_token(request)
    if tokens.is_token(bearer):
        # Spec 004. A personal token is the person, with every check below
        # applied unchanged — and one more: FR-TOK-04, enforced by the token
        # routes, needs to know which channel this request came through.
        user_id = verify_personal_token(bearer)
        request.state.auth_via = "token"
    else:
        user_id = _verify(bearer)
        request.state.auth_via = "session"
    profile = db.get_profile(user_id)

    if profile is None:
        # Authenticated against Supabase but unknown to the portal. This is
        # what an account created outside the admin flow looks like, which
        # FR-AUTH-02 forbids — refuse rather than silently provisioning one.
        logger.warning('{"event": "auth_no_profile", "user_id": "%s"}', user_id)
        raise ProblemDetail(403, "This account has not been set up for the portal.")

    if not profile["is_active"]:
        raise ProblemDetail(403, "This account has been deactivated.")

    # Picked up by the request-logging middleware in main.py. Constitution,
    # Observability: every request logs the authenticated user's ID — and only
    # the ID, never their name, email or anything they wrote.
    request.state.user_id = profile["id"]

    return CurrentUser(profile)


def _channel(request: Request) -> str:
    """Spec 007 plan §5.1 — 'mcp' or 'web', a label for the audit only.

    No authorisation decision ever reads it. 'mcp' needs the per-process key
    that the in-process MCP bridge sends; the backend is public, so a token
    holder sending `X-Portal-Client: mcp` on their own is recorded as 'web'.
    """
    from app.mcp.server import CHANNEL_KEY  # late: the MCP module imports the app

    sent = request.headers.get("x-portal-channel-key", "")
    if sent and hmac.compare_digest(sent.encode(), CHANNEL_KEY.encode()):
        return "mcp"
    return "web"


def any_account(request: Request) -> CurrentUser:
    """Spec 007 FR-CRM-CHG-01 — staff and CRM-only accounts alike.

    Used by exactly the shared allow-list of contracts §1: `GET /me`, the
    token routes and the OAuth consent routes. Everything else goes through
    `current_user`, which refuses a CRM-only account.
    """
    return _authenticate(request)


AnyAccountDep = Annotated[CurrentUser, Depends(any_account)]


def current_user(user: AnyAccountDep) -> CurrentUser:
    """Every TVA route depends on this, directly or through a role guard.

    A CRM-only seller is refused here, once, so no TVA route needs to change
    to gain the refusal (FR-CRM-CHG-01). Their own data never reaches TVA
    either way: they are also left out of every TVA people list
    (`db.list_profiles`).
    """
    if user.is_crm_only:
        raise ProblemDetail(403, "This account is for the CRM only.")
    return user


CurrentUserDep = Annotated[CurrentUser, Depends(current_user)]


def require_lead(user: CurrentUserDep) -> CurrentUser:
    """Guards the team view and the approval queue — FR-LEAD, FR-APPR-02."""
    if not user.is_lead:
        raise ProblemDetail(403, "Only a lead, manager or admin can do that.")
    return user


def require_admin(user: CurrentUserDep) -> CurrentUser:
    """Guards the admin panel — FR-ADMIN, FR-HOL-07."""
    if not user.is_admin:
        raise ProblemDetail(403, "Only an admin can do that.")
    return user


def require_manager(user: CurrentUserDep) -> CurrentUser:
    """Guards projects, allocations and every money figure — spec 003.

    This is the visibility tier that made reversing 002 Q-05 acceptable: cost
    rates and revenue exist behind this guard and nowhere below it. A lead
    reaching a route guarded here gets the same refusal as a user.
    """
    if not user.is_manager:
        raise ProblemDetail(403, "Only a manager or admin can do that.")
    return user


def require_dashboard(user: CurrentUserDep) -> CurrentUser:
    """Guards the CEO dashboard — spec 003 FR-DASH-02.

    Deliberately independent of role: an admin or manager without the owner's
    authorisation gets the same refusal as anybody else. The detail pages the
    dashboard summarises keep their own role guards; this one neither widens
    nor narrows them.
    """
    if not user.may_view_dashboard:
        raise ProblemDetail(
            403, "The dashboard is visible only to people the owner has authorised."
        )
    return user


LeadDep = Annotated[CurrentUser, Depends(require_lead)]
ManagerDep = Annotated[CurrentUser, Depends(require_manager)]
AdminDep = Annotated[CurrentUser, Depends(require_admin)]
DashboardDep = Annotated[CurrentUser, Depends(require_dashboard)]


def _session_only(user: CurrentUser, request: Request) -> CurrentUser:
    """Spec 004 FR-TOK-04.

    A token must not be able to issue, list or revoke tokens. A leaked token
    would otherwise be able to extend its own life indefinitely; confining
    token management to a signed-in browser session means a leak is bounded by
    the token's expiry and the owner's ability to see it in a list.
    """
    if getattr(request.state, "auth_via", "session") == "token":
        raise ProblemDetail(403, "A token cannot manage tokens. Sign in to the portal to do that.")
    return user


def require_session(user: CurrentUserDep, request: Request) -> CurrentUser:
    """Guards the calendar-feed routes — a TVA account, from a browser session."""
    return _session_only(user, request)


def require_any_session(user: AnyAccountDep, request: Request) -> CurrentUser:
    """Guards the token and OAuth consent routes — any account, from a browser
    session (spec 007 contracts §1: a CRM-only seller connects Claude too)."""
    return _session_only(user, request)


SessionDep = Annotated[CurrentUser, Depends(require_session)]
AnySessionDep = Annotated[CurrentUser, Depends(require_any_session)]
