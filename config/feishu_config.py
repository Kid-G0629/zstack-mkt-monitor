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
