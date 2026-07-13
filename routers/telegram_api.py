"""Telegram API wrappers — send/edit/delete/forward/album/chat-member/self-delete."""

from fastapi import APIRouter
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from typing import Optional
from core.pyrogram_runner import (
    telegram_send, telegram_edit, telegram_delete, telegram_forward,
    telegram_chat_member, telegram_self_delete, telegram_resolve_file_link,
    telegram_collect_album,
)

router = APIRouter()


class SendBody(BaseModel):
    chat_id: str
    text: str


class EditBody(BaseModel):
    chat_id: str
    message_id: int
    text: str


class DeleteBody(BaseModel):
    chat_id: str
    message_id: int


class ForwardBody(BaseModel):
    from_chat_id: str
    to_chat_id: str
    message_id: int


class ChatMemberBody(BaseModel):
    chat_id: str
    user_id: int


class SelfDeleteBody(BaseModel):
    chat_id: str
    message_id: int
    minutes: int
    on_expire_text: Optional[str] = None


class FileLinkBody(BaseModel):
    chat_id: Optional[str] = None
    message_id: Optional[int] = None
    file_ref: Optional[str] = None
    bot_token_alias: Optional[str] = None


class AlbumBody(BaseModel):
    chat_id: str
    group_id: str


@router.post("/api/telegram/send")
def tg_send(body: SendBody):
    return telegram_send(body.chat_id, body.text)


@router.post("/api/telegram/edit")
def tg_edit(body: EditBody):
    return telegram_edit(body.chat_id, body.message_id, body.text)


@router.post("/api/telegram/delete")
def tg_delete(body: DeleteBody):
    return telegram_delete(body.chat_id, body.message_id)


@router.post("/api/telegram/forward")
def tg_forward(body: ForwardBody):
    return telegram_forward(body.from_chat_id, body.to_chat_id, body.message_id)


@router.post("/api/telegram/chat-member")
def tg_chat_member(body: ChatMemberBody):
    return telegram_chat_member(body.chat_id, body.user_id)


@router.post("/api/telegram/self-delete")
def tg_self_delete(body: SelfDeleteBody):
    return telegram_self_delete(body.chat_id, body.message_id, body.minutes, body.on_expire_text)


@router.post("/api/telegram/file-link")
def tg_file_link(body: FileLinkBody):
    return telegram_resolve_file_link(
        body.chat_id or "",
        body.message_id,
        body.file_ref or "",
        body.bot_token_alias or "",
    )


@router.post("/api/telegram/album")
def tg_album(body: AlbumBody):
    return telegram_collect_album(body.chat_id, body.group_id)


@router.get("/api/telegram/file_proxy/{file_ref:path}")
def tg_file_proxy(file_ref: str):
    """Proxy Telegram file URL."""
    return {"ok": False, "error": "File proxy requires bot token configuration", "file_ref": file_ref}
