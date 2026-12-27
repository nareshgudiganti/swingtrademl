"""POST /assistant/ask (TM-062 stage 1, V2-M04-T02): the owner's explainer over stored evidence.
POST /assistant/feedback (TM-064, V2-M04-T04): "helpful" or "not helpful", kept only as a count per day.

No AI provider, no network call. The question is in the request body only and is not stored or logged.
Order: the `assistant.ask` switch ("not found" while off, before sign-in), sign-in and owner, then
services/assistant/answers.py (length, refusals, scrubbing, daily count, template). Evidence is read in a
READ ONLY transaction, always the paper book: there is no `book` argument.
While off, a body that is not JSON still gets 422 and a GET 405: the framework answers those first.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, StrictBool
from sqlalchemy.orm import Session

from swing_trade_ml.api.deps import DbSession, Principal, require_owner
from swing_trade_ml.core.config import settings
from swing_trade_ml.services import ai_limits
from swing_trade_ml.services.assistant import answers
from swing_trade_ml.services.brain_observatory.db import get_readonly_db
from swing_trade_ml.services.capabilities import capability_allowed_for_system

CAPABILITY = "assistant.ask"
READ_ONLY_DEPENDS = (Depends(get_readonly_db),)


def require_assistant_switch(db: DbSession) -> None:
    """Deployment setting ALLOW_ASSISTANT (default off), narrowed by an Admin "off"."""
    # the deployment setting first: while it is off (the default) no query is made for anyone
    if not settings.ALLOW_ASSISTANT or not capability_allowed_for_system(db, CAPABILITY):
        raise HTTPException(404, "Not Found")


class _NoEchoRoute(APIRoute):
    """The framework's 422 repeats what was sent; a question may hold anything, so this route's does not."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                errors = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
                return JSONResponse({"detail": errors}, status_code=422)

        return handle


router = APIRouter(prefix="/assistant", tags=["assistant"], route_class=_NoEchoRoute)


def _now() -> datetime:
    return datetime.now(UTC)


def _limiter() -> ai_limits.Limiter:
    return ai_limits.Limiter()


class AskIn(BaseModel):
    question: str  # length is checked in answers.ask, so an over-long question is never echoed back


class FeedbackIn(BaseModel):
    helpful: StrictBool  # nothing else is read: no question, answer or comment


class FeedbackOut(BaseModel):
    counted: bool


class SentenceOut(BaseModel):
    text: str
    source: str


class SourceOut(BaseModel):
    id: str
    label: str
    as_of: date | None


class AskOut(BaseModel):
    status: str
    kind: str | None
    answer: str
    sentences: list[SentenceOut]
    sources: list[SourceOut]
    as_of: date | None
    note: str | None
    disclaimer: str


@router.post("/ask", response_model=AskOut)
def ask(
    body: AskIn,
    principal: Annotated[Principal, Depends(require_owner)],
    db: Annotated[Session, READ_ONLY_DEPENDS[0]],
) -> dict:
    user_id = principal.user.id if principal.user is not None else "api-key"
    return asdict(answers.ask(db, body.question, user_id=user_id, now=_now(), limiter=_limiter()))


@router.post("/feedback", response_model=FeedbackOut, dependencies=[Depends(require_owner)])
def feedback(body: FeedbackIn) -> dict:
    """Adds one to a daily number in Redis. No database, no user id, no log line about the answer."""
    verdict = "helpful" if body.helpful else "not_helpful"
    return {"counted": _limiter().record_feedback(verdict, _now())}
