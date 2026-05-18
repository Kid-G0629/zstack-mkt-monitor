# -*- coding: utf-8 -*-
"""飞书 Bot 服务：REST API 发送消息、命令解析、命令处理"""
import json
import logging
import time
from typing import Optional

import httpx

from config.feishu_config import FEISHU_APP_ID, FEISHU_APP_SECRET, FEISHU_API_BASE, MONITOR_INTERVAL_MINUTES
from .task_store import MonitorTask, add_task, load_tasks, remove_task, get_task

logger = logging.getLogger("feishu_bot")

_token: dict = {"token": None, "expires_at": 0}


async def get_tenant_token() -> Optional[str]:
    """获取 tenant_access_token（自动缓存刷新）"""
    if _token["token"] and time.time() < _token["expires_at"] - 60:
        return _token["token"]

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{FEISHU_API_BASE}/auth/v3/tenant_access_token/internal",
            json={"app_id": FEISHU_APP_ID, "app_secret": FEISHU_APP_SECRET},
        )
        if resp.status_code != 200:
            logger.error(f"Token request failed: {resp.text}")
            return None
        data = resp.json()
        if data.get("code") != 0:
            logger.error(f"Token error: {data}")
            return None
        _token["token"] = data["tenant_access_token"]
        _token["expires_at"] = time.time() + data.get("expire", 7200)
        return _token["token"]


async def send_msg(open_id: str, content, msg_type: str = "text") -> bool:
    """向飞书用户发送消息"""
    token = await get_tenant_token()
    if not token:
        return False

    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    if msg_type == "text":
        serialized_content = json.dumps({"text": content})
    elif isinstance(content, dict):
        serialized_content = json.dumps(content)
    else:
        serialized_content = content

    payload = {
        "receive_id": open_id,
        "msg_type": msg_type,
        "content": serialized_content,
    }

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{FEISHU_API_BASE}/im/v1/messages?receive_id_type=open_id",
            headers=headers, json=payload,
        )
        if resp.status_code != 200:
            logger.error(f"Send message failed: {resp.text}")
            return False
        data = resp.json()
        if data.get("code") != 0:
            logger.error(f"Feishu API error: {data}")
            return False
        return True


async def send_alert(task: MonitorTask, report: dict, previous: dict = None):
    """发送舆情告警卡片"""
    target_display = task.target if len(task.target) <= 50 else task.target[:50] + "..."
    new_neg = report["negative_count"]
    ratio_change = 0.0
    if previous:
        prev_neg = previous.get("negative_count", 0)
        new_neg = report["negative_count"] - prev_neg
        prev_ratio = previous.get("negative_ratio", 0.0)
        ratio_change = round((report["negative_ratio"] - prev_ratio) * 100, 1)

    excerpts = report["negative_excerpts"][:5]
    excerpts_text = "\n".join(f"· [{e['nickname']}] {e['content'][:80]}" for e in excerpts) or "（无详细摘要）"

    card = {
        "config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": "🔴 小红书舆情告警"}, "template": "red"},
        "elements": [
            {"tag": "markdown", "content": f"**监控目标**: {target_display}\n**类型**: {'笔记' if task.type == 'note' else '关键词'}\n**时间**: {report['analyzed_at']}"},
            {"tag": "hr"},
            {"tag": "markdown", "content": f"**📊 负面评论**: {report['negative_count']} 条{' (新增 +' + str(new_neg) + ')' if new_neg > 0 else ''}\n**负面占比**: {report['negative_ratio']*100:.1f}%{' (较上次 +' + str(ratio_change) + '%)' if ratio_change > 0 else ''}\n**总评论**: {report['total_comments']} 条"},
            {"tag": "hr"},
            {"tag": "markdown", "content": f"**⚠️ 负面摘要**:\n{excerpts_text}"},
        ],
    }
    if task.type == "note":
        card["elements"].append({
            "tag": "action",
            "actions": [{"tag": "button", "text": {"tag": "plain_text", "content": "查看原文"}, "url": task.target, "type": "link"}],
        })

    return await send_msg(task.user_open_id, card, msg_type="interactive")


# ====== 命令解析 ======

def parse_command(text: str) -> Optional[dict]:
    """解析飞书消息文本，返回命令结构"""
    text = text.strip()
    if not text.startswith("/monitor"):
        return None
    parts = text.split(maxsplit=2)
    if len(parts) < 2:
        return {"action": "help"}
    sub = parts[1]
    if sub == "list":
        return {"action": "list"}
    if sub == "status":
        return {"action": "status"}
    if sub == "remove":
        if len(parts) < 3:
            return {"action": "help", "message": "请指定任务 ID，如：/monitor remove abc123"}
        return {"action": "remove", "task_id": parts[2]}
    if sub == "note":
        if len(parts) < 3:
            return {"action": "help", "message": "请提供笔记链接，如：/monitor note https://www.xiaohongshu.com/explore/xxx"}
        return {"action": "add_note", "target": parts[2]}
    if sub == "keyword":
        if len(parts) < 3:
            return {"action": "help", "message": "请提供关键词，如：/monitor keyword 品牌名"}
        return {"action": "add_keyword", "target": parts[2]}
    return {"action": "help"}


async def handle_command(open_id: str, text: str) -> str:
    """处理命令，返回回复文本"""
    cmd = parse_command(text)
    if cmd is None:
        return ""

    action = cmd["action"]

    if action == "help":
        return (
            "🤖 小红书舆情监控机器人\n\n"
            "命令列表：\n"
            "/monitor note <链接> — 添加笔记监控\n"
            "/monitor keyword <关键词> — 添加关键词监控\n"
            "/monitor list — 查看监控列表\n"
            "/monitor remove <id> — 移除监控\n"
            "/monitor status — 查看系统状态"
        )

    if action == "add_note":
        target = cmd["target"]
        if "xiaohongshu.com/explore/" not in target and "rednote.com/explore/" not in target:
            return "❌ 请提供有效的小红书笔记链接（需包含 xiaohongshu.com/explore/）"
        task = MonitorTask(task_type="note", target=target, user_open_id=open_id)
        if add_task(task):
            return f"✅ 已添加笔记监控！\n任务 ID: {task.id}\n系统将每 {MONITOR_INTERVAL_MINUTES} 分钟检查一次该笔记的评论，发现负面评论时自动通知你。"
        else:
            return "ℹ️ 该笔记已在监控列表中，无需重复添加。"

    if action == "add_keyword":
        target = cmd["target"]
        task = MonitorTask(task_type="keyword", target=target, user_open_id=open_id)
        if add_task(task):
            return f"✅ 已添加关键词监控！\n任务 ID: {task.id}\n关键词: {target}\n系统将每 {MONITOR_INTERVAL_MINUTES} 分钟搜索相关笔记并分析评论，发现负面评论时自动通知你。"
        else:
            return "ℹ️ 该关键词已在监控列表中，无需重复添加。"

    if action == "list":
        tasks = load_tasks()
        active = [t for t in tasks if t.status == "active"]
        if not active:
            return "📋 当前没有活跃的监控任务。\n使用 /monitor note <链接> 或 /monitor keyword <关键词> 添加。"
        lines = ["📋 当前监控任务："]
        for t in active:
            short = t.target[:40] + "..." if len(t.target) > 40 else t.target
            last_run = t.last_run_at[:19] if t.last_run_at else "尚未执行"
            lines.append(f"\n🆔 {t.id} | {'📄笔记' if t.type == 'note' else '🔑关键词'}: {short}\n   ⏱ 创建: {t.created_at[:19]} | 上次: {last_run}")
        return "\n".join(lines)

    if action == "remove":
        task = get_task(cmd["task_id"])
        if not task:
            return f"❌ 未找到任务: {cmd['task_id']}"
        if task.user_open_id != open_id:
            return "❌ 只能移除自己的任务"
        remove_task(cmd["task_id"])
        return f"✅ 已移除监控任务 {cmd['task_id']}"

    if action == "status":
        return (
            "📊 系统状态\n"
            f"调度间隔: {MONITOR_INTERVAL_MINUTES} 分钟\n"
            "情感分析: DeepSeek API\n"
            "触发条件: 发现 ≥1 条负面评论即告警\n"
            "事件接收: WebSocket 长连接"
        )

    return "未知命令，发送 /monitor 查看帮助"
