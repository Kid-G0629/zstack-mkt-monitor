# -*- coding: utf-8 -*-
"""
飞书 WebSocket 长连接事件接收客户端。

使用飞书官方 Python SDK lark-oapi 建立长连接。
SDK 的 ws.Client 在模块加载时会获取事件循环，因此必须在
独立线程中导入并运行，避免与 FastAPI 的事件循环冲突。
"""
import asyncio
import json
import logging
import threading
from typing import Optional

logger = logging.getLogger("feishu_ws")

_cli = None  # type: Optional[Any]
_thread: Optional[threading.Thread] = None
_running = False


async def _process_message(open_id: str, text: str) -> None:
    """异步处理消息（在 SDK 的事件循环上运行）"""
    try:
        from .feishu_bot import handle_command, send_msg
        reply = await handle_command(open_id, text)
        if reply:
            logger.info("Replying: %s...", reply[:50])
            await send_msg(open_id, reply)
    except Exception as e:
        logger.error("Error processing message: %s", e, exc_info=True)


def _on_message(data) -> None:
    """处理 im.message.receive_v1 事件"""
    logger.info("_on_message called with data type: %s", type(data).__name__)

    event = data.event if hasattr(data, 'event') else None
    if not event:
        logger.warning("_on_message: no event in data (data=%s)", data)
        return

    message = event.message if hasattr(event, 'message') else None
    sender = event.sender if hasattr(event, 'sender') else None
    if not message or not sender:
        logger.warning("_on_message: no message or sender (message=%s, sender=%s)", message, sender)
        return

    msg_type = getattr(message, 'message_type', 'unknown')
    logger.info("Received message, type=%s, chat_type=%s",
                msg_type, getattr(message, 'chat_type', 'unknown'))

    if msg_type != "text":
        logger.info("Ignoring non-text message: %s", msg_type)
        return

    open_id = ""
    if sender.sender_id:
        open_id = sender.sender_id.open_id
    if not open_id:
        logger.warning("_on_message: no open_id in sender.sender_id")
        return

    content_str = message.content or "{}"
    try:
        content = json.loads(content_str)
        text = content.get("text", "")
        logger.info("Message from %s: %s", open_id, text[:50])
    except json.JSONDecodeError:
        logger.warning("_on_message: content json decode failed: %s", content_str)
        return

    # 调度到 SDK 当前事件循环上异步执行
    asyncio.ensure_future(_process_message(open_id, text))


def _run_client():
    """在独立线程中运行 SDK 客户端

    必须在单独线程中 import lark_oapi，因为该模块在加载时
    会调用 asyncio.get_event_loop()。在独立线程中调用会
    自动创建新的事件循环，不会与主线程冲突。
    """
    global _cli, _running
    _running = True

    # 延迟 import，确保在新线程中加载（新线程无 running loop）
    import lark_oapi as lark

    logger.info("Registering event handler: p2.im.message.receive_v1")
    builder = lark.EventDispatcherHandler.builder("", "")
    builder.register_p2_im_message_receive_v1(_on_message)
    event_handler = builder.build()
    logger.info("Event handler built, processor count: %d", len(event_handler._processorMap))

    try:
        _cli = lark.ws.Client(
            "cli_aa801837583adcbc",
            "ZbJQKL8eREcYYefS0Peg5ffyNPsjQDgx",
            event_handler=event_handler,
            log_level=lark.LogLevel.INFO,
        )
        logger.info("Feishu WS client starting...")
        _cli.start()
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
    _cli = None
    _thread = None
    logger.info("Feishu WS client stop requested (daemon thread)")
