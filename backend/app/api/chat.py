"""Chat endpoint."""

import logging
import uuid

from fastapi import APIRouter, HTTPException

from app.agent.runner import run_agent_turn
from app.api.deps import GraphDep
from app.core.audit import audit_event
from app.core.exceptions import AgentExecutionError
from app.schemas.chat import ChatRequest, ChatResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["chat"])


@router.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest, graph: GraphDep) -> ChatResponse:
    """Send a message to the agent and get its reply."""
    thread_id = request.thread_id or str(uuid.uuid4())
    audit_event("chat_request", thread_id=thread_id, message_chars=len(request.message))

    try:
        answer = run_agent_turn(graph, request.message, thread_id)
    except AgentExecutionError as exc:
        logger.exception("Agent execution failed")
        audit_event("chat_failed", thread_id=thread_id, error=str(exc))
        raise HTTPException(
            status_code=502,
            detail="The language model is unavailable or failed to answer.",
        ) from exc

    return ChatResponse(thread_id=thread_id, reply=answer.reply, tools_used=answer.tools_used)
