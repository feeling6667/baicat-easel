---
name: skill-aidso-douyin
description: >
  AIDSO（爱搜）抖音「低粉爆款」选题榜数据采集：抓 https://dso.aidso.com/DouyinTopic/lowPowderPop
  的全量榜单（站点公开上限 2000 条），输出 CSV + JSON 到 outputs/。
  用户说"抓低粉爆款榜"、"采 AIDSO 榜"、"抖音低粉爆款数据"、"扒一下这个榜单"、
  给了 dso.aidso.com 的链接要数据时触发。
  边界：只覆盖「低粉爆款」这一个公开榜单；要会员库（16.8 万条）需用户自己登录，
  本技能不代登录、不碰账号。
layer: discover
---

# AIDSO 抖音低粉爆款榜采集

> 打开站点页面、调用页面自带的签名函数现签每一页，把榜单全量抓下来落成表格。
> 不用登录、不用会员；站点公开多少就抓多少（当前 2000 条）。

## 什么时候用

- 用户要「抖音低粉爆款榜」的数据，或贴出 `dso.aidso.com/DouyinTopic/lowPowderPop` 这类链接要导出数据。
- 用户想定期看这个榜的变化（跑一次就是当天的快照）。

不适用：需要登录会员才有的数据（原始库 16.8 万条）、别的榜单（那是别的接口，需另做）。

## 输入

| 字段 | 必填 | 说明 |
|------|------|------|
| limit | 否 | 最多抓多少条，默认 2000（站点公开上限，抓满就停） |
| topic | 否 | 输出主题目录名，默认 `AIDSO抖音低粉爆款榜` |
| out | 否 | 直接指定输出绝对目录（高级用，一般不用） |

## 输出

- 位置：`outputs/<topic>/<YYYYMMDD_HHMM>/`
- 文件：`抖音低粉爆款榜_<YYYYMMDD>.csv`（带 BOM，Excel 直接开）与同名 `.json`
- 列（24 项）：排名、视频标题、作者、粉丝数(+原始)、点赞数(+原始)、评论数(+原始)、
  分享数(+原始)、收藏数(+原始)、发布时间、时长秒、话题标签、相关词、视频评分、
  视频标签、视频链接、作者主页、作者ID、视频ID、数据更新时间
- 脚本最后一行会打印 `RESULT_JSON:{count,total_record,csv,json}`，据此取回结果向用户汇报。

## 执行步骤

工作目录为项目根（`EASEL_ROOT`）。一条命令即可：

```bash
# 全量（默认 2000 条，约 2 分钟）
".venv\Scripts\python.exe" skills/builtin/skill-aidso-douyin/scripts/run.py

# 只要前 300 条（快，约 30 秒）
".venv\Scripts\python.exe" skills/builtin/skill-aidso-douyin/scripts/run.py --limit 300

# 指定主题目录
".venv\Scripts\python.exe" skills/builtin/skill-aidso-douyin/scripts/run.py --topic 我的选题
```

> 若当前环境已激活 EASEL 的 .venv，`python` 与 `.venv\Scripts\python.exe` 等价，二选一即可。
> 本技能只用 Python 标准库 + Node，不装额外依赖。

跑完读 `RESULT_JSON` 那行拿到 csv/json 路径和条数，向用户汇报：
抓了多少条、覆盖什么时间段、点赞/粉丝分布、Top 作品。

## 依赖

- 本机需装 **Node.js**（脚本是 node 跑的）与 **Chrome 或 Edge**（无头浏览器，脚本会自动找）。
- 两者都没有时，脚本会明确报错并提示装什么，不会静默失败。
- 需要能访问 `dso.aidso.com` 与 `api.aidso.com`（外网）。

## 失败处理

| 现象 | 原因 | 处理 |
|------|------|------|
| `没找到 Node.js` | 本机没装 node | 去 https://nodejs.org 装 LTS 版 |
| `没找到 Chrome/Edge` | 浏览器不在默认路径 | 设环境变量 `CHROME_PATH` 指向 chrome.exe |
| `页面签名函数没加载出来` | 网络不通 / 被风控拦截 / 站点改版 | 换个网络重试；持续失败说明站点改版，需重新适配签名 |
| `一条都没取到` | 接口变了或返回异常 | 同上，属站点改版 |
| 条数少于 2000 | 偶发某页失败 | 脚本已内置每页重试 3 次 + 缺量补扫，正常应满；仍缺则重跑 |

## 使用边界

- 数据是站点**公开**的 2000 条；会员库里另有约 16.8 万条，属于要登录付费的部分，本技能不涉及。
- 站点改版（改签名或换接口）后本技能会报错退出，不会给出半份脏数据。届时需要重新适配。
- 抓的是当天快照，榜单会变，每天跑一次才反映最新。
