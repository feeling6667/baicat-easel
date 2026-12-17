---
name: skill-douyin-style-distill
description: >
  抖音图文故事博主风格蒸馏：默认读取 DouK-Downloader 的本地作品库、互动数据和已下载原图，
  按高互动代表作 + 近期新作挑样并生成阅片板；只有用户明确指定 TikHub 来源时才调用 TikHub。
  兼容已保存的 raw_works.json，保留原有概览、样本和风格档案输出。用户说"蒸馏这个博主风格"、
  "扒这个图文博主的风格"、"学习这个对标账号的写法"、或丢来抖音主页链接要求分析风格时触发。
layer: discover
---

# 抖音图文故事博主风格蒸馏

> 默认从 DouK-Downloader 的本地数据库读取作品和互动数据，并直接使用本地已下载图片。这个主流程不读 TikHub key、不发 TikHub 请求，也不会在 DouK 找不到作品时悄悄切换 API。

## 输入

- **必需**：抖音博主标识（四选一均可）：
  - 手机抖音复制的整段分享口令（含 `https://v.douyin.com/...`）
  - 电脑端主页链接（`https://www.douyin.com/user/MS4wLjABAAAA...`）
  - DouK 数据库里的 `UID` 或 `SEC_UID`
  - DouK 账号表里的完整昵称
  - 已落盘的 `raw_works.json` 路径（复用本地数据，0 费用）
- **可选**：`max-works`（默认 80 条；设 0 为全量）、`top`（默认 6 篇高互动）、`recent`（默认 2 篇近期新作）、`--douk-root`（DouK 安装目录）

DouK 默认根目录为 `D:\DouK-Downloader`，也可设 `DOUK_HOME` 或在命令中传 `--douk-root`。脚本读取 `Download/Data/DetailData.db`，并从 `Download/UID...` 账号目录中按作品 ID、标题和发布时间匹配平铺保存的图片。图片文件不会被改写；输出页会复制原文件字节。

如果作品尚未由 DouK 下载，先在 DouK 中下载该账号，再运行本技能。抖音短链需要能访问抖音跳转页；无法解析时直接传 DouK 记录中的 UID/SEC_UID 或昵称。

## 输出

落盘目录：`outputs/_style_distill/<博主名>_<YYYYMMDD_HHMM>/`

- `raw_works.json`：全量已采作品清单（含完整配文 `_desc`、互动数据、图文标记 `_is_photo`、本地原图路径 `_images`）；旧版文件里的直链 `_images` 仍可复用
- `overview.md` / `overview.json`：账号数据概览（发帖节奏、页数分布、互动中位数、高频话题、BGM、Top 30 排行）
- `samples/<序号>_<作品ID>/`：每篇尖子生的单页原图 `pages/page_01.jpg..` + 3×2 带页码阅片板 `sheet_01.jpg..`
- `style_distill.md`：最终风格蒸馏档案（博主基本盘、视觉排版、控字与叙事节奏、故事结构蓝图、正反清单、真样本索引）；它和原始数据、概览、阅片板一起留在同一归档目录

## 执行步骤

### 1. 从 DouK 本地库采集并打包

使用项目根 `.venv` 运行采集打包脚本。默认读取 DouK，不产生 TikHub API 调用；若已有 `raw_works.json`，传 `--works-json` 复用：

```powershell
.venv\Scripts\python.exe skills/shared/scripts/douyin_style_distill.py collect --input "<粘贴的分享口令或链接>" --max-works 80 --top 6 --recent 2
```

脚本会：
1. 在 `DetailData.db` 中按 UID/SEC_UID/昵称定位 DouK 作品表，读取发布信息、配文、话题与点赞/评论/收藏/分享/播放数；
2. 从平铺的账号图片目录中把原图关联到作品，尽量按作品 ID、文件名中的标题和发布时间匹配；
3. 按 `赞 + 藏×3 + 评×2 + 转×2.5` 挑高互动代表作，再补近期新作；相同作品不重复，广告标记优先过滤；
4. 复制样本原图到 `pages/`，拼成带红底页码角标（`P01..PNN`）的 3×2 阅片板。

如果要显式使用 TikHub，可运行：

```powershell
.venv\Scripts\python.exe skills/shared/scripts/douyin_style_distill.py collect --source tikhub --input "<博主主页链接或 sec_user_id>" --max-works 80 --top 6 --recent 2
```

TikHub 仅在这条明确命令里读取 `.env` 的 `TIKHUB_API_KEY`。执行前按 `max-works` 估算页数和费用；不打印或复制 key。

### 2. 读数据概览，再逐篇读图拆解（重讲述与布局，轻画风皮毛）

1. 先读 `<out_dir>/overview.md`，掌握博主总篇数、页数演进、核心母题、互动水位。
2. **默认聚焦「讲述方法 + 谋篇布局」**，除非用户明确要求学画风，否则**彻底跳过画风/配色/字体/印章等美术评价**。
3. 选样必须兼顾**高赞爆款 + 高评讨论款 + 高收藏/反差款 + 1～2 篇同号垫底低赞对照组**，分批逐页零跳页阅读全部 `sheet_01.jpg..sheet_NN.jpg`，记录：
   - **P01–P03 冷启动公式**（反常现场 / 结果悬念 / 账本宣言 / 善意免责护盾）；
   - **全篇页码布局与时间线**（主高潮落点百分比、高潮后余波页数、后置底牌藏到第几页、切片对照或模块化配比、伏笔埋点与回收页）；
   - **单页推进与控速微操**（翻页拉力、日常账单复利、静音刹车页、个位数数字铆钉、消音式对话处理、旁观者镜子）；
   - **图文信息错位分工**（文字克制交代什么，画面暗补了什么文字没说破的潜台词/边界/道具）；
   - **高赞 vs 垫底对照组死因归因**（先泄底再倒叙、双线丢线、情绪原地打转、致郁无出口等）。

### 3. 蒸馏落盘 `style_distill.md`

按以下六节写入 `<out_dir>/style_distill.md`（并保留逐页底稿到 `forensic/`），每条结论附真实页码与原句证据：
1. 开篇前 3 页冷启动公式（含善意免责护盾）
2. 全篇谋篇布局蓝图（按素材类型给出 3～5 套精确页码配比骨架）
3. 单页推进与图文错位分工微操引擎
4. 高评/高转底层机制（去纯恶人化、双向弹药、第三人放大器）
5. 高赞 vs 垫底对照组死因红线
6. 可直接喂给工作台 AI 的《讲述与布局执行指令卡》

### 4. Profile 融合确认（绝不擅自覆盖）

向用户汇报精炼摘要与 `style_distill.md` 路径，询问是：
- 新建独立画像 `profiles/<博主名>/style.md`；
- 还是挑其中几条高价值技法融合进当前在用的 `profiles/<当前画像>/style.md`。

## Profile 感知

- **有当前 Profile 时**：蒸馏第 5 节主动对比「对标博主 vs 当前 Profile」，明确指出哪些可吸收、哪些与当前 `anti-template.md` / 红线冲突（如说教尾页、评论区喊话），提醒不要盲抄。
- **无 Profile 时**：直接按客观事实产出通用风格蒸馏档案。
