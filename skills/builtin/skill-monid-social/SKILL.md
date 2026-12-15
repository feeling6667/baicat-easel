---
name: skill-monid-social
description: >
  免费海外社媒情报采集（Monid Free Social API）：抓 Reddit 社区热帖/搜索、TikTok 爆款搜索、
  YouTube 视频字幕文稿。替代已下线的 Weir 技能，每天 200 次免费调用（50次/小时），
  配置在 .env 的 MONID_API_KEY。当用户说"抓 Reddit""看 AITA""搜 TikTok""提取 YouTube 字幕"
  "海外选题"时使用。
layer: discover
---

# 海外免费社媒情报（Monid Free Social API）

> 通过 `MONID_API_KEY` 调用 Monid 的免费 `sft` 社媒接口，免费抓取 Reddit / TikTok / YouTube 公开数据。
> 免费额度：**50 次/小时、200 次/天**（空结果不扣次数）。

## 常用命令（工作目录为项目根）

```bash
# 1. 抓 Reddit 高争议社区（如 r/AmItheAsshole 本周热帖）
.venv/Scripts/python.exe skills/shared/scripts/monid_intel.py reddit-sub --name AmItheAsshole --sort top --within this-week --limit 10

# 2. 搜 Reddit 帖子
.venv/Scripts/python.exe skills/shared/scripts/monid_intel.py reddit-search --query "family boundary" --within this-month --limit 10

# 3. 搜 TikTok 高赞视频
.venv/Scripts/python.exe skills/shared/scripts/monid_intel.py tiktok-search --query "workplace story" --sort most-liked --within this-month --limit 10

# 4. 提取 YouTube 视频文字稿
.venv/Scripts/python.exe skills/shared/scripts/monid_intel.py youtube-transcript --video "https://youtu.be/..."
```

- 加 `--push` 可将结果直接写入选题库 `outputs/_ideas.json`（按 URL 自动去重）。
- 加 `--json` 可输出完整 JSON 供二次筛选。
- 产物自动落盘到 `outputs/_monid/`。
