"""Conversation API contracts. Model text is explicitly marked untrusted."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConversationCreate(StrictModel):
    title: str = Field(default="New conversation", min_length=1, max_length=120)


class ConversationRead(StrictModel):
    conversation_id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int


class MessageCreate(StrictModel):
    content: str = Field(min_length=1, max_length=40_000)


class MessageRead(StrictModel):
    message_id: str
    role: Literal["user", "assistant"]
    content: str
    status: Literal["complete", "failed"]
    model_id: str | None
    error_code: str | None
    created_at: str
    output_trust: Literal["untrusted"] | None = None


class ConversationDetail(StrictModel):
    conversation_id: str
    title: str
    created_at: str
    updated_at: str
    messages: list[MessageRead]


class ConversationTurn(StrictModel):
    user_message: MessageRead
    assistant_message: MessageRead
    output_trust: Literal["untrusted"] = "untrusted"
    replayed: bool = False
