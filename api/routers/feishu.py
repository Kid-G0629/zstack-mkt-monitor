# -*- coding: utf-8 -*-
"""
飞书事件回调 HTTP 路由（HTTPS 兜底方案）。
默认不注册，仅当 WebSocket 不可用时通过配置启用。
"""
import json
import logging

from fastapi import APIRouter, Request

from api.services.feishu_bot import handle_command, send_msg

logger = logging.getLogger("feishu_webhook")

router = APIRouter(prefix="/feishu", tags=["feishu"])


@router.post("/event")
async def handle_event(request: Request):
    body = await request.json()

    # URL 验证（飞书首次配置时校验）
    if body.get("type") == "url_verification":
        return {"challenge": body.get("challenge")}

    # 处理消息事件
    header = body.get("header", {})
    if header.get("event_type") == "im.message.receive_v1":
        event = body.get("event", {})
        message = event.get("message", {})
        sender = event.get("sender", {})
        msg_type = message.get("message_type", "")
        content_str = message.get("content", "{}")
        open_id = sender.get("sender_id", {}).get("open_id", "")

        if msg_type == "text" and open_id:
            try:
                content = json.loads(content_str)
                text = content.get("text", "")
            except json.JSONDecodeError:
                return {"code": 0}

            reply = await handle_command(open_id, text)
            if reply:
                await send_msg(open_id, reply)

    return {"code": 0}
