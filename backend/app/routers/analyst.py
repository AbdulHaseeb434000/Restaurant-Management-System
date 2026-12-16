"""AI Business Analyst API: ask questions about the business in plain language. Read-only."""

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import analyst
from ..config import settings
from ..models import User
from ..security import require_roles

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


def _analyst_user(user: User = Depends(require_roles(*[r for r in analyst.ANALYST_ROLES if r != "admin"]))) -> User:
    return user


@router.get("/status")
def status(_: User = Depends(_analyst_user)):
    return {"configured": analyst.analyst_configured(), "model": settings.analyst_model}


@router.post("/ask", response_model=AskResponse)
async def ask(body: AskRequest, user: User = Depends(_analyst_user)):
    if not analyst.analyst_configured():
        raise HTTPException(
            status_code=503,
            detail="The AI Business Analyst is off: add OPENAI_API_KEY to backend/.env and restart the backend.",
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
    if openai is not None:
        if isinstance(exc, openai.AuthenticationError):
            return "OpenAI rejected the API key. Check OPENAI_API_KEY in backend/.env and restart the backend."
        if isinstance(exc, openai.PermissionDeniedError):
            return f"Your OpenAI account can't use the model '{settings.analyst_model}'. Set ANALYST_MODEL in backend/.env to a model you have access to."
        if isinstance(exc, openai.NotFoundError):
            return f"OpenAI doesn't know the model '{settings.analyst_model}'. Set ANALYST_MODEL in backend/.env to a valid model."
        if isinstance(exc, openai.RateLimitError):
            return "OpenAI says the account is over its rate limit or out of credit. Try again shortly or check your OpenAI billing."
        if isinstance(exc, openai.APIConnectionError):
            return "Couldn't reach OpenAI. Check the server's internet connection and try again."
    log.exception("AI Business Analyst failed")
    return "The AI Business Analyst hit an error answering that. Please try again."
