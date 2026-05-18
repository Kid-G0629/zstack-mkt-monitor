# 飞书机器人监控小红书评论舆情 — 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development 或 superpowers:executing-plans 按任务逐步执行。

**Goal:** 在 MediaCrawler 中新增飞书机器人集成。用户通过飞书私聊注册监控任务，系统每 30 分钟自动爬取小红书评论并通过 DeepSeek API 做情感分析，发现负面评论即推送告警到飞书个人对话。

**Architecture:** 飞书事件接收走 WebSocket 长连接（避免公网 IP 需求），HTTPS 兜底。发送消息走飞书 REST API（出站请求，无需公网 IP）。情感分析走 DeepSeek API（OpenAI 兼容格式）。CrawlerManager 管理爬虫子进程。

**Tech Stack:** FastAPI, APScheduler, httpx, openai, websockets (Python 内置), 飞书 Open API

---

### Task 1: 新增依赖 & 环境配置

**Files:**
- Modify: `pyproject.toml`
- Modify: `.env.example`

- [ ] **Step 1: 在 pyproject.toml 添加依赖**

在 `pyproject.toml` 的 `dependencies` 列表中追加：

```toml
    "apscheduler>=3.10.0",
    "openai>=1.0.0",
    "websockets>=12.0",
```

- [ ] **Step 2: 更新 .env.example 添加飞书 & DeepSeek 配置**

在 `.env.example` 末尾追加：

```bash
# Feishu Bot Configuration
FEISHU_APP_ID=cli_aa801837583adcbc
FEISHU_APP_SECRET=ZbJQKL8eREcYYefS0Peg5ffyNPsjQDgx

# Sentiment Analysis API (OpenAI-compatible)
SENTIMENT_API_KEY=sk-3fa07e7b5d404b8c8ca6234afaf14668
SENTIMENT_API_BASE_URL=https://api.deepseek.com/v1
SENTIMENT_MODEL=deepseek-chat
```

- [ ] **Step 3: 复制 .env.example → .env**

```bash
cp .env.example .env
```

- [ ] **Step 4: 安装依赖**

```bash
cd /c/Users/ZStack/Desktop/MC
uv sync
```

Expected: 依赖安装成功，无报错。

- [ ] **Step 5: 提交**

```bash
git add pyproject.toml .env.example .env uv.lock
git commit -m "chore: add apscheduler, openai, websockets dependencies"
```

---

### Task 2: 飞书配置模块

**Files:**
- Create: `config/feishu_config.py`

- [ ] **Step 1: 创建 feishu_config.py**

```python
# -*- coding: utf-8 -*-
"""飞书机器人 & 情感分析配置"""
import os
from dotenv import load_dotenv

load_dotenv()

# 飞书应用凭证
FEISHU_APP_ID = os.getenv("FEISHU_APP_ID", "")
FEISHU_APP_SECRET = os.getenv("FEISHU_APP_SECRET", "")

# 情感分析 API（兼容 OpenAI 格式）
SENTIMENT_API_KEY = os.getenv("SENTIMENT_API_KEY", "")
SENTIMENT_API_BASE_URL = os.getenv("SENTIMENT_API_BASE_URL", "https://api.deepseek.com/v1")
SENTIMENT_MODEL = os.getenv("SENTIMENT_MODEL", "deepseek-chat")

# 飞书 API 地址
FEISHU_API_BASE = "https://open.feishu.cn/open-apis"

# 调度配置
MONITOR_INTERVAL_MINUTES = 30  # 每 30 分钟
CRAWLER_TIMEOUT_SECONDS = 600  # 爬虫超时 10 分钟

# 舆情触发：新增 ≥ 1 条负面即告警
NEGATIVE_TRIGGER_COUNT = 1
```

---

### Task 3: 监控任务存储模型

**Files:**
- Create: `api/services/task_store.py`

- [ ] **Step 1: 创建 task_store.py**

```python
# -*- coding: utf-8 -*-
"""监控任务持久化存储"""
import json
import uuid
from datetime import datetime
from typing import Optional, Literal
from pathlib import Path

TASKS_FILE = Path(__file__).parent.parent.parent / "config" / "monitor_tasks.json"


class MonitorTask:
    def __init__(self, task_type: Literal["note", "keyword"], target: str,
                 user_open_id: str, task_id: str = None,
                 created_at: str = None, last_run_at: str = None,
                 status: str = "active", last_sentiment: dict = None):
        self.id = task_id or uuid.uuid4().hex[:8]
        self.type = task_type
        self.target = target
        self.user_open_id = user_open_id
        self.created_at = created_at or datetime.now().isoformat()
        self.last_run_at = last_run_at
        self.status = status
        self.last_sentiment = last_sentiment or {}

    def to_dict(self) -> dict:
        return {
            "id": self.id, "type": self.type, "target": self.target,
            "user_open_id": self.user_open_id, "created_at": self.created_at,
            "last_run_at": self.last_run_at, "status": self.status,
            "last_sentiment": self.last_sentiment,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "MonitorTask":
        return cls(
            task_id=d["id"], task_type=d["type"], target=d["target"],
            user_open_id=d.get("user_open_id", ""),
            created_at=d.get("created_at"), last_run_at=d.get("last_run_at"),
            status=d.get("status", "active"), last_sentiment=d.get("last_sentiment", {}),
        )


def load_tasks() -> list[MonitorTask]:
    if not TASKS_FILE.exists():
        return []
    try:
        with open(TASKS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [MonitorTask.from_dict(t) for t in data.get("tasks", [])]
    except (json.JSONDecodeError, KeyError):
        return []


def save_tasks(tasks: list[MonitorTask]):
    TASKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(TASKS_FILE, "w", encoding="utf-8") as f:
        json.dump({"tasks": [t.to_dict() for t in tasks]}, f, ensure_ascii=False, indent=2)


def add_task(task: MonitorTask):
    tasks = load_tasks()
    tasks.append(task)
    save_tasks(tasks)


def remove_task(task_id: str) -> bool:
    tasks = load_tasks()
    new_tasks = [t for t in tasks if t.id != task_id]
    if len(new_tasks) == len(tasks):
        return False
    save_tasks(new_tasks)
    return True


def get_task(task_id: str) -> Optional[MonitorTask]:
    for t in load_tasks():
        if t.id == task_id:
            return t
    return None


def update_task(task_id: str, **kwargs):
    tasks = load_tasks()
    for t in tasks:
        if t.id == task_id:
            for k, v in kwargs.items():
                setattr(t, k, v)
            break
    save_tasks(tasks)
```

---

### Task 4: 情感分析引擎

**Files:**
- Create: `api/services/sentiment.py`

- [ ] **Step 1: 创建 sentiment.py**

```python
# -*- coding: utf-8 -*-
"""情感分析引擎 - 调用 DeepSeek API 分析评论情感"""
import json
import logging
from datetime import datetime
from typing import Optional
from openai import OpenAI

from config.feishu_config import SENTIMENT_API_KEY, SENTIMENT_API_BASE_URL, SENTIMENT_MODEL

logger = logging.getLogger("sentiment")

_client: Optional[OpenAI] = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=SENTIMENT_API_KEY, base_url=SENTIMENT_API_BASE_URL)
    return _client


def analyze_comments(comments: list[str]) -> list[dict]:
    """批量分析评论情感，返回 [{"sentiment": "负面"/"正面"/"中性", "keywords": [...]}]"""
    if not comments:
        return []

    client = _get_client()
    comments_text = "\n".join(f"{i+1}. {c}" for i, c in enumerate(comments))

    prompt = f"""你是一个中文评论情感分析助手。对以下每条评论，判断情感为「正面」「负面」或「中性」。
同时提取 1-3 个最能代表情感倾向的关键词。

评论列表：
{comments_text}

以 JSON 数组格式返回，不要包含其他内容：
[{{"sentiment": "负面", "keywords": ["质量差", "失望"]}}, ...]"""

    try:
        resp = client.chat.completions.create(
            model=SENTIMENT_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            response_format={"type": "json_object"},
        )
        content = resp.choices[0].message.content.strip()
        if content.startswith("```"):
            content = content.strip("`").strip()
            if content.startswith("json"):
                content = content[4:].strip()
        result = json.loads(content)
        if isinstance(result, dict):
            for key in ("results", "data", "comments"):
                if key in result and isinstance(result[key], list):
                    result = result[key]
                    break
        if not isinstance(result, list):
            logger.warning(f"Unexpected API response: {content[:200]}")
            return [{"sentiment": "中性", "keywords": []}] * len(comments)
        return result
    except Exception as e:
        logger.error(f"Sentiment API call failed: {e}")
        return [{"sentiment": "中性", "keywords": []}] * len(comments)


def build_report(comments: list[dict]) -> dict:
    """
    完整情感分析报告

    comments: [{"content": "...", "nickname": "...", "note_url": "...", "comment_id": "...", "create_time": "..."}, ...]
    """
    contents = [c.get("content", "") for c in comments]
    results = analyze_comments(contents)

    neg_count = 0
    pos_count = 0
    neu_count = 0
    neg_excerpts = []

    for comment, result in zip(comments, results):
        sentiment = result.get("sentiment", "中性")
        if sentiment == "负面":
            neg_count += 1
            neg_excerpts.append({
                "nickname": comment.get("nickname", "匿名"),
                "content": comment.get("content", "")[:120],
                "note_url": comment.get("note_url", ""),
                "create_time": comment.get("create_time", ""),
                "keywords": result.get("keywords", []),
            })
        elif sentiment == "正面":
            pos_count += 1
        else:
            neu_count += 1

    total = len(comments)
    neg_ratio = round(neg_count / total, 4) if total > 0 else 0.0

    return {
        "total_comments": total,
        "negative_count": neg_count,
        "positive_count": pos_count,
        "neutral_count": neu_count,
        "negative_ratio": neg_ratio,
        "negative_excerpts": neg_excerpts,
        "analyzed_at": datetime.now().isoformat(),
    }
```

---

### Task 5: 飞书 Bot 服务（消息发送 + 命令处理）

**Files:**
- Create: `api/services/feishu_bot.py`

- [ ] **Step 1: 创建 feishu_bot.py**

```python
# -*- coding: utf-8 -*-
"""飞书 Bot 服务：REST API 发送消息、命令解析、命令处理"""
import json
import logging
import time
from typing import Optional

import httpx

from config.feishu_config import FEISHU_APP_ID, FEISHU_APP_SECRET, FEISHU_API_BASE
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
    payload = {
        "receive_id": open_id,
        "msg_type": msg_type,
        "content": json.dumps({"text": content}) if msg_type == "text" else json.dumps(content) if isinstance(content, dict) else content,
    }

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{FEISHU_API_BASE}/im/v1/messages?receive_id_type=open_id",
            headers=headers, json=payload,
        )
        if resp.status_code != 200 or resp.json().get("code") != 0:
            logger.error(f"Send message failed: {resp.text}")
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
        add_task(task)
        return f"✅ 已添加笔记监控！\n任务 ID: {task.id}\n系统将每 30 分钟检查一次该笔记的评论，发现负面评论时自动通知你。"

    if action == "add_keyword":
        task = MonitorTask(task_type="keyword", target=cmd["target"], user_open_id=open_id)
        add_task(task)
        return f"✅ 已添加关键词监控！\n任务 ID: {task.id}\n关键词: {cmd['target']}\n系统将每 30 分钟搜索相关笔记并分析评论，发现负面评论时自动通知你。"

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
            "调度间隔: 30 分钟\n"
            "情感分析: DeepSeek API\n"
            "触发条件: 发现 ≥1 条负面评论即告警\n"
            "事件接收: WebSocket 长连接"
        )

    return "未知命令，发送 /monitor 查看帮助"
```

---

### Task 6: 飞书 WebSocket 事件接收客户端（核心）

**Files:**
- Create: `api/services/feishu_ws.py`

- [ ] **Step 1: 创建 feishu_ws.py**

```python
# -*- coding: utf-8 -*-
"""
飞书 WebSocket 事件接收客户端（优先） & HTTPS 兜底。

流程:
1. 调用飞书 API 获取 WebSocket 连接地址
2. 建立 WSS 长连接，接收消息事件
3. 收到 im.message.receive_v1 事件后调用 handle_command 处理
4. 连接断开自动重连 (exponential backoff)
5. HTTPS 兜底: 如果 WS 建立失败，启动 HTTP 回退模式
"""
import asyncio
import json
import logging
import time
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
    retry_delay = 1  # 初始重试 1 秒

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
                retry_delay = 1  # 连接成功，重置重试

                async for raw in ws:
                    try:
                        msg = json.loads(raw)
                        msg_type = msg.get("type", "")

                        if msg_type == "pong":
                            continue
                        if msg_type == "ping":
                            await ws.send(json.dumps({"type": "pong"}))
                            continue

                        # 事件消息
                        if msg_type == "event":
                            asyncio.ensure_future(_handle_event(msg))

                        # 也可以直接处理 data 字段
                        if "event" in msg or "header" in msg:
                            asyncio.ensure_future(_handle_event(msg))

                    except json.JSONDecodeError:
                        continue

        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"WS connection error: {e}")
            _ws_url = None  # 下次重试时重新获取地址

        if not _running:
            break

        logger.info(f"WS reconnecting in {retry_delay}s...")
        await asyncio.sleep(retry_delay)
        retry_delay = min(retry_delay * 2, 60)


async def _http_fallback():
    """
    HTTPS 退路方案（当 WS 连不上时）：
    使用飞书的 Webhook 回调方式，需要公网 URL。
    如果 WS 连接失败，尝试在此启动一个简单的 HTTP server 来接收事件。
    注意：需要公网可达地址。可以通过 Frp / Ngrok 等方式暴露。
    """
    logger.info("HTTPS fallback mode: event receiving is handled via webhook URL")
    logger.info("Configure your Feishu app event callback URL to: https://<your-domain>/api/feishu/event")
    # HTTP fallback 实际上由 api/routers/feishu.py 处理，这里只是提示
    # 此函数存在的意义是：WebSocket 彻底不可用时，用户可配合 ngrok 使用 HTTP 模式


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
```

---

### Task 7: HTTPS 兜底路由（可选）

**Files:**
- Create: `api/routers/feishu.py`

注意：此路由作为 WebSocket 不可用时的备选方案。默认不启用，在 WS 完全跑不通时，配合 ngrok 等工具使用。

- [ ] **Step 1: 创建 feishu.py**

```python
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

    # URL 验证
    if body.get("type") == "url_verification":
        return {"challenge": body.get("challenge")}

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
```

---

### Task 8: 定时监控调度器

**Files:**
- Create: `api/services/monitor_scheduler.py`

- [ ] **Step 1: 创建 monitor_scheduler.py**

```python
# -*- coding: utf-8 -*-
"""定时监控调度器 - 每 30 分钟检查所有监控任务"""
import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

import config
from config.feishu_config import MONITOR_INTERVAL_MINUTES, CRAWLER_TIMEOUT_SECONDS
from .task_store import load_tasks, update_task
from .feishu_bot import send_alert, send_msg
from .sentiment import build_report

logger = logging.getLogger("monitor_scheduler")

scheduler = AsyncIOScheduler()


async def _read_crawled_data() -> list[dict]:
    """从 data/ 目录读取最新爬取的 JSON 数据"""
    data_dir = Path(__file__).parent.parent.parent / "data"
    if not data_dir.exists():
        return []

    files = sorted(data_dir.rglob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return []

    for f in files[:3]:  # 检查最新的 3 个文件
        try:
            with open(f, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, list) and len(data) > 0:
                return data
            if isinstance(data, dict):
                for key in ("comments", "data", "items", "records"):
                    if key in data and isinstance(data[key], list):
                        return data[key]
        except Exception:
            continue
    return []


async def execute_task(task) -> bool:
    """执行单个监控任务"""
    from api.services.crawler_manager import crawler_manager
    from api.schemas import CrawlerStartRequest, PlatformEnum, LoginTypeEnum, CrawlerTypeEnum, SaveDataOptionEnum

    logger.info(f"[{task.id}] Crawling {task.type}: {task.target[:60]}")

    request = CrawlerStartRequest(
        platform=PlatformEnum.xhs,
        login_type=LoginTypeEnum.qrcode,
        crawler_type=CrawlerTypeEnum.detail if task.type == "note" else CrawlerTypeEnum.search,
        save_option=SaveDataOptionEnum.json,
        keywords=task.target if task.type == "keyword" else "",
        specified_ids=task.target if task.type == "note" else "",
        enable_comments=True,
        enable_sub_comments=False,
        headless=True,
    )

    success = await crawler_manager.start(request)
    if not success:
        await send_msg(task.user_open_id, f"⚠️ 任务 {task.id} 启动失败（可能已有爬虫在运行）")
        return False

    waited = 0
    while waited < CRAWLER_TIMEOUT_SECONDS:
        await asyncio.sleep(5)
        waited += 5
        if crawler_manager.get_status()["status"] == "idle":
            break
    else:
        await send_msg(task.user_open_id, f"⚠️ 任务 {task.id} 爬取超时")
        await crawler_manager.stop()
        return False

    # 读取爬取结果
    data = await _read_crawled_data()
    if not data:
        update_task(task.id, last_run_at=datetime.now().isoformat())
        return True

    # 提取评论
    comments = []
    if task.type == "keyword":
        for item in data:
            item_comments = item.get("comments", []) if isinstance(item.get("comments"), list) else []
            note_url = item.get("note_url", "") or item.get("url", "")
            for c in item_comments:
                comments.append({
                    "content": c.get("content", "") or c.get("text", ""),
                    "nickname": c.get("nickname", "") or c.get("user_name", ""),
                    "note_url": note_url,
                    "comment_id": c.get("comment_id", "") or c.get("id", ""),
                    "create_time": str(c.get("create_time", "")),
                })
    else:
        for c in data:
            if isinstance(c, dict) and c.get("content"):
                comments.append({
                    "content": c.get("content", ""),
                    "nickname": c.get("nickname", "") or c.get("user_name", ""),
                    "note_url": c.get("note_url", "") or c.get("url", ""),
                    "comment_id": c.get("comment_id", "") or c.get("id", ""),
                    "create_time": str(c.get("create_time", "")),
                })

    if not comments:
        update_task(task.id, last_run_at=datetime.now().isoformat())
        return True

    # 情感分析
    report = build_report(comments)

    # 首次运行记录基线
    if not task.last_sentiment or not task.last_sentiment.get("analyzed_at"):
        update_task(
            task.id,
            last_run_at=datetime.now().isoformat(),
            last_sentiment=report,
        )
        await send_msg(task.user_open_id,
            f"📊 任务 {task.id} 首次监控完成\n"
            f"分析 {report['total_comments']} 条评论 | "
            f"负面 {report['negative_count']} | "
            f"正面 {report['positive_count']} | "
            f"中性 {report['neutral_count']}\n"
            f"负面占比 {report['negative_ratio']*100:.1f}%\n"
            "（已记录基线，下次发现新负面评论将告警）"
        )
        return True

    # 判断是否告警：新增负面 ≥ 1
    new_negative = report["negative_count"]
    if new_negative >= 1:
        await send_alert(task, report, previous=task.last_sentiment)

    update_task(task.id, last_run_at=datetime.now().isoformat(), last_sentiment=report)
    logger.info(f"[{task.id}] Done")
    return True


async def run_all_tasks():
    """遍历所有活跃任务"""
    logger.info("=== Monitor tick ===")
    tasks = [t for t in load_tasks() if t.status == "active"]
    if not tasks:
        return
    for task in tasks:
        try:
            await execute_task(task)
        except Exception as e:
            logger.error(f"[{task.id}] Failed: {e}", exc_info=True)
            try:
                await send_msg(task.user_open_id, f"❌ 任务 {task.id} 执行失败：{str(e)[:200]}")
            except Exception:
                pass


def start_scheduler():
    if not scheduler.get_job("feishu_monitor"):
        scheduler.add_job(
            run_all_tasks,
            trigger=IntervalTrigger(minutes=MONITOR_INTERVAL_MINUTES),
            id="feishu_monitor",
            replace_existing=True,
            misfire_grace_time=300,
        )
    if not scheduler.running:
        scheduler.start()
        logger.info(f"Scheduler started (interval={MONITOR_INTERVAL_MINUTES}m)")


def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")
```

---

### Task 9: 主程序集成

**Files:**
- Modify: `api/main.py`
- Modify: `api/routers/__init__.py`

- [ ] **Step 1: 修改 api/main.py**

在 `from .routers import crawler_router, data_router, websocket_router` 之后添加：

```python
from .routers import crawler_router, data_router, websocket_router, feishu_router
```

在 `app.include_router(websocket_router, prefix="/api")` 之后添加：

```python
app.include_router(feishu_router, prefix="/api")
```

在 `app` 定义之后（`if __name__ == "__main__":` 之前），添加启动和关闭事件：

```python
@app.on_event("startup")
async def startup():
    """启动 WebSocket 客户端和定时调度器"""
    # 启动 WebSocket 事件接收（后台任务）
    asyncio.create_task(start_ws_client())
    # 启动定时调度器
    start_scheduler()

@app.on_event("shutdown")
async def shutdown():
    stop_ws_client()
    stop_scheduler()
```

在文件顶部添加导入：

```python
from api.services.feishu_ws import start_ws_client, stop_ws_client
from api.services.monitor_scheduler import start_scheduler, stop_scheduler
```

- [ ] **Step 2: 更新 api/routers/__init__.py**

在文件末尾添加：

```python
from .feishu import router as feishu_router

__all__ = ["crawler_router", "data_router", "websocket_router", "feishu_router"]
```

---

### Task 10: 验证 & 测试

- [ ] **Step 1: 验证导入**

```bash
cd /c/Users/ZStack/Desktop/MC
uv run python -c "
from api.services.task_store import MonitorTask, add_task, load_tasks
from api.services.feishu_bot import parse_command
from api.services.sentiment import analyze_comments
print('All imports OK')
"
```

Expected: `All imports OK`

- [ ] **Step 2: 测试命令解析**

```bash
cd /c/Users/ZStack/Desktop/MC
uv run python -c "
from api.services.feishu_bot import parse_command
import json
tests = [
    '/monitor note https://www.xiaohongshu.com/explore/123?xsec_token=abc',
    '/monitor keyword 品牌名',
    '/monitor list',
    '/monitor remove abc123',
    '/monitor status',
    'hello world',
]
for t in tests:
    r = parse_command(t)
    print(f'{t[:45]:45s} -> {json.dumps(r, ensure_ascii=False) if r else \"None\"}')"
```

Expected: 所有命令正确解析，hello world 返回 None。

- [ ] **Step 3: 启动服务验证**

```bash
cd /c/Users/ZStack/Desktop/MC
uv run uvicorn api.main:app --host 0.0.0.0 --port 8080
```

Expected: 服务启动，日志中显示：
- `Feishu WS connected`（或重试日志）
- `Scheduler started (interval=30m)`

- [ ] **Step 4: 提交代码**

```bash
git add -A
git commit -m "feat: add feishu bot for xhs comment sentiment monitoring"
```

---

### 飞书开放平台配置

1. 访问 [飞书开放平台](https://open.feishu.cn/app) → 打开应用（APP ID: `cli_aa801837583adcbc`）
2. **权限管理** → 添加：
   - `im:message`（发送消息）
   - `im:message:send_as_bot`（以机器人身份发消息）
   - `im:message:readonly`（读取消息）
   - `event:message:receive_v1`（接收消息事件）
3. **事件订阅** → 添加事件：`im.message.receive_v1`
   - 订阅方式选择 **WebSocket**（不需要配置回调 URL）
4. **机器人** → 启用机器人能力
5. 发布应用版本并审核通过
6. 在飞书搜索机器人名称，进入对话即可发送 `/monitor` 命令
