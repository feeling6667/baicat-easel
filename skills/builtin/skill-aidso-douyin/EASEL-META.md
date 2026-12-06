# Easel SKILL 元数据

| 字段 | 值 |
|------|-----|
| **SKILL 名称** | skill-aidso-douyin |
| **所属层** | discover |
| **来源类型** | 自研（基于 AIDSO 站点公开接口 + 浏览器现签） |
| **原始来源** | YG 接单交付成果（runs/aidso）固化而来 |
| **参考项目** | 1) AIDSO 站点公开接口 `api.aidso.com/dso/api/video_library/search/low_fans_hig`；2) 站点自身的 axios 签名拦截器（ts/he/sign 现算） |

> 整理时间: 2026-10-29
> 用途: 来源溯源与致谢

## 实现说明

- **不硬算签名**：签名算法在站点混淆 JS 里，本技能打开页面调用站点自己的 `window.sh` / `window.he` 现签每一页，站点改算法也只需重跑（算法变则报错提示重新适配）。
- **纯标准库 + node**：采集器 `scripts/aidso_crawler.js` 只用 node 内置模块（http/child_process/fs），无第三方依赖；`scripts/run.py` 只用 python 标准库。
- **统一产物路径**：默认输出 `outputs/AIDSO抖音低粉爆款榜/<时间戳>/`，遵守 `output_paths.py` 的 outputs 约定。
- **健壮性**：每页重试 3 次；抓完比对站点 `total_record`，缺量自动补扫；失败退出码非 0，不产半成品。
- **实测**：2026-10-29 全量跑通，2000 条，唯一 video_id 2000，发布时间/标签空值 0。
