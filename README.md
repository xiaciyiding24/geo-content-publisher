# geo-content-publisher

<a id="top"></a>

![封面：GEO 内容 投放与回测 — GEO Content Publisher & Optimizer](assets/cover.png)

> **中文** · GEO 内容投放与回测：25 个平台智能选台、黄金时段排期、A/B 轮投、AI 引用探针回测与 KPI 闭环
>
> **English** · GEO content publisher: smart channel selection across 25 platforms, prime-time scheduling, A/B variants, AI-citation probes and a KPI closed loop

**Start here / 从这里开始** · [⚡ Quickstart / 30 秒上手](#quickstart) · [English](#english) · [Download ZIP / 下载](https://github.com/xiaciyiding24/geo-content-publisher/releases/latest/download/geo-content-publisher.zip) · [All 29 Skills / 全部合集](https://github.com/xiaciyiding24/xiaciyiding24)

**中文** · [English](#english)

---

<!-- quickstart:start -->
## ⚡ 30 秒上手 · 30-second quickstart

**1. 让 Agent 自己装（推荐）**：把本仓库链接发给支持 `SKILL.md` 的 Agent（Claude Code / Codex / WorkBuddy 等），直接说：

> 帮我安装这个 Skill：https://github.com/xiaciyiding24/geo-content-publisher。阅读 SKILL.md 后，用 geo-content-publisher 为这篇文章制定投放计划，并安排 A/B 轮投。

**Let your Agent install it (English)**: send this repo URL to a `SKILL.md`-compatible Agent and say:

> Install this skill: https://github.com/xiaciyiding24/geo-content-publisher. Read SKILL.md and help me with my first task.

**2. 下载 ZIP / Download ZIP**

[![Download ZIP](https://img.shields.io/badge/Download_ZIP-2ea44f?style=for-the-badge&logo=github&logoColor=white)](https://github.com/xiaciyiding24/geo-content-publisher/releases/latest/download/geo-content-publisher.zip) [![All 29 Skills](https://img.shields.io/badge/All_29_Skills-0969da?style=for-the-badge&logo=github&logoColor=white)](https://github.com/xiaciyiding24/xiaciyiding24)

⭐ [喜欢就点个 Star / Star this repo](https://github.com/xiaciyiding24/geo-content-publisher/stargazers) — 你的 Star 会帮助更多人发现这个 Skill。/ Your star helps more people discover it.

解压后，把仓库根目录（`SKILL.md` 所在处）放进 Agent 的 Skills 目录；也可以从命令行安装：

```bash
# 一条命令安装（推荐，自动识别 SKILL.md）/ one-command install via skills CLI
npx skills@latest add xiaciyiding24/geo-content-publisher
# 或者 / or clone the repo
git clone https://github.com/xiaciyiding24/geo-content-publisher.git
```

**English**: unzip the download and put the repository root (where `SKILL.md` lives) into your Agent’s skills directory, or run the git clone command above.

**环境 / Requires**：zero-dependency core · optional extras in requirements.txt · [完整说明 / Docs ↓](#english) · [回到顶部 / Top ↑](#top)
<!-- quickstart:end -->

---
GEO（生成式引擎优化）内容自动投放与效果回测。让你的内容被豆包、DeepSeek、GPT 等 AI 引擎「看见」并引用。

## 两种投放模式

1. **成品直投**：提供文章标题/正文/链接，直接投放
2. **一键生成+投放**：仅提供产品名称、网址或一句话，自动生成 GEO 优化内容包并定时投放

## 核心能力

- **25 个内容平台**：国内 15+（知乎/百家号/小红书等）+ 海外 10（Medium/Reddit 等）
- **智能选台**：引擎覆盖 × 产品类型打分，精准度 × 覆盖率双维选台
- **GEO 内容评分闸门**（0-100）与黄金时段自动排期
- **多平台并行投放**、变体 A/B 轮投、UTM 链接追踪
- **指定目标 AI 平台**：豆包/DeepSeek/GPT/通义千问/Kimi/文心/元宝/Perplexity 等，自动解析为投放渠道
- **效果回测探针**：次日/一周/一月/自定义；执行失败与真实未提及严格区分、不计入曝光率
- **投放闭环**（v1.6.0）：战役级目标受众 × 投放场景 × KPI 达成率监控、多维对比、优化建议落成行动台账
- **报告输出**：Word/Excel/PPT 图文报告一键保存桌面

## 工程兜底

Playwright 浏览器自动化 + 官方 API（含 WordPress REST）+ 手动成品稿三级兜底；内置广告法检查、节奏防风控、指纹去重、源站 robots/llms.txt/FAQ 加固。

## 目录结构

```
scripts/      # 投放与回测脚本
references/   # 平台渠道与方法论
tests/        # 12 个测试用例
data/         # 配置数据
```



## 使用边界 / Usage boundaries

- **中文**：请先阅读 `SKILL.md` 与仓库内的 `references/`；核验输入、来源、假设与输出，再用于实际决策。涉及外部发送、提交、付款、投资或隐私数据时，最终操作由用户确认。
- **English**: Read `SKILL.md` and the repository references first. Verify inputs, sources, assumptions and outputs before acting. For external messages, submissions, payments, investments or private data, the user should make the final decision.

## License

MIT License © 2026 xiaciyiding24 · 可自由使用、复制、修改、合并、发布、分发、再许可及销售，须保留版权与许可声明。见 [LICENSE](LICENSE)。
## English

**GEO (generative-engine optimization) content publishing & back-testing.** Publish finished articles or auto-generate GEO-optimized content packs and schedule them across 25 platforms (15 domestic + 10 international). Smart channel selection (engine coverage × product-type scoring), GEO content score gate (0-100), prime-time scheduling, parallel multi-platform publishing, A/B variant rotation and UTM tracking; target AI platforms (Doubao, DeepSeek, GPT, Qwen, Kimi, Perplexity...) auto-resolve to channels. Post-publish back-testing probes measure AI citations with strict failure-vs-not-mentioned separation, plus KPI closed-loop monitoring and Word/Excel/PPT reports. Playwright + official APIs + manual fallback; ad-law checks, anti-throttling pacing, fingerprint dedupe and robots/llms.txt hardening.

<p align="right"><sub><a href="#top">↑ 中文 / Back to top</a></sub></p>
