# -*- coding: utf-8 -*-
"""
飞书 WebSocket 长连接事件接收客户端。

使用飞书官方 Python SDK lark-oapi 建立长连接。
SDK 内部处理建连、鉴权、心跳、重连等。
cli.start() 为阻塞调用，运行在独立后台线程。
"""
import asyncio
import json
import logging
import threading
from typing import Optional

import lark_oapi as lark

from config.feishu_config import FEISHU_APP_ID, FEISHU_APP_SECRET
from .feishu_bot import handle_command, send_msg

logger = logging.getLogger("feishu_ws")

_cli: Optional[lark.ws.Client] = None
_thread: Optional[threading.Thread] = None
_running = False


def _on_message(data: lark.im.v1.P2ImMessageReceiveV1) -> None:
    """处理 im.message.receive_v1 事件（SDK 回调，运行在 SDK 线程）"""
    event = data.event
    if not event:
        return

    message = event.message
    sender = event.sender
    if not message or not sender:
        return

    msg_type = message.message_type
    if msg_type != "text":
        return

    open_id = ""
    if sender.sender_id:
        open_id = sender.sender_id.open_id
    if not open_id:
        return

    content_str = ""
    if message.body:
        content_str = message.body.content or "{}"
    try:
        content = json.loads(content_str)
        text = content.get("text", "")
    except json.JSONDecodeError:
        return

    # SDK 回调是同步的，需在新事件循环中执行异步命令
    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        reply = loop.run_until_complete(handle_command(open_id, text))
        if reply:
            loop.run_until_complete(send_msg(open_id, reply))
        loop.close()
    except Exception as e:
        logger.error(f"Error handling message: {e}")


def _run_client():
    """在独立线程中运行 SDK 客户端（阻塞，直到 stop 被调用）"""
    global _cli, _running
    _running = True

    event_handler = lark.EventDispatcherHandler.builder("", "") \
        .register_p2_im_message_receive_v1(_on_message) \
        .build()

    try:
        _cli = lark.ws.Client(
            FEISHU_APP_ID,
            FEISHU_APP_SECRET,
            event_handler=event_handler,
            log_level=lark.LogLevel.INFO,
        )
        logger.info("Feishu WS client starting (SDK mode)...")
        _cli.start()  # 阻塞，直到主动 stop 或连接断开
    except Exception as e:
        logger.error(f"Feishu WS client error: {e}")
    finally:
        _running = False


def start_ws_client():
    """启动飞书 WebSocket 客户端（后台线程）"""
    global _thread, _running
    if _running:
        logger.info("Feishu WS client already running")
        return

    _thread = threading.Thread(target=_run_client, daemon=True, name="feishu-ws")
    _thread.start()
    logger.info("Feishu WS client thread started")


def stop_ws_client():
    """停止飞书 WebSocket 客户端"""
    global _cli, _running, _thread
    _running = False

    if _cli:
        try:
            # SDK 没有公开 stop 方法，尝试内部断开连接
            logger.info("Disconnecting Feishu WS client...")
            try:
                loop = asyncio.new_event_loop()
                loop.run_until_complete(_cli._disconnect())
                loop.close()
            except RuntimeError:
                pass
        except Exception:
            pass
        _cli = None

    _thread = None
    logger.info("Feishu WS client stopped (daemon thread will exit)")
