---
name: baicatcha
description: 图文故事生产全链路（FB-060 绘本水彩，风格与字体已写死），默认产出抖音图文故事。当用户说「生成图文故事 / 做一篇图文故事 / 抖音图文 / 抖音图文故事 / 手绘图文 / 爆款改图文 / 转 FB-060 绘本风 / 复刻这条爆款」，或发来视频链接、粘贴爆款文案、只给一个热点标题要求做成图文故事时触发。走 输入归一化 → 爆点拆解 → 复刻改写 → 拆页分镜 → 生图 → 抖音图文配文（可切小红书）→ 进发布队列；人物跨页一致，封面手写马克笔粗楷体、正文乐米蜡笔体、关键词正红。
layer: produce
---

# baicatcha · 图文故事生产线（FB-060 绘本水彩）

把一条爆款（视频链接 / 文案 / 主题）复刻成 FB-060 绘本水彩风格的图文故事卡片组 + 小红书文案，并进发布队列。
**风格、字体、字号规则、负向约束全部写死**，不允许在对话里临时换风格或换字体。

- 与 `skill-content-repurposing` 的区别：那个不生图（只改文案）。
- 与 `card-xiaohongshu` 的区别：那个是 HTML 排版截图，不是 AI 手绘。
- 与 `video-to-article` 的区别：那个只转文章，不做分镜与生图。

## 环境

- 脚本主入口：`skills/builtin/baicatcha/scripts/viral_pipeline.py`
- 解释器：仓库 venv `.venv\Scripts\python.exe`（yt-dlp / faster-whisper / cv2 都在里面，不要用系统 PATH）
- 风格资产（唯一来源）：`assets/fb060-frazee.json`、`assets/FB-060.webp`

## 写死的风格与字体（不可违反）

- **风格锁**：只允许 FB-060。`style_index ≠ FB-060` 或 `style_lock`/`typography`/`negative_prompt` 缺字段 → 脚本退出码 2，**不会带别的风格出图**。
- **字体两档**（全部由生图模型直接画进画面，不做后期叠字）：
  - `kind=cover` → **手写马克笔粗楷体**：圆润饱满、起收笔有笔锋、横细竖粗、略歪斜、字距紧凑。
  - `kind=content|cta` → **乐米蜡笔体（LemiLaBiTi）**：儿童蜡笔手写体，圆润厚实、粗细不匀、边缘带蜡笔毛感、略歪斜、字距宽松。
- **字号规则（硬性）**：
  - **字号基准链（写死）**：封面标题＝画面宽 8%（1080px 约 86px）→ 封面短句＝标题 45% → 正文/收尾＝**标题 65%＝画面宽 5.2%（1080px 约 56px）**。
  - 封面：**有层次**——标题最大，短句约 45%。
  - 正文/收尾：**无层次**——不分主次、**不设大标题**，每行字符高度必须完全相等（误差≤3%），字距行距一致；第一行不得比其它行大；**字号必须比封面标题明显小，是它的 65%，绝不许和封面标题一样大**。
  - 自适应：按本页字数整体缩放（单行占宽≤78%；封面标题 6%~10%，正文 4.5%~6.5%）。
- **关键词**：正红 `#D93A2B`，**每页 2-4 个词**，只换颜色不换字形、不加粗、不描边、不加底色块。
- **禁用**：印刷体/宋体/黑体、花体连笔、描边/发光/渐变/立体字、贴图式字层、重影双影、用英文代替中文。
- **改字体/改风格只改 `assets/fb060-frazee.json`**（同步改生图风格库 `fb060-handdrawn.json`），不要改页数据。
- 路由表：`typography.route`（`cover→cover`，`content/cta→body`）。

## 人物一致性（跨页锁定，必带）

在 `storyboard.json` 里写角色台词本，脚本逐页注入 prompt：

```json
"characters": [
  {"name": "小满", "role": "女儿，8 岁",
   "look_zh": "齐耳黑短发扎两个小揪揪（红头绳）、圆脸、弯月眼；淡黄长袖上衣、靛蓝背带裤、白球鞋",
   "look_en": "8-year-old girl, ear-length black hair in two small buns, pale-yellow top, indigo overalls"}
]
```

- 每页用 `cast: ["小满", "爸爸"]` 指定本页出场角色；未定义的名字会被过滤并告警。
- 判定标准：任意两页并排看，必须是「同一个人换了动作」，不是「换了个孩子」——同脸、同发型发色、同服装款式与颜色、同体型年龄，禁换装、禁凭空加陌生人。

## 核对（零成本，不发请求）

```powershell
.venv\Scripts\python.exe skills/builtin/baicatcha/scripts/viral_pipeline.py style --dir "<DIR>" --pages 1
```

打出逐字实际发送的 prompt，用于确认字体/风格/人物设定确实进了这一页。

## 全局纪律

- 产物目录 `outputs/viral-<yyyymmdd-hhmm>/`，由 `ingest` 创建并把路径打印在最后一行；后续每步都用这个 `<DIR>`。
- **页数与字数不设上限**：按内容需要拆页、写多长都行；唯一约束是**长文案不进图**（正文只进 copy.md，图内只放标题与短句）。
- **素材决定结构**：先找动作、选择和结果，再决定页数、视角与停笔处。不补金句、号召或互动问句。
- 状态机 `ingested→ready→storyboarded→generated→copied→enqueued→done` 写进 `manifest.json`，失败按该步降级，不跳步重跑。
- **一轮跑完不中途停**：普通触发不是付费授权；不逐页审核，只生成草稿，绝不发布。
- LLM 创作的 JSON 先写 `<DIR>/work/`，再由脚本校验落盘；报错会指出改哪里，改完重跑同一命令。

## 第 0 步 · 离线核对

使用 `style` 核对本地资产，不探测网络或读取凭据。

## 第 1 步 · 输入归一化（三路自动识别）

`http(s)://` → url 分支（yt-dlp 下载 + faster-whisper 转写）；≥60 字或 ≥2 行 → text 分支；一行短句 → topic 分支。

```powershell
.venv\Scripts\python.exe skills/builtin/baicatcha/scripts/viral_pipeline.py ingest --input-file <临时文件>
# 或：ingest --branch topic --input-raw "我爸攒了十年的火车票"
```

url 分支失败（下载/转写/超时，退出码 3）→ 告知"解析失败，请直接粘贴口播文案"，不要卡住重试。

## 第 1.5 步（可选）· 多模型并发比稿（同一素材多个模型同台出稿）

当用户说「多模型比稿 / 同时用几个模型写 / 赛马挑稿」时，直接调并发脚本 `arena.py`（直连本机 Magpie，自动给每个模型分配不同结构标签并跑完双闸门体检，不花钱生图）：

```powershell
# 1) 并发出稿（默认 5 模型：GLM-5.4 / 豆包 / Qwen4-Max / DeepSeek-V4.1 / AGY-Gemini-4-Neon；可用 --models m1,m2,... 覆盖）
.venv\Scripts\python.exe skills/builtin/baicatcha/scripts/arena.py run --dir "<DIR>"

# 2) 把 <DIR>/arena/compare.md 对比表和各版摘要展示给用户，等用户挑中第 N 份后执行采纳：
.venv\Scripts\python.exe skills/builtin/baicatcha/scripts/arena.py pick --dir "<DIR>" --index <N>
```

`pick` 会把选中的方案写入 `<DIR>/work/storyboard.json` + `<DIR>/work/copy.json` 并走完双闸门落盘，之后直接跳到第 5 步生图与第 7 步入队即可。

## 第 2+3+4 步 · 拆解 → 整篇故事稿 → 切页分镜（你创作，脚本校验）

读 `<DIR>/source.txt`，先对照 `references/story-examples.md`（5 种味型 + 3 种开头）判断这篇素材属于哪种味型：
1. **先写顺整篇故事**：在脑中或草稿里先把素材一口气写成一篇 **300–500 字、有头有尾、有心理过渡的大白话连贯故事**，忠于原素材结局，不瞎编假反转或强行治愈。
2. **再按节奏切页**：把写顺的整篇故事切成 12–20 页，写入 `<DIR>/work/storyboard.json`：

```json
{
  "topic": "一句话主题",
  "structure_tag": "V1-V6 之一（见 profiles/图文故事/anti-template.md 第二节，六选一，连续两篇不许同一种）",
  "source_summary": "原文 50 字内摘要；topic 分支写主题本身",
  "analysis": {"素材依据": "视频用真实时间码；无时间码用出处片段，主题注明来自题面"},
  "rewrite": {"本篇选择": "选定哪种味型与开头，哪处动作改变了局面，最后停在哪个真实细节"},
  "characters": [{"name": "", "role": "", "look_zh": "", "look_en": ""}],
  "theme_color": "米白纸底 + 明黄/正红小面积重色（可省）",
  "pages": [
    {"kind": "cover", "cast": ["角色名"], "title": "页标题（字数不限）",
     "lines": ["短句（字数与条数不限）"], "visual_zh": "童趣具体化画面", "visual_en": "english scene",
     "narration": "旁白：1-3 句连贯大白话（10-35 字），像真人讲故事自然衔接上一页与下一页",
     "dialogues": [{"speaker": "角色名", "text": "这个角色说的话"}],
     "theme_color": "#FFFDF8"}
  ]
}
```

- `pages` 页数不限（1 页也能跑）：首张默认 cover，其余默认 content；旧 cta 仍可用。按素材断页，analysis/rewrite 的键名与数量不限。
- `narration`（旁白）与 `dialogues`（对白）**一旦写定，就是图上要印的字**：生图提示词会把它们逐字照抄进画面，一个字都不许改、不许缩写、不许概括。
- 旁白**内容本身**服从 `profiles/图文故事/preferences.md`「先写顺整篇故事，再用大白话连贯分镜」与 `references/story-examples.md`：P1 封面旁白控制在 25–35 字以内；每页大白话自然衔接；**人物开口说的话一律只进 `dialogues` 嘴边气泡框，顶部 `narration` 绝不重复写引号台词**。
- 写完脚本会自动过两道机械闸门（挡在生图花钱之前）：
  1. 潜台词/查重闸门（`copy_gate`）：一句话主题（<120 字）严查复读（34%/8字）；完整长故事（≥120 字）自动放宽（68%/14字），只拦整句照抄，不再误杀正常大白话；确实要放行加 `--allow-repeat`。
  2. 结构与套路闸门（`structure_gate`）：核对 `structure_tag`（必填 V1-V6，自动写入 `manifest.json`，最近 2 篇不许重复），同时扫描所有分镜页面的画面/旁白/对白是否踩治愈套路黑名单（如“抱抱小时候”“重养”“和解”等），命中直接退出码 2 拦下；AI 绝不擅自跳过，仅当用户明确点名放行（如真实和解故事或续跑旧稿）时才允许传 `--skip-structure-gate`。
- 出图时：旁白画在页面顶部、无气泡框；对白画成气泡，长在 `speaker` 嘴边，气泡尾巴指向他张开的嘴。两个字段都缺时，才退回 `title`+`lines` 的旧整块排法。
- topic 分支：区分题面事实与创作设定，不编造假原文。

```powershell
.venv\Scripts\python.exe skills/builtin/baicatcha/scripts/viral_pipeline.py storyboard --dir "<DIR>" --json "<DIR>/work/storyboard.json"
```

产出 `storyboard.md`（素材依据 + 本篇选择 + 分镜表 + 人物锁表）与 `pages.json`。

## 第 5 步 · 生图（3:4 / 1080x1440）

`storyboard` 和 `gen_pages` 自动比较同目录最近五篇故事的依据与收尾，结果在 `manifest.json` 的 `recent_story_review`。创作时也读这些故事的分镜，比较转折、收尾动作及叙述方式。相似来自素材就保留；不同素材却套用同一收尾，就依据本篇已经发生的动作自动改稿并重跑，不让用户逐步审核。不要通过改标点或换同义词来过检查。

本工作台已按用户要求设定：**生图默认直接走 API（`--via api`，读取项目根 `.env` 里的 `IMG_BASE_URL` / `IMG_MODEL` / `IMG_API_KEY`）**。用户挑完稿并明确要求生图后，直接执行 `gen_pages --dir "<DIR>" --via api`（不传 `--via` 也默认走 `api`），不再反复询问是否走本地 `shim` 或要求另配 `IMG_RELAY_*`。`offline` 仅供用户点名的试稿，不算已出图片。正常任务须实际检查图片后交付草稿，不自动公开发布。

## 第 6 步 · 配文（默认抖音图文）

默认平台是**抖音图文**；要发小红书才显式传 `--platform xiaohongshu`。两个平台的图片规格一样（1080×1440，3:4），只有配文上限不同：

| 平台 | 标题 | 话题 | 说明 |
|---|---|---|---|
| douyin（默认） | ≤30 字 | ≤5 个 | 超了只警告、不拦；发抖音时脚本是硬限 |
| xiaohongshu | ≤20 字 | ≤10 个 | 同上 |

写 `<DIR>/work/copy.json`（title 必须带 1-2 个 emoji + 不超平台上限；正文两平台都 ≤1000 字，建议 300-600、分短段，不强加互动问句）：

```powershell
.venv\Scripts\python.exe skills/builtin/baicatcha/scripts/viral_pipeline.py copy --dir "<DIR>" --json "<DIR>/work/copy.json" --platform douyin
```

## 第 6.5 步 · 对抗复核（结构 + AI 味黑名单双检查，必做）

`viral_pipeline.py copy` 落盘时已经自动跑了一遍 `structure_gate`（核对 `structure_tag` 最近 2 篇不重复 + 整篇配文黑名单与反衬式重构）。如单独复核，也可手工跑：

```powershell
.venv\Scripts\python.exe skills/builtin/baicatcha/scripts/structure_gate.py --dir "<DIR>" --tag <storyboard.json 里的 structure_tag> --text "<配文正文>" --opening "<配文开头段>" --pages-json "<DIR>/pages.json"
```

规则来源与人工对抗复核（对比者/挑刺者/扫描者）见 `profiles/图文故事/anti-template.md` 第六节。
退出码 2＝结构近期重复或命中黑名单，回 storyboard/copy 步骤换结构重写，不是换措辞；
不加 `--allow-repeat` 这类放行参数——结构重复没有"确实要放行"的例外，字面查重才有。

## 第 7 步 · 进发布队列（draft）

平台沿用第 6 步记下的（不给 `--platform` 就跟 copy 一致），默认抖音：

```powershell
.venv\Scripts\python.exe skills/builtin/baicatcha/scripts/viral_pipeline.py enqueue --dir "<DIR>"
```

POST `http://localhost:7860/api/schedule`：`kind=content, status=draft, source=chat, platform=xiaohongshu`。失败退出码 5，stderr 会给可手工执行的 POST 命令，产物不受影响。

## 第 8 步 · 验收汇总

```powershell
.venv\Scripts\python.exe skills/builtin/baicatcha/scripts/viral_pipeline.py finish --dir "<DIR>"
```

PASS 要求：`images/page_*.png` 全部 3:4（张数不限）；`storyboard.md` / `copy.md` / `manifest.json` / `pages.json` 齐全。交付时给：

1. 封面图（相对路径 `outputs/viral-…/images/page_1.png`）
2. 拆解表结论（3-5 句说清为什么爆、怎么复刻）
3. copy.md 全文
4. 发布队列确认一行（draft 的 id / url）
