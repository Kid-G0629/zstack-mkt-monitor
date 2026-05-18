# 飞书机器人监控小红书评论舆情 — 设计文档

## 概述

通过飞书机器人作为交互入口，实现对指定小红书笔记或关键词的定时评论监控。系统每 30 分钟自动爬取评论，利用大模型 API 进行情感分析，当检测到负面评论增多时主动向飞书群聊推送舆情告警卡片。

## 架构

```
飞书群聊用户
    │ @机器人发送命令
    ▼
飞书开放平台 → Webhook POST → MediaCrawler FastAPI Server
                                    │
                            ┌───────┴───────┐
                            │ feishu.py      │ 飞书事件回调路由
                            │ (新增 router)  │
                            └───────┬───────┘
                                    │
                            ┌───────┴───────┐
                            │ feishu_bot.py  │ 飞书消息解析 & API 调用
                            │ (新增 service) │ 注册任务 · 查询列表 · 发送消息
                            └───────┬───────┘
                                    │
                            ┌───────┴───────┐
                            │ monitor_       │ APScheduler 定时调度
                            │ scheduler.py   │ 每 30 分钟执行一次
                            │ (新增 service) │ 遍历所有监控任务
                            └───────┬───────┘
                                    │
                            ┌───────┴───────┐
                            │ CrawlerManager │ 复用: 启动爬虫子进程
                            │ (已有)         │ 等待爬取完成
                            └───────┬───────┘
                                    │
                            ┌───────┴───────┐
                            │ sentiment.py   │ 大模型情感分析
                            │ (新增 service) │ 统计正面/负面/中性
                            └───────┬───────┘
                                    │
                            ┌───────┴───────┐
                            │ 舆情判断引擎   │ 对比上次结果
                            │ (sentiment.py) │ 负面新增 ≥3 或比例上升 ≥10%
                            └───────┬───────┘
                                    │ 触发告警
                            ┌───────┴───────┐
                            │ feishu_bot.py  │ 推送飞书消息卡片
                            │ send_alert()   │
                            └───────────────┘
```

## 新增文件清单

| 文件 | 说明 |
|------|------|
| `api/routers/feishu.py` | 飞书事件回调 Webhook 路由 |
| `api/services/feishu_bot.py` | 飞书消息处理、任务管理、API 调用 |
| `api/services/monitor_scheduler.py` | 基于 APScheduler 的定时监控调度器 |
| `api/services/sentiment.py` | 情感分析引擎（大模型 API + 规则判断） |
| `config/feishu_config.py` | 飞书应用配置项 |

## 修改文件清单

| 文件 | 改动 |
|------|------|
| `api/main.py` | 注册 feishu router + 启动调度器 |
| `.env.example` | 添加飞书配置项 |
| `requirements.txt` | 添加 APScheduler、httpx 依赖 |

## 飞书机器人命令设计

### 命令格式

| 命令 | 参数 | 说明 |
|------|------|------|
| `/monitor note <url>` | 小红书笔记完整链接 | 添加笔记监控，系统每 30 分钟爬取该笔记评论 |
| `/monitor keyword <keyword>` | 搜索关键词 | 添加关键词监控，系统每 30 分钟搜索相关笔记并爬取评论 |
| `/monitor list` | 无 | 展示当前所有监控任务列表（ID、类型、目标、创建时间、状态） |
| `/monitor remove <id>` | 任务 ID | 移除指定监控任务 |
| `/monitor status` | 无 | 查看调度器运行状态、下一次执行时间 |

### 命令解析规则

- 消息以 `/monitor` 开头才被处理
- `note` 子命令后跟 `https://www.xiaohongshu.com/explore/` 开头的链接
- `keyword` 子命令后跟任意文本作为关键词
- 参数缺失或格式错误时回复使用说明

## 监控任务数据模型

```python
@dataclass
class MonitorTask:
    id: str                        # UUID
    type: Literal["note", "keyword"]  # 监控类型
    target: str                    # 笔记 URL 或关键词
    created_at: datetime           # 创建时间
    last_run_at: Optional[datetime]  # 上次爬取时间
    status: str = "active"         # active | paused | error
    last_sentiment: Optional[dict] # 上次分析结果缓存
```

存储方式：JSON 文件 `config/monitor_tasks.json`

```json
{
  "tasks": [
    {
      "id": "a1b2c3d4",
      "type": "note",
      "target": "https://www.xiaohongshu.com/explore/xxx?...",
      "created_at": "2026-05-18T15:00:00",
      "last_run_at": "2026-05-18T15:30:00",
      "status": "active",
      "last_sentiment": {
        "total_comments": 48,
        "negative_count": 7,
        "positive_count": 31,
        "neutral_count": 10,
        "negative_ratio": 0.146,
        "analyzed_at": "2026-05-18T15:30:00"
      }
    }
  ]
}
```

## 定时调度 (MonitorScheduler)

### 技术选型
- **APScheduler** (AsyncIOScheduler) — 轻量级、支持持久化、支持动态增删任务

### 调度流程

```
1. 调度器每 30 分钟触发
2. 读取 monitor_tasks.json 中所有 status=active 的任务
3. 对每个任务:
   a. 调用 CrawlerManager.start() 启动爬虫
   b. 等待爬虫完成（轮询 status === "idle"，超时 10 分钟）
   c. 读取 data/ 下最新爬取结果
   d. 运行 SentimentAnalyzer 分析每条评论
   e. 对比 last_sentiment 判断是否触发舆情
   f. 如触发 → 调用飞书 Bot 发送告警卡片
   g. 更新任务的 last_run_at 和 last_sentiment
4. 保存 monitor_tasks.json
```

### 并发控制
- 同一时间只执行一个爬虫任务（爬虫本身不并发）
- 任务队列顺序执行
- 单个任务超时 10 分钟自动跳过

## 情感分析 (SentimentAnalyzer)

### 接口设计

```python
class SentimentResult:
    sentiment: Literal["positive", "negative", "neutral"]
    confidence: float       # 置信度 0-1
    keywords: list[str]     # 提取的关键词

class SentimentReport:
    task_id: str
    analyzed_at: datetime
    total_comments: int
    results: list[SentimentResult]       # 逐条结果
    negative_count: int
    positive_count: int
    neutral_count: int
    negative_ratio: float
    top_negative_keywords: list[str]
```

### 大模型 API 调用

- 接口：兼容 OpenAI API 格式（可配 base_url，支持国内代理/转发服务）
- 模型：gpt-4o-mini（性价比高）或可配置
- Prompt 设计：

```
你是一个中文评论情感分析助手。
对以下每条评论，判断情感为「正面」「负面」或「中性」。
同时提取 1-3 个关键词。

评论列表：
1. <评论内容>
2. <评论内容>
...

以 JSON 格式返回：[{"sentiment": "负面", "keywords": ["质量差"]}, ...]
```

- 批量分析：每次最多 20 条评论一起发送，减少 API 调用次数
- 错误处理：API 调用失败时跳过该批次，不影响下次调度

### 舆情触发条件

**两个条件满足任一即触发**：
1. **负面评论数量增长**：新增负面评论数 ≥ 3 条（相比上次分析结果）
2. **负面比例显著上升**：负面比例较上次上升 ≥ 10 个百分点

首次爬取（无历史数据）不触发告警，仅记录基线。

## 飞书告警卡片格式

采用飞书消息卡片 (interactive) 格式：

```json
{
  "msg_type": "interactive",
  "card": {
    "config": { "wide_screen_mode": true },
    "header": {
      "title": { "tag": "plain_text", "content": "🔴 小红书舆情告警" },
      "template": "red"
    },
    "elements": [
      { "tag": "markdown", "content": "**监控目标**: {target}\\n**时间**: {time}" },
      { "tag": "hr" },
      { "tag": "markdown", "content": "**📊 负面评论**: {negative_count} 条 (新增 +{new_negative})\n**负面比例**: {negative_ratio}% (较上次 +{ratio_change}%)\n**总评论**: {total_comments} 条" },
      { "tag": "hr" },
      { "tag": "markdown", "content": "**⚠️ 负面摘要**:\n{negative_excerpts}" },
      { "tag": "hr" },
      {
        "tag": "action",
        "actions": [
          { "tag": "button", "text": { "tag": "plain_text", "content": "查看详情" }, "url": "{target_url}", "type": "link" }
        ]
      }
    ]
  }
}
```

## 飞书应用配置

需要在飞书开放平台创建自建应用，获取以下配置：

| 配置项 | 说明 |
|--------|------|
| FEISHU_APP_ID | 飞书应用 App ID |
| FEISHU_APP_SECRET | 飞书应用 App Secret |
| FEISHU_WEBHOOK_VERIFICATION_TOKEN | 飞书事件回调验证 token |
| FEISHU_BOT_NAME | 机器人名称（用于消息识别）|

应用权限：
- `im:message` — 发送消息
- `im:message:send_as_bot` — 以机器人身份发消息
- `event:message` — 接收消息事件

### 情感分析 API 配置

| 配置项 | 说明 |
|--------|------|
| SENTIMENT_API_KEY | 大模型 API Key |
| SENTIMENT_API_BASE_URL | API 地址（默认 https://api.openai.com/v1，可配置国内转发地址）|
| SENTIMENT_MODEL | 模型名（默认 gpt-4o-mini）|

## 部署说明

### 前置依赖安装
```bash
# 在 MediaCrawler 项目目录下
uv add apscheduler httpx
```

### 配置
```bash
# 复制 .env.example 为 .env 并填写飞书配置
cp .env.example .env
# 编辑 .env 中的 FEISHU_* 配置项
```

### 启动
```bash
# MediaCrawler API 服务（自动启动飞书监控调度器）
uv run uvicorn api.main:app --host 0.0.0.0 --port 8080
```

飞书开放平台配置 Webhook 回调 URL：
`https://<你的公网域名>/api/feishu/event`

## 非功能性设计

- **幂等性**：重复的 Webhook 请求不重复处理任务
- **错误恢复**：爬虫失败或 API 调用失败不影响其他任务
- **持久化**：监控任务列表写入 JSON 文件，重启不丢失
- **日志**：所有调度、分析、推送事件记录日志到 `logs/feishu_monitor.log`
