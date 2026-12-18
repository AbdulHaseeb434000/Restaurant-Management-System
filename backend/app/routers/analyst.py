"""AI Business Analyst API: ask questions about the business in plain language. Read-only."""

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import analyst
from ..config import settings
from ..models import User
from ..security import require_permission

router = APIRouter(prefix="/api/analyst", tags=["analyst"])
log = logging.getLogger("uvicorn.error")

MAX_HISTORY = 20


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    history: list[ChatMessage] = Field(default_factory=list, max_length=50)


class Source(BaseModel):
    key: str
    title: str
    date_from: str
    date_to: str


class AskResponse(BaseModel):
    answer: str
    sources: list[Source]


def _analyst_user(user: User = Depends(require_permission(analyst.ANALYST_PERMISSION))) -> User:
    return user


@router.get("/status")
def status(_: User = Depends(_analyst_user)):
    return {"configured": analyst.analyst_configured(), "model": settings.analyst_model}


@router.post("/ask", response_model=AskResponse)
async def ask(body: AskRequest, user: User = Depends(_analyst_user)):
    if not analyst.analyst_configured():
        raise HTTPException(
            status_code=503,
            detail=analyst.NOT_CONFIGURED.format(what="The AI Business Analyst is"),
        )
    history = [m.model_dump() for m in body.history[-MAX_HISTORY:]]
    try:
        return await analyst.answer_question(user, body.question.strip(), history)
    except Exception as exc:  # turn provider/agent failures into a readable message, never a stack trace
        raise HTTPException(status_code=502, detail=_friendly_error(exc)) from exc


def _friendly_error(exc: Exception) -> str:
    from agents.exceptions import MaxTurnsExceeded

    try:
        import openai
    except ImportError:  # pragma: no cover
        openai = None

    if isinstance(exc, MaxTurnsExceeded):
        return "That question needed too many steps. Try asking something narrower, e.g. one report or one period."
    model = settings.analyst_model
    if openai is not None:
        if isinstance(exc, openai.AuthenticationError):
            return "The AI provider rejected the API key. Check OPENAI_API_KEY in the server's .env file and restart the backend."
        if isinstance(exc, openai.PermissionDeniedError):
            return f"The AI provider account can't use the model '{model}'. Set ANALYST_MODEL in the server's .env file to a model you have access to."
        if isinstance(exc, openai.NotFoundError):
            return (f"The AI provider doesn't know the model '{model}'. Check ANALYST_MODEL (and OPENAI_BASE_URL, if set) "
                    "in the server's .env file.")
        if isinstance(exc, openai.RateLimitError) or getattr(exc, "status_code", None) == 402:
            return "The AI provider says the account is over its rate limit or out of credit. Try again shortly or check the account's billing."
        if isinstance(exc, openai.APIConnectionError):
            return ("Couldn't reach the AI provider. Check the server's internet connection (and OPENAI_BASE_URL, if set) "
                    "and try again.")
    log.exception("AI Business Analyst failed")
    return "The AI Business Analyst hit an error answering that. Please try again."
