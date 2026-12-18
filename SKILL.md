---
name: geo-content-publisher
version: 1.6.0
display_name: GEO内容智能投放与闭环优化
display_name_en: GEO Content Auto-Publisher & Closed-Loop Optimizer
description_zh: >
  GEO（生成式引擎优化）内容自动投放与闭环优化 skill v1.6.0。覆盖国内15+海外10
  共25个内容平台，内置智能选台（引擎覆盖×产品类型打分）、GEO内容评分闸门
  （0-100）、黄金时段自动排期、变体A/B轮投与UTM追踪，可直投豆包/DeepSeek/GPT/
  千问/Kimi/文心/元宝/Perplexity/扣子/百川/零一万物/Minimax/智谱AI 等13+AI平台。投放后自动生成回测探针
  （次日/一周/一月），区分执行失败与真实未提及，支持健康度巡检、来源流失对比
  与boost补投建议，一键生成 Word/Excel/PPT 报告。Playwright浏览器自动化+官方
  API+手动成品稿三级兜底，含广告法检查、防风控、指纹去重与源站robots/llms.txt/
  FAQ 加固。
description_en: >
  GEO (Generative Engine Optimization) auto-publishing & closed-loop skill v1.6.0.
  Covers 15 domestic + 10 overseas content platforms with smart channel selection
  (engine coverage × product-type scoring), GEO content score gate (0-100),
  golden-hour scheduling, A/B variant rotation, and UTM tracking. Direct publishing
  to 13+ AI platforms (Doubao/DeepSeek/GPT/Tongyi/Kimi/Wenxin/Yuanbao/Perplexity/
  Coze/Baichuan/Wanwu/Minimax/ZhipuAI). Post-publish probing (D+1/7/30) with strict
  separation of execution failures from real non-mentions, adapter health checks,
  cross-stage source-loss comparison, and boost recommendations. One-click Word/Excel/PPT
  reports. Playwright + official API + manual fallback with ad-law checks, anti-bot pacing,
  fingerprint deduplication, and source-site robots/llms.txt/FAQ hardening.
description: GEO（生成式引擎优化）内容自动投放与效果回测。支持两种模式：①用户提供文章标题/正文/链接，直接投放；②用户仅提供产品名称、网址或一句话，自动生成 GEO 优化内容包并定时投放。覆盖国内 15 + 海外 10 共 25 内容平台，内置智能选台（引擎覆盖×产品类型打分）、GEO 内容评分闸门（0-100）、黄金时段自动排期、多平台并行投放、变体 A/B 轮投与 UTM 链接追踪；可直接指定目标 AI 平台（豆包/DeepSeek/GPT/通义千问/Kimi/文心/元宝/Perplexity/扣子/百川/零一万物/Minimax/智谱AI），自动解析为对应投放渠道。投放后自动生成效果回测探针（次日/一周/一月/自定义），执行失败（登录拦截/JS 输入失败/网络不通）与真实未提及严格区分、不计入曝光率，支持探针适配健康度巡检、跨阶段来源流失对比与曝光缺口补投建议（boost），在对话框反馈曝光率与引用结果，并可一键生成 Word/Excel/PPT 图文报告保存到桌面。Playwright 浏览器自动化 + 官方 API（含 WordPress REST）+ 手动成品稿三级兜底，内置广告法检查、节奏防风控、指纹去重、源站 robots/llms.txt/FAQ 加固。v1.6.0 新增闭环：以战役为单位定义目标受众、投放场景与可衡量 KPI，精准度×覆盖率智能选台与场景提问矩阵，KPI 达成率监控与快照基线，受众×场景×引擎×阶段多维对比，优化建议落成可回写状态的行动台账，loop 一眼看清闭环下一步。触发词：GEO、生成式引擎优化、AI 搜索优化、内容投放、投放到知乎/百家号/Medium/小红书/Reddit、让豆包/DeepSeek/GPT/千问/扣子推荐、llms.txt、定时投放、黄金时段投放、内容分发、投放效果、效果回测、回测报告、补投建议、目标受众、投放场景、KPI、多维对比、优化建议、投放闭环。
license: MIT
author: "Skill of Me"
allowed-tools: Bash, Read, Write, Edit, Glob, Grep, WebFetch, WebSearch
---

# GEO 内容自动投放与效果回测

让产品内容被 AI 搜索引擎（DeepSeek/豆包/元宝/文心/ChatGPT/Perplexity 等）抓取并引用。
核心逻辑：**AI 引擎的答案来自它们抓取过的高权重公开内容**，所以投放目标是这些引擎
高频引用的内容平台，内容形式以 Q&A 结构、可验证事实、清晰小标题为优先。

## 三条铁律（每次投放前必须确认）

1. **不编造事实**：模板稿中的 `[请填写]`/`[请补充]` 占位符必须由用户提供真实信息
   补全后才可投放；无法核实的表述要删除。v1.5.0 起这条由代码把关：`publisher.py`
   发现未补全的占位符（文章标题/正文、FAQ 答案、标题变体）时整批拒绝，返回
   `placeholder_blocked` 与退出码 1，确认无误才用 `--force` 放行。
2. **过合规检查**：生成内容后必须运行广告法极限词检查（`content_generator.py` 内置），
   命中即提醒用户修改，不得直接投放。
3. **发布前人工确认**：浏览器自动化默认停在"发布"按钮前等用户确认；仅当用户明确
   要求全自动时才使用 `--auto-submit`。

## 工作流总览

```
用户输入 ──┬─ 文章标题/正文/链接 ──> R2 打包现成文章
           └─ 产品名/网址/一句话 ──> R1 生成内容包
                                        │
              (Agent 按 geo-writing-guide 润色 + 用户补全占位符)
                                        │
              (score 内容评分闸门 ≥60 分才投；recommend 智能选台)
                                        │
                       R3 选择目标平台 → R4 执行投放（并行/变体轮投/UTM）
                                        │
                       R5 定时投放（黄金时段队列 + 系统计划任务）
                       R6 源站加固（robots.txt / llms.txt / FAQ Schema）
                       R7 效果回测（探针 → 统计/对比/boost 补投 → 桌面报告）
                       R8 闭环优化（受众×场景×KPI → 计划 → 追踪 → 对比 → 行动 → 再投放）
```

## R1. 由产品信息生成内容包

用户只给了产品名/网址/一段话时：

```bash
python scripts/content_generator.py new \
    --product "云雀CRM" --url https://yunque.example.com \
    --desc "面向中小企业的轻量客户管理系统" \
    --keywords "CRM,客户管理,销售跟进" \
    --tone professional --variants 3 \
    --platforms zhihu,csdn,medium --out data/pkg_yunque.json
```

生成包含 3 个文章变体（Q&A 文章/列表文/百科段）、6 条 FAQ、标题变体、
平台适配提示、合规告警、排期建议的 JSON 内容包。

**关键步骤**：模板稿只是骨架。生成后你（Agent）应：
1. 阅读 [references/geo-writing-guide.md](references/geo-writing-guide.md) 的写作规范；
2. 结合用户提供的信息把占位符补全、把模板句改写成自然流畅的真实内容；
3. 将润色后的内容写回内容包 JSON 的 `articles[].body`；
4. 用户信息不足时，先向用户提问（价格/功能/差异点），不要自己编。

**投放前评分闸门（v1.3.0）**：润色完成后跑 GEO 内容评分，<60 分先按建议改稿：

```bash
python scripts/content_generator.py score data/pkg_yunque.json
# 打分项：FAQ结构 / 小标题层级 / 疑问句信号 / 正文字数 / 事实密度 / 关键词覆盖 /
#        合规检查 / 官网来源 / 内容新鲜度 / 多媒体引用 / 链接密度（合计 100）
# 总分 <60 时退出码为 1，并给出逐项改进建议
```

## R2. 打包现成文章投放

用户提供了文章（三种输入任选）：

```bash
# 正文在文件里
python scripts/content_generator.py from-article --title "标题" \
    --content-file draft.md --product "云雀CRM" --platforms zhihu --out pkg.json

# 只给了链接（自动抓取正文）
python scripts/content_generator.py from-article --title "标题" \
    --article-url https://blog.example.com/post --out pkg.json

# 正文直接粘贴
python scripts/content_generator.py from-article --title "标题" \
    --content "正文……" --out pkg.json
```

链接抓取失败（反爬）时，请用户直接粘贴正文，不要反复重试。

只想把某个网页抽成正文（先看看内容再决定要不要投）时，`url_fetcher.py` 可独立运行：

```bash
python scripts/url_fetcher.py https://blog.example.com/post --json --timeout 20
python scripts/url_fetcher.py https://blog.example.com/post --out fetched.json
```

只接受 http/https，`file://` 等本地协议一律拒绝（防止把本机文件读进外发内容包）。

## R3. 选择目标平台

平台注册表见 `data/platforms.json`（v1.3.0 扩容至 国内 15 + 海外 10 = 25 平台，
含各平台被哪些 AI 引擎引用、风险等级、发布间隔限制、产品类型 tags、
读者活跃黄金时段）。选择原则见 [references/platforms-guide.md](references/platforms-guide.md)：

| 产品类型 | 首选国内 | 首选海外 |
|---|---|---|
| 技术/开发者工具 | CSDN、掘金、博客园、知乎 | Dev.to、Hashnode、GitHub |
| B2B/SaaS | 知乎、百家号、51CTO | Medium、LinkedIn、WordPress |
| 大众消费品 | 头条号、小红书、百家号、B站专栏 | Medium、Substack、Reddit |
| 腾讯生态相关 | 公众号（手动）、腾讯云社区 | — |

**智能选台（v1.3.0）**——不确定投哪里时，让引擎覆盖×产品类型打分说话：

```bash
# 按"被多少目标引擎引用 × 产品类型匹配 × 风险"打分排序，直接给出推荐组合
python scripts/content_generator.py recommend --product "云雀CRM" \
    --desc "面向中小企业的客户管理系统" --engines doubao,deepseek --top 6
```

未知平台报错时检查注册表，不要臆造平台 id。

### 按 AI 平台（引擎）直接指定投放目标（v1.1.0）

用户说“投放到豆包/DeepSeek/GPT/千问”时，用 `--engines` 自动解析为该引擎高权重引用的内容渠道（映射见 `data/ai_engines.json`）：

```bash
# doubao,deepseek → 10 个渠道: toutiao/zhihu/baijiahao/jianshu/csdn/juejin/github_pages/cnblogs/oschina/51cto
python scripts/publisher.py --package pkg.json --engines doubao,deepseek --dry-run

# AI 平台与内容平台可混用，自动去重
python scripts/publisher.py --package pkg.json --platforms medium --engines qianwen --dry-run
```

可用引擎 id（13 家，取自 `data/ai_engines.json`）：`doubao` 豆包 / `deepseek` DeepSeek / `chatgpt` ChatGPT / `qianwen` 通义千问 / `kimi` Kimi / `wenxin` 文心一言 / `yuanbao` 元宝 / `perplexity` Perplexity / `coze` 扣子 / `baichuan` 百川智能 / `wanwu` 零一万物 / `minimax` Minimax / `zhipu` 智谱AI。

## R4. 执行投放

```bash
# 先 dry-run 看计划（含各平台将使用的文章变体）
python scripts/publisher.py --package pkg.json --platforms zhihu,csdn --dry-run

# 自动模式（浏览器已登录态填写，默认停在发布按钮前等确认）
python scripts/publisher.py --package pkg.json --platforms zhihu,csdn --mode auto

# 并行投放（v1.3.0）：API/手动渠道并行执行，浏览器渠道默认仍串行
python scripts/publisher.py --package pkg.json --platforms csdn,devto,medium --workers 4

# 变体 A/B 轮投 + UTM 追踪（v1.3.0）：多文章变体按平台轮换，
# 正文中的产品链接自动加 utm_source=平台，回测可按变体对比曝光率
python scripts/publisher.py --package pkg.json --platforms zhihu,csdn,juejin,jianshu \
    --rotate-variants --utm

# 全自动（用户明确要求时）
python scripts/publisher.py --package pkg.json --platforms csdn --mode auto --auto-submit

# 纯手动模式：生成按平台排版的成品稿 + 操作步骤
python scripts/publisher.py --package pkg.json --platforms wechat_mp --mode manual
```

投放链路：`api`（有密钥直发：dev.to/Medium/Hashnode/WordPress）→
`playwright`（浏览器填写）→ 失败自动降级 `manual` 成品稿。**任何情况下不丢稿**。
并行说明：结果与日志始终按平台输入顺序返回；浏览器渠道因登录态与人工确认
默认串行，确认各平台登录档互不干扰后可用 `--parallel-browsers` 并入并行池。

首次使用浏览器自动化前，每个平台需要先登录一次（详见
[references/platforms-guide.md](references/platforms-guide.md) 登录章节）。

手动发布完成后回填记录（让去重与节奏控制生效）：

```bash
python scripts/scheduler.py log-publish --package pkg.json --platform zhihu --url https://zhuanlan.zhihu.com/p/xxx
```

## R5. 定时投放

```bash
# 添加任务：2026-08-26 09:00 开始，每天重复投放
python scripts/scheduler.py add --package pkg.json --platforms zhihu \
    --at "2026-08-26 09:00" --repeat daily

# 黄金时段投放（v1.3.0）：按各平台读者活跃时段自动排期，
# 每平台一个独立任务、相邻错峰 2 小时（--stagger-hours 可调）
python scripts/scheduler.py add --package pkg.json --platforms zhihu,toutiao,baijiahao --at best
python scripts/scheduler.py best-time --platforms zhihu,toutiao   # 只查不建

python scripts/scheduler.py list            # 查看队列
python scripts/scheduler.py run             # 执行到期任务
python scripts/scheduler.py remove --task-id T_xxxxxxxx
python scripts/scheduler.py install-cron    # 打印系统计划任务安装命令
```

节奏控制自动生效：同平台遵守 `min_interval_hours` 与 `daily_limit`，
相同内容重复投放会被指纹去重拦截（`--force` 可覆盖）。
失败任务自动重试，3 次后标记 failed。定时细节见
[references/scheduling-guide.md](references/scheduling-guide.md)。

## R6. 源站 GEO 加固（可选但强烈建议）

用户有官网时，顺带生成三件套提升源站被 AI 引用概率：

```bash
python scripts/ai_visibility.py robots --domain example.com --out robots.txt
python scripts/ai_visibility.py llms --product "云雀CRM" \
    --url https://example.com --package pkg.json --out llms.txt
python scripts/ai_visibility.py faq-schema --package pkg.json --out faq.jsonld
```

将 robots.txt / llms.txt 部署到站点根目录，faq.jsonld 嵌入页面 `<head>`。

## R7. 投放效果回测（v1.2.0）

投放完成后生成探针，在投放后第 2 天/一周/一个月（可自定义）向目标 AI 平台提问，
检查产品是否被提及/引用。详细口径见 [references/effect-tracking.md](references/effect-tracking.md)。

```bash
# 1) 投放后生成回测探针（默认 +1/+7/+30 天，客户可自定义如 1,7,30,90）
python scripts/effect_tracker.py sync --days 1,7,30 --engines doubao,deepseek,qianwen

# 2) 查看到期探针（Agent 在对话框中逐条向对应 AI 平台提问）
python scripts/effect_tracker.py list --due

# 3) 提问后录入结果：cited 引用/mentioned 提及/partial 间接/not_found 未提及
python scripts/effect_tracker.py record --probe-id PB_xxxxxxxx --result cited \
    --snippet "回答中提到产品并附来源链接" --url https://...

# 3b) 提问失败（登录拦截/JS 输入失败/网络不通等）录 error，绝不录成 not_found；
#     执行失败不计入曝光率，避免技术问题拉低真实效果
python scripts/effect_tracker.py record --probe-id PB_xxxxxxxx --result error \
    --error-type login_blocked --note "弹出微信扫码登录，无法进入会话"

# 4) 对话框反馈统计（曝光率/趋势/最佳 AI 平台/变体对比，失败单列）
python scripts/effect_tracker.py stats

# 5) 探针适配巡检：各引擎失败分布 + 维护建议；修复适配后标记复核并重跑
python scripts/effect_tracker.py probe-health
python scripts/effect_tracker.py probe-health --mark kimi:ok
python scripts/effect_tracker.py retry-errors --engine kimi

# 6) d7/d30 完成后跨阶段对比：被引用（带来源）占比是否下降，判断来源链接流失
python scripts/effect_tracker.py compare

# 7) 曝光缺口补投建议（v1.3.0）：哪个引擎没提你 → 补投哪些渠道
python scripts/effect_tracker.py boost

# 8) 生成 Word/Excel/PPT 图文报告保存到桌面（字体/图表已做防报错处理）
python scripts/effect_tracker.py report --format all
python scripts/effect_tracker.py report --format all --campaign crm  # Word/Excel/PPT 追加 KPI 达成、多维对比、优化行动与闭环状态
python scripts/report_builder.py --format excel --out-dir reports   # 直接调也可，--out-dir 优先于 GCP_REPORT_DIR

# 9) 可选：自动检查已发布文章链接是否仍在线（并发探测，fail-open）
python scripts/effect_tracker.py auto-check
```

**Agent 执行回测的职责**：脚本只管理探针与结果，不代用户伪造回答。对每条到期探针，
你（Agent）应通过可用渠道（浏览器技能/用户代答）向对应 AI 平台真实提问，
再用 `record` 录入；提问失败按 `--result error --error-type` 如实记录失败类型，
无法提问时保留待回测状态并在对话框提醒用户。各平台入口与输入/发送定位提示见
`data/ai_engines.json` 的 `probe_adapter`，平台前端改版后先更新适配再重跑失败探针。

## R8. 投放—分析—优化闭环（v1.6.0）

适用于"要明确受众/场景、要可衡量指标、要持续迭代"的投放。详细字段与判读口径见
[references/campaign-guide.md](references/campaign-guide.md)。闭环模块只读取 R7 的真实探针，
不伪造回测结果；老探针没有受众/场景字段时归为"未指定"。

```bash
# 1) 生成配置模板，改完再加载；也可直接用 --audiences/--scenarios/--kpis 内联
python scripts/geo_campaign.py sample --out campaign.json
python scripts/geo_campaign.py init --id crm --product "云雀CRM" --config campaign.json

# 2) 计划：精准度（受众/场景/意图亲和）×0.6 + 覆盖率（引擎渠道）×0.4 排序，并生成场景提问矩阵
python scripts/geo_campaign.py plan --id crm --top 8

# 3) 投放：内容包带上 targeting，publisher 会把受众/场景写进发布日志
python scripts/content_generator.py new --product "云雀CRM" --audience "中小企业主,运营负责人" \
    --scenario "选型对比,上手实践" --platforms zhihu,csdn --out pkg.json
python scripts/publisher.py --package pkg.json --platforms zhihu,csdn --dry-run

# 4) 同步：把真实发布记录生成的探针打上受众/场景/提问词（可 --dry-run 预览）
python scripts/geo_campaign.py sync --id crm --package pkg.json --days 1,7,30
python scripts/effect_tracker.py list --due        # 仍按 R7 逐条真实提问并 record

# 5) 监控 KPI：达成率 = 权重加权，样本不足单列；--snapshot 留基线/趋势
python scripts/geo_campaign.py track --id crm --snapshot

# 6) 多维对比 + 优化建议：建议落进行动台账，状态可回写，闭环才真正合上
python scripts/geo_campaign.py compare --id crm --dims audience,scenario,engine,stage
python scripts/geo_campaign.py optimize --id crm --dry-run
python scripts/geo_campaign.py optimize --id crm
python scripts/geo_campaign.py actions --id crm --action-id AC_XXXXXXXX --status done

# 7) 闭环总览：当前卡在哪一步、下一步该做什么
python scripts/geo_campaign.py loop --id crm
```

默认 KPI：曝光率 ≥50%、被引用率 ≥20%、引用质量 ≥60%、覆盖完成率 ≥80%、执行失败率 ≤20%，
每组至少 3 条有效样本才判达标。受众/场景/KPI 全部可在 `sample` 生成的 JSON 里改，新增指标
只需在 `geo_campaign.py` 的 `SUPPORTED_METRICS` 注册算法，存储层与 CLI 不变。

## 合规红线

详见 [references/compliance.md](references/compliance.md)。摘要：
- 广告法极限词（最佳/第一/100%/零风险等）必须清除；
- 不伪装真实用户测评、不虚构数据与案例；
- 平台规则允许的前提下投放，被风控限流时改用手动降频，不做对抗；
- 医疗/金融/教育类内容需提示用户该领域有额外审查要求。

## Bundled Files

```
data/platforms.json              平台注册表（国内 15 + 海外 10，含 tags/黄金时段）
data/ai_engines.json             AI 引擎注册表（13 引擎→25 平台渠道映射 + 探针适配）
scripts/content_generator.py     内容包生成器（new / from-article / recommend / score / show）
scripts/url_fetcher.py           零依赖网页正文提取（gzip 解压 + 编码嗅探，可独立运行）
scripts/publisher.py             投放执行器（--platforms/--engines，三级链路，并行/轮投/UTM）
scripts/scheduler.py             定时投放队列（黄金时段 --at best + 手动发布回填）
scripts/effect_tracker.py        效果回测（sync/list/record/retry-errors/compare/probe-health/boost/auto-check/stats/report）
scripts/report_builder.py        Word/Excel/PPT 图文报告（--campaign 追加闭环区块，默认存桌面，可独立运行）
scripts/ai_visibility.py         源站加固（robots / llms.txt / FAQ Schema）
scripts/runtime_paths.py         路径解析（GCP_* 环境变量决定数据落点；注册表始终跟包走）
scripts/delivery_check.py        交付自检闸（清洁度 + 版本链 + 文档数字/命令对账）
scripts/geo_campaign.py          闭环战役（init/plan/sync/track/compare/optimize/actions/loop/sample/list）
references/campaign-guide.md     受众/场景/KPI 配置与闭环判读指南
references/geo-writing-guide.md  GEO 写作规范（Agent 润色必读）
references/platforms-guide.md    平台选择与登录配置指南（25 平台）
references/scheduling-guide.md   定时投放与计划任务配置（含黄金时段）
references/effect-tracking.md    效果回测口径与报告说明（含 boost/变体对比）
references/compliance.md         广告法与平台合规
data/publish_log.jsonl           投放日志（运行时生成，属用户历史，不随包上传）
data/queue.json                  投放队列（运行时生成，属用户历史，不随包上传）
data/effect_probes.json          回测探针库（运行时生成，属用户历史，不随包上传）
data/geo_campaigns.json          闭环战役配置（运行时生成，属用户历史，不随包上传）
data/geo_actions.json            优化行动台账（运行时生成，属用户历史，不随包上传）
data/geo_kpi_history.jsonl       KPI 快照历史（运行时生成，属用户历史，不随包上传）
data/browser-profiles/           浏览器登录档（含 Cookie，严禁打包上传）
```

## 运行数据落点（用户历史，默认在包内 data/）

`data/` 里的两份注册表是只读的、跟着包走；投放日志、队列、探针、战役配置、行动台账、
KPI 快照、成品稿、截图和浏览器登录档是**用户历史**，上传包前必须不在包内。指到包外即可：

| 环境变量 | 作用 | 默认 |
|---|---|---|
| `GCP_DATA_DIR` | 全部可写运行数据的根目录 | `data/` |
| `GCP_OUTPUT_DIR` | 手动成品稿目录 | `data/output/` |
| `GCP_SHOTS_DIR` | 投放截图目录 | `data/shots/` |
| `GCP_BROWSER_PROFILE_DIR` | 浏览器登录档（含 Cookie） | `data/browser-profiles/` |
| `GCP_REPORT_DIR` | 报告输出目录（设了就不探测桌面） | 桌面 |

未设这些变量时运行数据落在 `data/`，此时上传前必须先跑 `delivery_check.py` 确认包内
没有用户历史。API 直发密钥（`DEVTO_API_KEY` 等）见 platforms-guide 第 3 节，代码只从
环境变量读取，绝不写入文件或日志。

跑测试与本地验证时也用它把产物隔离到临时目录（`conftest.py` 已自动这么做）。

## 测试与发布闸

```bash
py -3.14 -m pytest -q                     # 全离线测试
py -3.14 -B scripts/delivery_check.py     # 发布关：不干净或有假话就退出码 1
py -3.14 -B scripts/delivery_check.py --clean   # 只清可再生缓存，不动用户数据
```

## Changelog

- **v1.6.0**（2026-12-11）：投放—分析—优化闭环。①新增 `geo_campaign.py`：以战役为单位定义目标受众、投放场景与可衡量 KPI（曝光率/被引用率/引用质量/覆盖完成率/执行失败率等 8 种指标，含目标值、方向、最小样本与权重）；②`plan` 用"精准度（受众/场景/意图亲和）×0.6 + 覆盖率（引擎渠道）×0.4"排序并生成场景提问矩阵；③`sync` 把真实发布记录生成的探针打上受众/场景/提问词，多维去重稳定不重复；④`track` 计算加权达成率并写 KPI 快照形成基线/趋势；⑤`compare` 支持受众×场景×引擎×阶段×平台×变体多维与交叉表；⑥`optimize` 综合 KPI 缺口、细分差异、补投缺口、探针健康与来源流失，生成带优先级和预期收益的行动台账，`actions` 可回写状态；⑦`loop` 一眼看清闭环卡点与下一步。内容包新增 `targeting`，发布日志与探针向后兼容地携带受众/场景维度；执行失败依旧不进曝光率分母。⑧`report --campaign` 在 Word/Excel/PPT 追加 KPI 达成、多维对比、优化行动与闭环状态区块，`stats` 摘要补受众/场景分组对比。新增 `references/campaign-guide.md`，离线测试 287→305 项（新增 18 项）。
- **v1.5.0**（2026-10-20）：结论可靠性、投放完整性与交付清洁三项收口。**结论可靠性**：
  ①`auto-check` 升级为三态——只有 404/410/451 判"确认失效"，网络错误/超时/403/429/5xx
  记"未能确认"（知乎、头条对无 Cookie 探测直接回 403，旧口径会把在线文章说成掉了）；
  ②报告"文章在线状态"分母改为去重后的链接数并显示检查时间，`state` 与旧 `alive` 布尔兼容；
  ③`due_probes` 对无法解析的 `due_at` 输出告警而不是静默漏掉探针。**投放完整性**：
  ④浏览器自动化里 `goto`/启动/截图异常不再抛出中断整批投放；⑤api/playwright 失败降级为
  手动成品稿时，把失败原因写进记录的 `error`/`degraded_from`，退出码与队列重试都按"未真的
  发布"处理（旧版降级后返回 0，定时任务以为成功不再重试）；⑥`content_hash` 改在加 UTM
  之后的正文上计算，去重不再误判。**安全**：⑦Excel 以 `=` 开头的单元格强制按文本写入
  （公式注入），所有写入统一剔除 XML 非法控制字符（否则整本工作簿写不出来）；⑧Markdown→HTML
  与 WordPress REST 正文做 HTML 转义（存储型 XSS）；⑨`url_fetcher` 只接受 http/https，
  `file://` 一律拒绝；⑩UTM 参数改用 urlencode 拼接。**口径统一**：⑪广告法极限词扫描扩展到
  FAQ、标题与全部变体（此前只扫文章正文，评分与实际投放内容口径不一致）；⑫占位符识别统一到
  一个正则，`llms.txt` 与 FAQ JSON-LD 不再输出 `[请填写]` 类假内容；`publisher.py`
  新增占位符投放闸门——文章标题/正文、FAQ 答案、标题变体里还有占位符时整批拒绝
  （`placeholder_blocked`、退出码 1、调度器按未完成重试），"铁律一"从口头约定变成代码
  保证，确认无误才用 `--force` 放行。**交付隔离**：⑬新增
  `runtime_paths.py`，`GCP_DATA_DIR/GCP_OUTPUT_DIR/GCP_SHOTS_DIR/GCP_BROWSER_PROFILE_DIR/
  GCP_REPORT_DIR` 可把运行数据指到包外，只读注册表始终跟包走；⑭损坏的 `effect_probes.json`
  与 `queue.json` 先备份为 `.corrupt-*` 再重建，不再静默清空用户历史；⑮新增
  `scripts/delivery_check.py` 发布闸：清洁度（二进制/字节码/日志/登录档/用户历史）、版本链、
  文档数字与命令行对账，任一不过退出码 1，`--clean` 只删可再生缓存。**CLI 诚实性**：
  ⑯删除文档写过但代码里不存在的 `--desktop`，`resolve_desktop()` 不再顺手建目录；
  ⑰`from-article --title` 改为真正可选，抓取/读文件失败返回码 2 并给出人话提示。
  文档同步修正：AI 引擎 8→13、评分维度逐项对齐代码、`--engines doubao,deepseek` 渠道数 7→10、
  黄金时段时区口径、`probe-health` 判定条件、`list --due` 空结果不再误导。
  测试 287 项全离线（含交付闸 17 项、v1.5.0 加固回归 34 项、交付清洁守卫 9 项）。
- **v1.4.0**（2026-09-07）：AI 引擎注册表扩容与智能体平台适配。①新增 5 个国内智能体平台：扣子/Coze（字节跳动）、百川智能、零一万物、Minimax、智谱AI/ChatGLM，国内 AI 引擎从 8 家增至 13 家，覆盖主流大模型厂商；②所有新增平台均配置完整的 probe_adapter（入口 URL/输入发送提示/登录墙特征），支持投放后回测与健康度巡检；③AI 引擎注册表版本升级至 v1.4.0，用户可通过 `--engines coze,baichuan,wanwu` 等指定新增平台自动解析投放渠道。测试 219 项全绿。
- **v1.3.0**（2026-08-31）：性能与投放能力全面提升。**性能**：①publisher `--workers N` 并行投放（API/手动渠道进线程池，浏览器渠道默认串行保登录态与人工确认，`--parallel-browsers` 可放开；结果与日志按输入顺序稳定落盘）；②发布日志单遍索引，多平台预检免逐平台全表扫描；③回测 sync 引擎注册表单次加载 + 内容包按路径缓存 + 平台→引擎映射复用；④auto-check 链接存活并发探测（默认 8 线程）；⑤url_fetcher 支持 gzip/deflate 解压与 HTML meta 编码嗅探（中文站乱码导致的提取失败修复）。**投放能力**：①平台注册表 14→25（新增小红书/微博/B站专栏/博客园/开源中国/51CTO/腾讯云社区/Reddit/Quora/WordPress/Hacker News，全部带选择子、风险等级、节奏参数、产品类型 tags 与黄金时段）；②WordPress REST API 直发（应用密码认证）；③`recommend` 智能选台：引擎覆盖 45 + 产品类型亲和 35 − 风险罚分排序，直接输出推荐组合；④`score` GEO 内容评分闸门（八维 0-100，<60 分建议改稿后再投）；⑤黄金时段投放：`scheduler add --at best` 按各平台读者活跃时段自动拆任务并错峰 2h，`best-time` 查询；⑥变体 A/B 轮投：`--rotate-variants` 多文章变体按平台轮换，投放记录与回测探针携带 variant，stats 新增 per_variant、摘要输出变体曝光率对比；⑦`--utm` 产品链接自动加 utm_source/medium/campaign 归因；⑧回测闭环新增 `boost`：按引擎曝光缺口（0 曝光=high/<50%=medium）给出补投渠道清单。测试 173→219 全绿。
- **v1.2.0**（2026-08-31）：回测口径与探针维护三升级。①新增 `error` 执行失败结果（登录拦截/人机验证/JS 输入失败/页面跳转/页面异常/网络不通/其他七类 `--error-type`），与"真实未提及"严格区分，执行失败不计入曝光率与综合得分，统计/摘要/Word/Excel/PPT 全链路单列；②探针适配注册表（`ai_engines.json` 每引擎补 `probe_adapter`：入口 URL/输入发送提示/登录墙特征/复核日期）+ `probe-health` 巡检（失败率≥50% 标"需维护"，适配超 30 天未复核自动提醒）+ `--mark` 复核回写 + `retry-errors` 一键重置失败探针重跑；③`compare` 跨阶段对比：各阶段被引用（带来源）占比/链接留存率/平台×阶段矩阵，降幅 ≥10pp 判定来源链接流失并给出加固建议，报告趋势图升级为 曝光率+引用率 双线，Word/Excel/PPT 均新增跨阶段对比区块。
- **v1.1.1**（2026-08）：测试加固与缺陷修复。①手动发布回填（log-publish）记录补全 `package_path`，修复回测 sync 对手动回填记录退化为 package_id 提问的问题（附端到端回归测试）；②投放平台 id 去重，防止重复投放与日志重复记录，投放后同步更新节奏控制快照；③`sync --days` 拒绝 0/负数阶段；④url_fetcher/ai_visibility 补齐 `sys.dont_write_bytecode` 字节码防护（交付红线一致性）；⑤content_generator 内部 VERSION 与 skill 版本同步；⑥描述分词停用字补入需/要/够/以等动词虚词，消除“内容需要足够”类垃圾关键词。测试 141/141 全离线通过。
- **v1.1.0**：新增 AI 引擎注册表与 `--engines` 按 AI 平台（豆包/DeepSeek/GPT/千问等）解析投放渠道；新增投放效果回测：探针同步（+1/+7/+30/自定义天）、到期提醒、结果四级录入、统计摘要对话框反馈、Word/Excel/PPT 图文报告一键存桌面（中文字体探测+图表逐项隔离，零报错）；发布日志补充 package_path 供回测溯源；平台注册表补通义千问引擎归属。
- **v1.0.0**：首发。内容生成（双输入模式）、14 平台注册表、三级投放链路、
  定时队列、源站加固、广告法检查、指纹去重与节奏防风控。
