# -*- coding: utf-8 -*-
"""
飞书 WebSocket 事件接收客户端（优先） & HTTPS 兜底。

流程:
1. 调用飞书 API 获取 WebSocket 连接地址
2. 建立 WSS 长连接，接收消息事件
3. 收到 im.message.receive_v1 事件后调用 handle_command 处理
4. 连接断开自动重连 (exponential backoff)
5. HTTPS 兜底: 如果 WS 建立失败，提示可切换 HTTP 模式
"""
import asyncio
import json
import logging
from typing import Optional

import httpx

from config.feishu_config import FEISHU_APP_ID, FEISHU_API_BASE
from .feishu_bot import handle_command, send_msg, get_tenant_token

logger = logging.getLogger("feishu_ws")

_ws_url: Optional[str] = None
_running = False


async def _get_ws_url() -> Optional[str]:
    """从飞书获取 WebSocket 连接地址"""
    token = await get_tenant_token()
    if not token:
        return None
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{FEISHU_API_BASE}/ws/v2/apps/{FEISHU_APP_ID}/start",
            headers={"Authorization": f"Bearer {token}"},
        )
        if resp.status_code != 200:
            logger.error(f"WS start failed: {resp.text}")
            return None
        data = resp.json()
        if data.get("code") != 0:
            logger.error(f"WS start error: {data}")
            return None
        url = data.get("data", {}).get("url", "")
        if not url:
            logger.error(f"No WS URL in response: {data}")
            return None
        return url


async def _handle_event(event_data: dict):
    """处理飞书推送的事件"""
    header = event_data.get("header", {})
    event_type = header.get("event_type", "")
    if event_type != "im.message.receive_v1":
        return

    event = event_data.get("event", {})
    message = event.get("message", {})
    sender = event.get("sender", {})

    msg_type = message.get("message_type", "")
    content_str = message.get("content", "{}")
    open_id = sender.get("sender_id", {}).get("open_id", "")

    if msg_type != "text" or not open_id:
        return

    try:
        content = json.loads(content_str)
        text = content.get("text", "")
    except json.JSONDecodeError:
        return

    reply = await handle_command(open_id, text)
    if reply:
        await send_msg(open_id, reply)


async def _ws_loop():
    """WebSocket 主循环：连接 → 监听 → 重连"""
    global _ws_url, _running
    _running = True
    retry_delay = 1

    while _running:
        try:
            if not _ws_url:
                _ws_url = await _get_ws_url()
            if not _ws_url:
                logger.warning("Failed to get WS URL, retrying in %ds...", retry_delay)
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, 60)
                continue

            import websockets
            async with websockets.connect(_ws_url) as ws:
                logger.info("Feishu WS connected")
                retry_delay = 1

                async for raw in ws:
                    try:
                        msg = json.loads(raw)
                        msg_type = msg.get("type", "")

                        if msg_type == "pong":
                            continue
                        if msg_type == "ping":
                            await ws.send(json.dumps({"type": "pong"}))
                            continue
                        if msg_type == "event":
                            asyncio.ensure_future(_handle_event(msg))
                        if "header" in msg:
                            asyncio.ensure_future(_handle_event(msg))

                    except json.JSONDecodeError:
                        continue

        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"WS connection error: {e}")
            _ws_url = None

        if not _running:
            break

        logger.info(f"WS reconnecting in {retry_delay}s...")
        await asyncio.sleep(retry_delay)
        retry_delay = min(retry_delay * 2, 60)


async def _http_fallback():
    """HTTPS 退路方案说明"""
    logger.info("HTTPS fallback: configure Feishu event callback URL to: https://<your-domain>/api/feishu/event")


async def start_ws_client():
    """启动 WebSocket 客户端（后台任务）"""
    global _running
    _running = True
    try:
        await _ws_loop()
    except Exception as e:
        logger.error(f"WS client failed, falling back to HTTP: {e}")
        await _http_fallback()


def stop_ws_client():
    """停止 WebSocket 客户端"""
    global _running
    _running = False
