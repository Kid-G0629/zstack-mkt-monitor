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
