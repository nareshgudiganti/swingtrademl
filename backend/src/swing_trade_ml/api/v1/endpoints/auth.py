"""Dashboard login (local + Google) and the Zerodha Kite OAuth flow."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.api.deps import CurrentUser, DbSession, require_auth
from swing_trade_ml.api.rate_limit import auth_limit, public_limit
from swing_trade_ml.api.v1.endpoints.invites import code_matches, normalise_email
from swing_trade_ml.brokers.kite import kite_broker
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.password_policy import check_password
from swing_trade_ml.core.security import create_access_token, hash_password, verify_password
from swing_trade_ml.db.models.invites import InviteRequest
from swing_trade_ml.db.models.session import BrokerSession, User
from swing_trade_ml.schemas import (
    CurrentUserOut,
    KiteLoginResponse,
    KiteSessionResponse,
    LoginCodeExchange,
    LoginRequest,
    MessageResponse,
    PasswordChangeRequest,
    SignupRequest,
    TokenResponse,
)
from swing_trade_ml.services import account_deletion, audit, login_codes
from swing_trade_ml.services.capabilities import capability_allowed_for_system

router = APIRouter(prefix="/auth", tags=["auth"])
log = get_logger(__name__)


def issue_token(user: User) -> TokenResponse:
    """A session token naming the account by id and by its current session version."""
    return TokenResponse(
        access_token=create_access_token(user.username, {"uid": user.id, "tv": user.token_version or 0}),
        expires_in_minutes=settings.JWT_EXPIRE_MINUTES,
    )


@router.get("/options", dependencies=[Depends(public_limit)])
def auth_options(db: DbSession) -> dict[str, bool]:
    """What the login page may offer. Public: it is read before anyone is signed in.
    `invites`: people may ask for an invite (sign-up with an approved invite code works even
    while `signup_allowed` is off). `google`: the Google button will work."""
    return {
        # ALLOW_SIGNUP, narrowed by an admin "off" in the capability registry (#335).
        "signup_allowed": capability_allowed_for_system(db, "account.open_signup"),
        "invites": True,
        "google": settings.google_oauth_configured,
    }


LOCKOUT_THRESHOLD = 5
LOCKOUT_MINUTES = 15
LOGIN_FAILED = "Incorrect username or password. After several wrong tries, sign-in pauses for 15 minutes."
CURRENT_PASSWORD_WRONG = "Your current password is not right."
PASSWORD_CHANGE_LOCKED = "Too many wrong tries. Please wait 15 minutes and try again."
# Compared against when there is no real hash, so an unknown username takes as
# long to refuse as a wrong password (no timing hint that the account exists).
_DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")


def _is_locked(user: User, now: datetime) -> bool:
    return user.locked_until is not None and user.locked_until > now


def _count_wrong_password(user: User, now: datetime) -> bool:
    """One more wrong password for this account. True when it has just been locked."""
    user.failed_login_count = (user.failed_login_count or 0) + 1
    if user.failed_login_count >= LOCKOUT_THRESHOLD:
        user.failed_login_count = 0
        user.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)
        return True
    return False


@router.post("/password", response_model=TokenResponse, dependencies=[Depends(auth_limit)])
def change_password(
    payload: PasswordChangeRequest, user: CurrentUser, db: DbSession, request: Request
) -> TokenResponse:
    """Change your own password. Every other session of this account ends; this one gets a fresh token.
    Wrong current passwords count toward the same lock as sign-in, so a stolen session can't be used
    to guess the password."""
    db.refresh(user, with_for_update=True)
    now = datetime.now(UTC)
    if _is_locked(user, now):
        verify_password(payload.current_password, _DUMMY_HASH)
        audit.record(
            db,
            "auth.password_change_locked",
            actor=user,
            target_type="user",
            target_id=user.id,
            request=request,
        )
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, PASSWORD_CHANGE_LOCKED)
    if not user.hashed_password or not verify_password(payload.current_password, user.hashed_password):
        locked = bool(user.hashed_password) and _count_wrong_password(user, now)
        audit.record(
            db,
            "auth.password_change_failed",
            actor=user,
            target_type="user",
            target_id=user.id,
            after={"locked_minutes": LOCKOUT_MINUTES} if locked else None,
            request=request,
        )
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, CURRENT_PASSWORD_WRONG)
    problems = check_password(payload.new_password, email=user.email, name=user.full_name)
    if problems:  # only NEW passwords are checked; existing ones keep working at login
        raise HTTPException(status.HTTP_400_BAD_REQUEST, " ".join(problems))
    user.failed_login_count = 0
    user.hashed_password = hash_password(payload.new_password)
    user.token_version = (user.token_version or 0) + 1
    audit.record(
        db, "auth.password_change", actor=user, target_type="user", target_id=user.id, request=request
    )
    db.commit()
    return issue_token(user)


@router.post("/logout-all", response_model=MessageResponse)
def logout_everywhere(user: CurrentUser, db: DbSession, request: Request) -> MessageResponse:
    """End every session of this account, on every device."""
    user.token_version = (user.token_version or 0) + 1
    audit.record(db, "auth.logout_all", actor=user, target_type="user", target_id=user.id, request=request)
    db.commit()
    return MessageResponse(message="Signed out on every device.")


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(auth_limit)])
def login(payload: LoginRequest, db: DbSession, request: Request) -> TokenResponse:
    """One message for every failure (unknown user, wrong password, locked,
    Google-only account) so the answer never tells whether an account exists."""
    user = db.execute(
        select(User).where(User.username == payload.username).with_for_update()
    ).scalar_one_or_none()
    if user is None and "@" in payload.username:
        # Sign in with the account's email too. Only when exactly one account has it (emails
        # are unique, but older rows were stored with their original capitals).
        matches = (
            db.execute(
                select(User)
                .where(func.lower(User.email) == payload.username.lower())
                .with_for_update()
                .limit(2)
            )
            .scalars()
            .all()
        )
        user = matches[0] if len(matches) == 1 else None
    now = datetime.now(UTC)
    who = payload.username[:128]

    def refuse(action: str, **after: object) -> HTTPException:
        audit.record(
            db,
            action,
            actor=user,
            actor_label=who,
            target_type="user",
            target_id=who,
            after=after or None,
            request=request,
        )
        db.commit()
        return HTTPException(status.HTTP_401_UNAUTHORIZED, LOGIN_FAILED)

    if user is None or not user.hashed_password:
        verify_password(payload.password, _DUMMY_HASH)
        raise refuse("auth.login_failed", why="unknown_or_no_password")
    if _is_locked(user, now):
        verify_password(payload.password, _DUMMY_HASH)
        raise refuse("auth.login_while_locked")
    if not verify_password(payload.password, user.hashed_password):
        if _count_wrong_password(user, now):
            raise refuse("auth.locked", minutes=LOCKOUT_MINUTES)
        raise refuse("auth.login_failed", failed_count=user.failed_login_count)
    if not user.is_active:
        # Same answer as a wrong password: a disabled account doesn't confirm the password was right.
        raise refuse("auth.login_disabled")
    if account_deletion.blocks_sign_in(db, user):
        # Deletion confirmed: same answer as a wrong password. The emailed link is the way back.
        raise refuse("auth.login_deleting")
    if (
        settings.REQUIRE_EMAIL_VERIFICATION
        and user.auth_provider == "local"
        and user.email_verified_at is None
        and user.role != "owner"
        and not user.is_superuser
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Please verify your email first")

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    audit.record(
        db, "auth.login", actor=user, actor_label=who, target_type="user", target_id=user.id, request=request
    )
    db.commit()
    return issue_token(user)


@router.post(
    "/signup",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(auth_limit)],
)
def signup(payload: SignupRequest, db: DbSession, request: Request) -> TokenResponse:
    """Sign-up by invite only.

    This route needs a valid `invite_code` the owner approved in Admin > Invites, for the same
    email, used once. It checks the invite BEFORE it looks at any account, so a caller without an
    invite learns nothing about which usernames or emails exist. Open public registration lives
    at `POST /auth/register` (behind ALLOW_SIGNUP, same answer for new and existing emails),
    never here. The new account is an ordinary member: never owner, never tester, never the
    real account.
    """
    invite: InviteRequest | None = None
    code = (payload.invite_code or "").strip()
    email = payload.email.strip() if payload.email and payload.email.strip() else None
    if code:
        email = normalise_email(email or "")
        invite = _claim_invite(db, email, code)
        if invite is None:
            audit.record(
                db,
                "auth.signup_invite_refused",
                actor_label=payload.username[:128],
                target_type="invite",
                request=request,
            )
            db.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, INVITE_REFUSED)
    else:
        # No invite: refused before any account lookup, whatever ALLOW_SIGNUP says.
        raise HTTPException(status.HTTP_403_FORBIDDEN, SIGNUP_CLOSED)
    problems = check_password(payload.password, email=email)
    if problems:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, " ".join(problems))

    exists = db.execute(select(User).where(User.username == payload.username)).scalar_one_or_none()
    if exists:
        raise HTTPException(status.HTTP_409_CONFLICT, SIGNUP_UNAVAILABLE)
    if email is not None:
        email_taken = db.execute(
            select(User.id).where(func.lower(User.email) == email.lower()).limit(1)
        ).first()
        if email_taken:
            raise HTTPException(status.HTTP_409_CONFLICT, SIGNUP_UNAVAILABLE)

    now = datetime.now(UTC)
    user = User(
        username=payload.username,
        email=email,
        hashed_password=hash_password(payload.password),
        auth_provider="local",
        is_active=True,
        # Spelled out, never inferred: a self-made account is an ordinary member on the default plan.
        role="member",
        is_superuser=False,
        last_login_at=now,
    )
    db.add(user)
    db.flush()
    if invite is not None:
        invite.used_at = now
        invite.user_id = user.id
        invite.code_hash = None  # used once; the code can never be spent again
    audit.record(
        db,
        "auth.signup",
        actor=user,
        target_type="user",
        target_id=user.id,
        after={"via": "invite" if invite is not None else "open", "invite_id": invite.id if invite else None},
        request=request,
    )
    db.commit()
    db.refresh(user)

    log.info("auth.signup", username=user.username, via="invite" if invite is not None else "open")
    return issue_token(user)


# One answer for a taken username and a taken email, so the message does not say which one exists.
SIGNUP_UNAVAILABLE = (
    "We could not create an account with those details. Try a different username or email, "
    "or sign in if you already have an account."
)
SIGNUP_CLOSED = "Sign-up is by invite only. Ask for an invite on the front page."
INVITE_REFUSED = (
    "This invite link doesn't match that email, or it has already been used. "
    "Check the link the owner sent you, or ask for a new one."
)


def _claim_invite(db: Session, email: str, code: str) -> InviteRequest | None:
    """The approved, unused invite for this email whose code matches; locked for this sign-up."""
    if not email:
        return None
    rows = (
        db.execute(
            select(InviteRequest)
            .where(
                InviteRequest.email == email,
                InviteRequest.status == "approved",
                InviteRequest.used_at.is_(None),
                InviteRequest.code_hash.is_not(None),
            )
            .with_for_update()
        )
        .scalars()
        .all()
    )
    for row in rows:
        if code_matches(code, row.code_hash):
            return row
    return None


@router.get("/me", response_model=CurrentUserOut)
def me(user: CurrentUser) -> User:
    return user


@router.get("/kite/login", response_model=KiteLoginResponse, dependencies=[Depends(auth_limit)])
def kite_login() -> KiteLoginResponse:
    """Start the Kite login. Must be repeated every trading day."""
    if not settings.kite_configured:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "KITE_API_KEY and KITE_API_SECRET are not configured in .env",
        )
    return KiteLoginResponse(
        login_url=kite_broker.login_url(),
        instructions=(
            "Open this URL, log in to Zerodha, and you will be redirected back "
            "automatically. Kite access tokens expire daily at ~06:00 IST, so this "
            "must be repeated each trading morning."
        ),
    )


@router.get("/kite/callback", response_class=HTMLResponse, dependencies=[Depends(auth_limit)])
def kite_callback(request_token: str, db: DbSession) -> HTMLResponse:
    """Kite redirects the browser here with a request_token.

    Returns HTML rather than JSON because a human's browser lands on this page —
    Kite controls the redirect and cannot be asked to send an API key header,
    which is also why this route sits outside the X-API-Key guard.
    """
    try:
        session = kite_broker.complete_login(request_token, db)
    except Exception as exc:  # noqa: BLE001
        log.error("auth.kite.callback_failed", error=str(exc))
        return HTMLResponse(_page("❌", "Kite login failed", str(exc), ok=False), status_code=400)

    return HTMLResponse(
        _page(
            "✅",
            "Kite login successful",
            f"Authenticated as <b>{session.user_name or session.kite_user_id}</b>.<br>"
            f"This token is valid until roughly 06:00 IST tomorrow.<br>"
            f"You can close this tab.",
            ok=True,
        )
    )


@router.post("/kite/auto-login", dependencies=[Depends(require_auth)])
def kite_auto_login(db: DbSession, check_only: bool = False) -> dict[str, object]:
    """Trigger the unattended login on demand, rather than waiting for 06:10.

    Guarded explicitly because this router is mounted without the global auth
    dependency (the Kite and Google callbacks must be reachable by a browser
    that cannot send headers). An open endpoint here would let anyone spend
    authentication attempts against the operator's Zerodha account.

    `check_only=true` stops before submitting a TOTP code — it reports which
    2FA types Zerodha will actually accept, which is the usual reason a
    correctly-configured auto-login still fails.
    """
    if check_only:
        return kite_broker.login_diagnostics()

    try:
        session = kite_broker.auto_login(db)
    except Exception as exc:
        log.error("auth.kite.auto_login_failed", error=str(exc))
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    return {
        "ok": True,
        "kite_user_id": session.kite_user_id,
        "user_name": session.user_name,
        "expires_at": session.expires_at.isoformat() if session.expires_at else None,
    }


# Needs a login: it names the owner's Zerodha client ID and name, and was public until 2026-10-14.
@router.get("/kite/session", response_model=KiteSessionResponse, dependencies=[Depends(require_auth)])
def kite_session(db: DbSession) -> KiteSessionResponse:
    session = db.execute(
        select(BrokerSession)
        .where(BrokerSession.is_active.is_(True))
        .order_by(BrokerSession.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()

    if session is None:
        return KiteSessionResponse(authenticated=False)
    return KiteSessionResponse(
        authenticated=kite_broker.is_authenticated,
        kite_user_id=session.kite_user_id,
        user_name=session.user_name,
        expires_at=session.expires_at,
    )


# ------------------------------------------------------------- google oauth --

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
_STATE_TTL_SECONDS = 600
#: After the callback the browser has this long to swap its one-time code (login_codes allows 60 s).
_BIND_AFTER_CALLBACK_SECONDS = 120

#: Issue #373: a Google sign-in must finish in the browser that started it.
#: /google/login gives the browser a random secret in this HttpOnly cookie and
#: remembers only its hash next to the state. /google/callback accepts a state
#: only from the browser holding that secret (checked before Google is called),
#: and the one-time login code is bound to the same secret, so neither a
#: captured state nor a captured login code works from another browser.
#: SameSite=Lax: Google's redirect back is a top-level GET, which still carries it.
GOOGLE_BIND_COOKIE = "stml_google_bind"

#: CSRF state tokens issued by /google/login, consumed once by /google/callback,
#: mapped to (issued at, hash of the browser secret).
#: An in-memory dict is enough here: this only ever needs to survive the few
#: seconds between the two, and only the `api` container (the one instance
#: with a published port a browser can reach, run as a single uvicorn worker)
#: ever serves this flow. Running more workers would need a shared store.
_oauth_states: dict[str, tuple[float, str]] = {}


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _issue_state(browser_secret: str) -> str:
    now = time.monotonic()
    for token, (issued_at, _) in list(_oauth_states.items()):
        if now - issued_at > _STATE_TTL_SECONDS:
            del _oauth_states[token]

    token = secrets.token_urlsafe(24)
    _oauth_states[token] = (now, _hash_secret(browser_secret))
    return token


def _consume_state(token: str, browser_secret: str) -> bool:
    """True only for a live, unused state issued to the browser holding `browser_secret`.
    The state is spent either way: one try per login attempt."""
    entry = _oauth_states.pop(token, None)
    if entry is None or not browser_secret:
        return False
    issued_at, secret_hash = entry
    if (time.monotonic() - issued_at) > _STATE_TTL_SECONDS:
        return False
    return hmac.compare_digest(secret_hash, _hash_secret(browser_secret))


def _set_bind_cookie(response: Response, secret: str, max_age: int) -> None:
    response.set_cookie(
        GOOGLE_BIND_COOKIE,
        secret,
        max_age=max_age,
        path=f"{settings.API_V1_PREFIX}/auth/google",
        secure=settings.GOOGLE_REDIRECT_URL.lower().startswith("https://"),
        httponly=True,
        samesite="lax",
    )


def _clear_bind_cookie(response: Response) -> None:
    response.delete_cookie(
        GOOGLE_BIND_COOKIE,
        path=f"{settings.API_V1_PREFIX}/auth/google",
        secure=settings.GOOGLE_REDIRECT_URL.lower().startswith("https://"),
        httponly=True,
        samesite="lax",
    )


@router.get("/google/login", dependencies=[Depends(auth_limit)])
def google_login() -> RedirectResponse:
    """Redirect straight to Google's consent screen.

    A real redirect, not a JSON login_url like the Kite flow — this is meant
    to be the target of a plain "Sign in with Google" link/button, not
    fetched and re-navigated to by the SPA.
    """
    if not settings.google_oauth_configured:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Google sign-in is not configured: set GOOGLE_CLIENT_ID, "
            "GOOGLE_CLIENT_SECRET, and at least one email in "
            "GOOGLE_ALLOWED_EMAILS in .env",
        )

    browser_secret = secrets.token_urlsafe(32)
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URL,
        "response_type": "code",
        "scope": "openid email profile",
        "state": _issue_state(browser_secret),
        "access_type": "online",
        "prompt": "select_account",
    }
    response = RedirectResponse(f"{GOOGLE_AUTH_URL}?{urlencode(params)}")
    _set_bind_cookie(response, browser_secret, _STATE_TTL_SECONDS)
    return response


@router.get("/google/callback", response_model=None, dependencies=[Depends(auth_limit)])
def google_callback(
    code: str, state: str, db: DbSession, request: Request
) -> HTMLResponse | RedirectResponse:
    """Google redirects the browser here after consent.

    Errors render an HTML page (this is loaded by a browser via redirect, the
    same reason /kite/callback does); success redirects on to the SPA with a
    one-time login code in the query string for the app to swap for a session.
    """
    browser_secret = request.cookies.get(GOOGLE_BIND_COOKIE) or ""
    if not _consume_state(state, browser_secret):
        return HTMLResponse(
            _page(
                "❌", "Google login failed", "Invalid or expired login attempt — please try again.", ok=False
            ),
            status_code=400,
        )

    try:
        token_response = httpx.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "redirect_uri": settings.GOOGLE_REDIRECT_URL,
                "grant_type": "authorization_code",
            },
            timeout=10.0,
        )
        token_response.raise_for_status()
        google_access_token = token_response.json()["access_token"]

        userinfo_response = httpx.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {google_access_token}"},
            timeout=10.0,
        )
        userinfo_response.raise_for_status()
        info = userinfo_response.json()
    except httpx.HTTPError as exc:
        log.error("auth.google.token_exchange_failed", error=str(exc))
        return HTMLResponse(
            _page(
                "❌",
                "Google login failed",
                "Could not verify your Google account. Please try again.",
                ok=False,
            ),
            status_code=502,
        )

    email = (info.get("email") or "").lower()
    if not info.get("email_verified") or not email:
        return HTMLResponse(
            _page("❌", "Google login failed", "Your Google account has no verified email.", ok=False),
            status_code=400,
        )

    if email not in settings.google_allowed_emails:
        log.warning("auth.google.email_not_allowed", email=email)
        return HTMLResponse(
            _page(
                "🚫",
                "Access not permitted",
                f"<b>{email}</b> is not on this instance's allow-list "
                "(GOOGLE_ALLOWED_EMAILS in .env). Ask the owner to add it, or "
                "sign in with a different Google account.",
                ok=False,
            ),
            status_code=403,
        )

    google_id = info["sub"]
    user = db.execute(select(User).where(User.google_id == google_id)).scalar_one_or_none()

    if user is None:
        # Someone who already has a local password account, now also signing
        # in with the matching Google email — link rather than duplicate.
        user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()

    if user is None:
        username = _unique_username_from_email(db, email)
        user = User(
            username=username,
            email=email,
            hashed_password=None,
            auth_provider="google",
            google_id=google_id,
            is_active=True,
        )
        db.add(user)
        log.info("auth.google.account_created", email=email, username=username)
    elif user.google_id is None:
        user.google_id = google_id

    if not user.is_active:
        return HTMLResponse(
            _page("🚫", "Account disabled", "This account has been disabled.", ok=False),
            status_code=403,
        )

    if account_deletion.blocks_sign_in(db, user):
        return HTMLResponse(
            _page("🚫", "Account being deleted", "This account is scheduled for deletion.", ok=False),
            status_code=403,
        )

    user.last_login_at = datetime.now(UTC)
    db.commit()
    db.refresh(user)

    code = login_codes.issue(db, user, binding=browser_secret)
    db.commit()
    # A one-time code, not the session token: the address bar ends up in
    # browser history, server logs and Referer headers (spec finding S5).
    # It redeems only alongside this browser's cookie (issue #373).
    response = RedirectResponse(f"{settings.post_login_url()}/?login_code={code}")
    _set_bind_cookie(response, browser_secret, _BIND_AFTER_CALLBACK_SECONDS)
    return response


@router.post("/google/exchange", response_model=TokenResponse, dependencies=[Depends(auth_limit)])
def google_exchange(
    payload: LoginCodeExchange, db: DbSession, request: Request, response: Response
) -> TokenResponse:
    """Swap the one-time code from the Google redirect for a session. Works once, within 60 seconds,
    and only from the browser that started the sign-in (it must send the sign-in cookie)."""
    user = login_codes.redeem(db, payload.code, binding=request.cookies.get(GOOGLE_BIND_COOKIE))
    if user is None:
        db.commit()  # keep the code marked used even when the account is disabled
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "This sign-in link has expired. Please sign in again."
        )
    if account_deletion.blocks_sign_in(db, user):
        db.commit()
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "This sign-in link has expired. Please sign in again."
        )
    user.last_login_at = datetime.now(UTC)
    audit.record(
        db,
        "auth.login",
        actor=user,
        target_type="user",
        target_id=user.id,
        after={"via": "google"},
        request=request,
    )
    db.commit()
    _clear_bind_cookie(response)
    return issue_token(user)


def _unique_username_from_email(db: Session, email: str) -> str:
    base = email.split("@")[0]
    candidate = base
    suffix = 1
    while db.execute(select(User).where(User.username == candidate)).scalar_one_or_none():
        suffix += 1
        candidate = f"{base}{suffix}"
    return candidate


def _page(icon: str, title: str, body: str, ok: bool) -> str:
    colour = "#16a34a" if ok else "#dc2626"
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{title}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; display: grid;
         place-items: center; min-height: 100vh; margin: 0; background: #0f172a;
         color: #e2e8f0; }}
  .card {{ background: #1e293b; padding: 2.5rem 3rem; border-radius: 12px;
          text-align: center; max-width: 32rem; border-top: 4px solid {colour}; }}
  h1 {{ margin: 0.5rem 0; font-size: 1.35rem; }}
  p {{ color: #94a3b8; line-height: 1.6; }}
  .icon {{ font-size: 3rem; }}
</style></head>
<body><div class="card">
  <div class="icon">{icon}</div>
  <h1>{title}</h1>
  <p>{body}</p>
</div></body></html>"""
