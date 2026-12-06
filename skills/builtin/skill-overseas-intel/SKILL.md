---
name: skill-overseas-intel
description: >
  海外公开讨论采集（Weir API）：搜 X/推特 和 Reddit 的帖子与评论，看账号作品、
  子版块动态，查用量；还能在 Weir 侧建定时监控，只把新增内容拉回来。
  当用户说"看看 X 上怎么说""Reddit 上有什么讨论""搜推特""老外怎么评价"
  "盯一下这个关键词""监控这个账号/社区""海外选题""英文区热点"时使用。
  边界：只负责取回公开数据并落盘/入选题库，不做内容分析；
  中文平台热榜走 skill-trending-topics，中文资讯聚合走 skill-news-intelligence。
layer: discover
---

# 海外选题情报（X / Reddit）

> 用 Weir（weirapp.io）一套 key 拿 Reddit 和 X 的公开数据，不需要申请平台官方
> API、不需要登录、不开浏览器。按返回条数计费（见文末「计费」）。

与相邻 SKILL 的分工：

| 想知道什么 | 用哪个 |
|---|---|
| 中文平台（微博/抖音/知乎/B站）热榜 | skill-trending-topics |
| 中英文行业媒体的日级资讯 | skill-news-intelligence |
| **X / Reddit 上的原帖、评论、账号、社区** | **本 SKILL** |
| 中文区推特爆款（免 key） | 用 `shared/scripts/twitter_tl1.py` |

## 输入

| 字段 | 必填 | 说明 |
|------|------|------|
| mode | 是 | usage / x-search / reddit-search / x-post / reddit-post / comments / x-user / reddit-user / subreddit / monitors |
| 关键词或标识 | 视模式 | 搜索词、帖子 id、账号 handle、子版块名 |
| limit | 否 | 最多取多少条，默认 25 |
| push | 否 | **默认开启**：抓到的内容自动进「待做选题」`outputs/_ideas.json`（与抖音采集共用一个库，按 url 去重）。只是看一眼、不想留痕时加 `--no-push` |

标识怎么取：

- Reddit 帖子 id：帖子 URL 里 `/comments/` 后面那段，如 `1vdo8we`（不带 `t3_`）
- X 帖子 id：推文 URL 里 `/status/` 后面的数字
- 子版块名：`reddit.com/r/` 后面那段，不带 `r/`
- X 账号：`@handle` 或数字 id

## 输出

统一 item 格式（与 `douyin_data.py` / `creator_feed.py` 一致），落盘
`outputs/_weir/{kind}_{key}_{时间戳}.json`，外层包 `{kind, key, count, collected_at, items, raw}`。

```json
{
  "id": "帖子 id",
  "title": "正文前 200 字",
  "url": "https://x.com/... 或 https://www.reddit.com/...",
  "published": "ISO8601",
  "stats": {"views": null, "likes": 0, "comments": 0, "reposts": 0},
  "_author_name": "username",
  "_author_fans": 0,
  "_community": "subreddit 名（Reddit 才有）"
}
```

拿不到的指标写 `null`，不拿 0 冒充：Reddit 不公开浏览数，X 的搜索结果可能缺 viewCount。

## 执行步骤

脚本路径（相对项目根）：`skills/shared/scripts/weir_intel.py`。

1. 先确认 key 配了没有：`python <skill>/usage`（这个调用免费，顺便报余额）。
2. 按用户意图选模式执行：

```bash
# 搜 X：某话题、只看中文、点赞过千、最近一周
python skills/shared/scripts/weir_intel.py x-search --query "AI agent" --lang zh \
  --min-likes 1000 --since 2026-10-20T00:00:00Z --limit 30 --json

# 搜 Reddit：只在一个社区里搜，按热度
python skills/shared/scripts/weir_intel.py reddit-search --query "pricing churn" \
  --subreddit saas --sort top --time month --limit 30 --json

# 单帖 + 评论树
python skills/shared/scripts/weir_intel.py reddit-post --id 1vdo8we --json
python skills/shared/scripts/weir_intel.py comments --id 1vdo8we --limit 200 --depth 5 --json

# 账号 / 社区
python skills/shared/scripts/weir_intel.py x-user --user levelsio --limit 40 --json
python skills/shared/scripts/weir_intel.py subreddit --name saas
python skills/shared/scripts/weir_intel.py subreddit --name saas --posts --sort top --json

# 只看一眼、不进选题库
python skills/shared/scripts/weir_intel.py x-search --query "AI agent" --limit 10 --no-push
```

`--json` 只影响是否打印，不影响入库；**所有会返回帖子的子命令默认入库**。

3. 需要的筛选脚本里已支持（X 支持作者/排除词/语言/最低赞/是否有链接/时间窗；
   Reddit 支持子版块/排序/时间窗）。脚本没覆盖的过滤（比如按粉丝数筛、按关键词二次筛），
   用 `--json` 拿回来自己在分析里过一遍，不要为了筛东西改脚本。
4. 抓完汇报时说明入库了多少条（脚本 stderr 会打印），用户在「待做选题」页就能看到。

## 定时监控（Weir 侧跑）

Weir 自己会按小时/天/周跑监控，只保留新增内容，Easel 只负责建和取：

```bash
# 建：盯关键词（X + Reddit 同时盯），每天跑
python skills/shared/scripts/weir_intel.py monitors create --title "AI agent 讨论" \
  --kind search --query "AI agent" --sources x reddit --schedule daily

# 建：盯一个 X 账号 / 一个社区 / 一条帖子
python skills/shared/scripts/weir_intel.py monitors create --kind x-user --name levelsio --schedule hourly
python skills/shared/scripts/weir_intel.py monitors create --kind subreddit --name saas --schedule daily
python skills/shared/scripts/weir_intel.py monitors create --kind reddit-thread --post-id 1vdo8we

# 看：列表 / 立即跑一次 / 拉新结果入选题库 / 删
python skills/shared/scripts/weir_intel.py monitors list
python skills/shared/scripts/weir_intel.py monitors run --id <MONITOR_ID>
python skills/shared/scripts/weir_intel.py monitors results --id <MONITOR_ID> --limit 50
```

要点：

- 监控在 Weir 服务器上跑，**Easel 关着也在跑**；想每天自动收，需要用户自己配系统定时任务
  或在对话里让 agent 定期拉 `monitors results`。没有调度能力时如实说明，不要声称已排好。
- 新建监控前先 `monitors list` 看有没有同名的，避免重复扣费。
- 拉结果不会重复入库（选题库按 url 去重）。

## 计费（必须事前告知）

- Reddit：每条 3 积分 + 每次调用 1 积分；X：每条 1 积分；失败调用不扣费。
- 每月有免费额度，用完按 $5 起充值。`usage` 子命令查余额。
- 跑之前把预计条数告诉用户；`--limit` 按需给，别默认拉全量。
- 每次调用的实际扣费会以 `[本次扣 N 积分，剩余 M]` 打在 stderr，汇报时带上。

## 失败处理

| 现象 | 原因 | 处理 |
|------|------|------|
| `未配置 WEIR_API_KEY` | 抽屉里没填 key | 让用户在「海外选题情报」技能卡里填 |
| `Weir 401` | key 无效或被撤销 | weirapp.io/dashboard/keys 重新生成，抽屉里覆盖 |
| `Weir 402` | 余额不足 / 账户暂停计费 | 查 `usage`，去控制台充值 |
| `Weir 422` | 过滤条件不合法 | 检查 --since 格式（要带时区）、社区名、账号名 |
| `Weir 429` | 限流 | 降低 limit、隔几分钟重试 |
| 连不上 | 网络/代理 | 本接口需要外网；检查代理设置 |

## Profile 感知

有 Profile 时，搜索关键词默认取 `identity.md` 里的垂类和英文关键词；
无 Profile 时按用户给的关键词全量搜。不要凭空编账号名或帖子 id —— 缺就让用户给。
