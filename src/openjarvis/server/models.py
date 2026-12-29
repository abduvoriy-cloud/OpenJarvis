"""Pydantic request/response models for the OpenAI-compatible API."""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class ChatMessage(BaseModel):
    role: str = Field(..., min_length=1, max_length=32)
    content: str = Field(default="", max_length=200_000)
    name: Optional[str] = Field(default=None, max_length=256)
    tool_calls: Optional[List[Dict[str, Any]]] = Field(
        default=None, max_length=128
    )
    tool_call_id: Optional[str] = Field(default=None, max_length=128)


class ChatCompletionRequest(BaseModel):
    #: Optional for OpenAI compatibility; empty falls back to the server's
    #: configured default model (the WebSocket route already did this).
    model: str = Field(default="", max_length=200)
    messages: List[ChatMessage] = Field(..., max_length=200)
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1024, ge=1, le=100_000)
    stream: bool = False
    tools: Optional[List[Dict[str, Any]]] = Field(default=None, max_length=128)
    #: Project scope for remembered context and episode recording. Empty means
    #: "reuse the single known project, or stay global when several exist".
    project: str = Field(default="", max_length=64)
    #: User / tenant scope for remembered facts. Empty uses only global facts;
    #: a non-empty value reads global + this user's facts and scopes newly
    #: extracted facts to the same user.
    user_id: str = Field(default="", max_length=256)
    #: Opt out of fact and document context for this request.
    no_context: bool = False


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class UsageInfo(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class AudioMeta(BaseModel):
    url: str


class ChoiceMessage(BaseModel):
    role: str = "assistant"
    content: Optional[str] = ""
    tool_calls: Optional[List[Dict[str, Any]]] = None
    tool_call_status: Optional[str] = None
    audio: Optional[AudioMeta] = None


class ToolVerificationInfo(BaseModel):
    status: str = "not_verified"
    verifier: str = ""
    evidence: Dict[str, bool] = Field(default_factory=dict)


class SkillStepOutcomeInfo(BaseModel):
    tool_name: str
    success: bool
    verification_status: str = "not_verified"
    evidence: Dict[str, bool] = Field(default_factory=dict)
    children: List[SkillStepOutcomeInfo] = Field(default_factory=list)


class ExecutedToolResult(BaseModel):
    tool_name: str
    success: bool
    verification: ToolVerificationInfo = Field(
        default_factory=ToolVerificationInfo
    )
    skill_outcomes: List[SkillStepOutcomeInfo] = Field(default_factory=list)


class Choice(BaseModel):
    index: int = 0
    message: ChoiceMessage
    finish_reason: str = "stop"


class ComplexityInfo(BaseModel):
    score: float
    tier: str
    suggested_max_tokens: int


class ChatCompletionResponse(BaseModel):
    id: str = Field(default_factory=lambda: f"chatcmpl-{uuid.uuid4().hex[:12]}")
    object: str = "chat.completion"
    created: int = Field(default_factory=lambda: int(time.time()))
    model: str = ""
    choices: List[Choice] = Field(default_factory=list)
    usage: UsageInfo = Field(default_factory=UsageInfo)
    complexity: Optional[ComplexityInfo] = None
    tool_results: List[ExecutedToolResult] = Field(default_factory=list)
    #: Present only when the agent orchestrated specialist steps. Carries the
    #: validated plan, per-step agent/model/verification evidence and any
    #: unresolved problems, so the UI can show what JARVIS actually did instead
    #: of guessing from prose.
    orchestration: Optional[Dict[str, Any]] = None


# ---------------------------------------------------------------------------
# Streaming chunk models
# ---------------------------------------------------------------------------


class DeltaMessage(BaseModel):
    role: Optional[str] = None
    content: Optional[str] = None
    # Streaming tool_calls (OpenAI delta shape, with `index`). Present only
    # on streamed raw function-calling responses (stream:true + tools).
    tool_calls: Optional[List[Dict[str, Any]]] = None


class StreamChoice(BaseModel):
    index: int = 0
    delta: DeltaMessage
    finish_reason: Optional[str] = None


class ChatCompletionChunk(BaseModel):
    id: str = ""
    object: str = "chat.completion.chunk"
    created: int = Field(default_factory=lambda: int(time.time()))
    model: str = ""
    choices: List[StreamChoice] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Models endpoint
# ---------------------------------------------------------------------------


class ModelObject(BaseModel):
    id: str
    object: str = "model"
    created: int = Field(default_factory=lambda: int(time.time()))
    owned_by: str = "openjarvis"


class ModelListResponse(BaseModel):
    object: str = "list"
    data: List[ModelObject] = Field(default_factory=list)


__all__ = [
    "ChatCompletionChunk",
    "ChatCompletionRequest",
    "ChatCompletionResponse",
    "ChatMessage",
    "Choice",
    "ChoiceMessage",
    "ComplexityInfo",
    "DeltaMessage",
    "ModelListResponse",
    "ModelObject",
    "StreamChoice",
    "UsageInfo",
]
