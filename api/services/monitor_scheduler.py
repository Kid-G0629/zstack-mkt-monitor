# -*- coding: utf-8 -*-
"""定时监控调度器 - 每 30 分钟检查所有监控任务"""
import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from config.feishu_config import MONITOR_INTERVAL_MINUTES, CRAWLER_TIMEOUT_SECONDS, NEGATIVE_TRIGGER_COUNT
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

    for f in files[:3]:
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
    from api.schemas import CrawlerStartRequest, PlatformEnum, LoginTypeEnum, CrawlerTypeEnum, SaveDataOptionEnum
    from api.services.crawler_manager import crawler_manager

    logger.info(f"[{task.id}] Crawling {task.type}: {task.target[:60]}")

    # 读取 Cookie（兼容 JSON 数组和 semicolon 两种格式）
    cookies_str = ""
    cookies_file = Path(__file__).parent.parent.parent / "xhs_cookies.txt"
    if cookies_file.exists():
        raw = cookies_file.read_text(encoding="utf-8").strip()
        if raw.startswith("["):
            try:
                cookies_json = json.loads(raw)
                cookies_str = "; ".join(f"{c['name']}={c['value']}" for c in cookies_json)
            except json.JSONDecodeError:
                cookies_str = raw
        elif not raw.startswith("把"):
            cookies_str = raw

    request = CrawlerStartRequest(
        platform=PlatformEnum.XHS,
        login_type=LoginTypeEnum.COOKIE,
        crawler_type=CrawlerTypeEnum.DETAIL if task.type == "note" else CrawlerTypeEnum.SEARCH,
        save_option=SaveDataOptionEnum.JSON,
        keywords=task.target if task.type == "keyword" else "",
        specified_ids=task.target if task.type == "note" else "",
        cookies=cookies_str,
        enable_sub_comments=False,
        headless=True,
    )

    success = await crawler_manager.start(request)
    if not success:
        await send_msg(task.user_open_id, f"\u26a0\ufe0f \u4efb\u52a1 {task.id} \u542f\u52a8\u5931\u8d25\uff08\u53ef\u80fd\u5df2\u6709\u722c\u866b\u5728\u8fd0\u884c\uff09")
        return False

    waited = 0
    while waited < CRAWLER_TIMEOUT_SECONDS:
        await asyncio.sleep(5)
        waited += 5
        if crawler_manager.get_status()["status"] == "idle":
            break
    else:
        await send_msg(task.user_open_id, f"\u26a0\ufe0f \u4efb\u52a1 {task.id} \u722c\u53d6\u8d85\u65f6")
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

    # 批次内去重（相同内容和时间戳的评论只留一条）
    seen_in_batch = set()
    unique_comments = []
    for c in comments:
        key = (c.get("content", ""), c.get("create_time", ""))
        if key not in seen_in_batch:
            seen_in_batch.add(key)
            unique_comments.append(c)
    if len(unique_comments) < len(comments):
        logger.info(f"[{task.id}] Removed {len(comments) - len(unique_comments)} intra-batch duplicates")
    comments = unique_comments

    # 过滤已见过的评论（用 comment_id 去重，无 ID 则用内容哈希）
    seen_ids = set(task.last_sentiment.get("seen_comment_ids", [])) if task.last_sentiment else set()
    for c in comments:
        if not c.get("comment_id"):
            c["comment_id"] = f"hash_{hash(c.get('content', '')) % (10**12)}"
    new_comments = [c for c in comments if c["comment_id"] not in seen_ids]
    skipped = len(comments) - len(new_comments)
    if skipped:
        logger.info(f"[{task.id}] Skipped {skipped} already-analyzed comments")

    if not new_comments:
        update_task(task.id, last_run_at=datetime.now().isoformat())
        logger.info(f"[{task.id}] No new comments, skipped")
        return True

    # 只对新增评论做情感分析
    report = build_report(new_comments)

    # 合并 seen_comment_ids
    new_ids = [c["comment_id"] for c in new_comments if c.get("comment_id")]
    all_seen = list(seen_ids | set(new_ids))
    report["seen_comment_ids"] = all_seen

    # 首次运行记录基线
    if not task.last_sentiment or not task.last_sentiment.get("analyzed_at"):
        update_task(task.id, last_run_at=datetime.now().isoformat(), last_sentiment=report)
        await send_msg(task.user_open_id,
            f"\U0001f4ca \u4efb\u52a1 {task.id} \u9996\u6b21\u76d1\u63a7\u5b8c\u6210\n"
            f"\u5206\u6790 {report['total_comments']} \u6761\u8bc4\u8bba | "
            f"\u8d1f\u9762 {report['negative_count']} | "
            f"\u6b63\u9762 {report['positive_count']} | "
            f"\u4e2d\u6027 {report['neutral_count']}\n"
            f"\u8d1f\u9762\u5360\u6bd4 {report['negative_ratio']*100:.1f}%\n"
            "\uff08\u5df2\u8bb0\u5f55\u57fa\u7ebf\uff0c\u4e0b\u6b21\u53d1\u73b0\u65b0\u8d1f\u9762\u8bc4\u8bba\u5c06\u544a\u8b66\uff09")
        return True

    # 判断是否有新增负面评论
    new_negative = report["negative_count"]
    if new_negative >= NEGATIVE_TRIGGER_COUNT:
        await send_alert(task, report, previous=task.last_sentiment)

    update_task(task.id, last_run_at=datetime.now().isoformat(), last_sentiment=report)
    logger.info(f"[{task.id}] Done ({len(new_comments)} new, {new_negative} negative)")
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
                await send_msg(task.user_open_id, f"\u274c \u4efb\u52a1 {task.id} \u6267\u884c\u5931\u8d25\uff1a{str(e)[:200]}")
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
