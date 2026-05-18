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


def add_task(task: MonitorTask) -> bool:
    """添加任务，如果同类型同目标已存在则跳过，返回 True 表示新增"""
    tasks = load_tasks()
    for t in tasks:
        if t.type == task.type and t.target == task.target and t.status == "active":
            return False
    tasks.append(task)
    save_tasks(tasks)
    return True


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
