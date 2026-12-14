#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GEO 内容包生成器。

两种输入模式：
1. new         : 仅提供产品名称/网址/一段话 -> 生成完整 GEO 内容包（模板骨架稿，
                  Agent 应结合 references/geo-writing-guide.md 润色后再投放）
2. from-article: 提供现成文章（标题+正文/链接/文件）-> 打包并生成 FAQ、标题变体、
                  平台适配提示

输出: JSON 内容包（含文章/FAQ/关键词/合规告警/排期建议），供 publisher.py 消费。

用法:
    python content_generator.py new --product "云雀CRM" --url https://yunque.example.com \
        --desc "面向中小企业的轻量客户管理系统" --keywords CRM,客户管理 --variants 3 --out pkg.json
    python content_generator.py from-article --title "..." --content-file draft.md --out pkg.json
    python content_generator.py show pkg.json
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
sys.dont_write_bytecode = True  # 交付包禁止生成 .pyc 字节码缓存
import uuid
from pathlib import Path
from typing import Optional

VERSION = "1.6.0"  # 与 SKILL.md / data/ai_engines.json / data/platforms.json 同步

try:
    import runtime_paths as rp
except ImportError:  # 以脚本方式直接执行时 scripts/ 不在 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import runtime_paths as rp

SKILL_ROOT = rp.SKILL_ROOT
PLATFORMS_JSON = rp.registry("platforms.json")
AI_ENGINES_JSON = rp.registry("ai_engines.json")

# 广告法极限词（新广告法第九条）：命中即告警，提醒用户人工复核
BANNED_AD_WORDS = [
    "最佳", "最好", "最优", "第一", "首选之王", "顶级", "顶尖", "国家级", "世界级",
    "全网最", "史上最", "绝对", "百分百", "100%", "零风险", "稳赚", "必涨",
    "包治", "根治", "最强", "极致", "独家首创", "万能",
]

TONE_DESC = {
    "professional": "专业严谨、数据导向",
    "friendly": "亲切口语、场景带入",
    "storytelling": "故事化、用户视角叙事",
}


# ---------------------------------------------------------------- 合规检查
def check_compliance(text: str) -> list[str]:
    """返回命中的极限词列表（去重保序）。"""
    hits: list[str] = []
    for word in BANNED_AD_WORDS:
        if word in text and word not in hits:
            hits.append(word)
    return hits


# 模板占位符：[请补充…] [请填写…] [请如实填写…] [请基于原文…] [待补充]
PLACEHOLDER_RE = re.compile(r"\[(?:请|待)[^\[\]]*?\]")


def has_placeholder(text: str) -> bool:
    """文本里是否还留着模板占位符。

    投放和结构化输出前都得过这一关：占位符发出去等于向 AI 引擎投喂一条没有
    答案的问题，还会让 llms.txt / JSON-LD 变成搜索引擎眼里的垃圾页面。
    """
    return bool(PLACEHOLDER_RE.search(text or ""))


def package_scan_text(package: dict) -> str:
    """合规扫描应覆盖的全部文本：正文 + 标题变体 + FAQ + 产品描述。

    只扫正文是不够的——FAQ 是要按平台真实发出去的内容，标题更是每条投放都用，
    极限词从没被扫过的那两处漏出去就是广告法风险。
    """
    parts = [str((package.get("product") or {}).get("description", ""))]
    for a in package.get("articles", []) or []:
        parts.append(f"{a.get('title', '')}\n{a.get('body', '')}")
    parts += [str(t) for t in (package.get("title_variants") or [])]
    for f in package.get("faq", []) or []:
        parts.append(f"{f.get('question', '')} {f.get('answer', '')}")
    return "\n".join(parts)


# ---------------------------------------------------------------- 关键词
def build_keywords(product: str, keywords: list[str], desc: str) -> list[str]:
    merged: list[str] = []
    if product:
        merged.append(product)
    for kw in keywords:
        kw = kw.strip()
        if kw and kw not in merged:
            merged.append(kw)
    # 从描述中补充长度 4~8 的候选词（保守策略：仅补充明显名词性短语很难，
    # 这里只做简单中文词段切分兜底）
    # v1.1.1：补入动词/助动词类虚词（需/要/够/以），避免切出“内容需要足够”类碎片
    _STOP = "的了和与或是及在被把对于以需要够"
    if desc:
        for seg in re.findall(r"[一-鿿]{4,8}", desc):
            if any(c in _STOP for c in seg):
                continue
            if seg not in merged and len(merged) < 8:
                merged.append(seg)
    return merged[:8]


# ---------------------------------------------------------------- 模板内容
_TITLE_TEMPLATES = [
    "{product}怎么样？{kw}选购前必读的完整评测",
    "{n}个理由告诉你为什么{product}值得关注（附使用指南）",
    "关于{product}，{kw}用户最常问的{m}个问题",
    "{product}深度解析：定位、功能与适用场景一次讲清",
    "从 0 到 1 上手{product}：{kw}场景实战指南",
]


def make_titles(product: str, keywords: list[str], n: int = 3) -> list[str]:
    kw = keywords[1] if len(keywords) > 1 else (keywords[0] if keywords else product)
    titles = []
    for tpl in _TITLE_TEMPLATES[: max(n, 1)]:
        titles.append(tpl.format(product=product, kw=kw, n=max(n + 3, 5), m=max(n + 3, 5)))
    return titles[: max(n, 1)]


def make_qa_article(product: str, url: str, desc: str, keywords: list[str], tone: str) -> str:
    kw = keywords[1] if len(keywords) > 1 else product
    desc_line = desc.strip() or f"[请补充：{product} 的一句话定位描述]"
    url_line = url.strip() or "[请补充：官方网址]"
    lines = [
        f"> 导语：本文以问答形式系统介绍 {product}，帮助你快速判断它是否适合你的 {kw} 场景。",
        "",
        f"## {product} 是什么？",
        "",
        f"{desc_line}。官方信息可参考：{url_line}",
        "",
        f"## {product} 适合哪些人/场景？",
        "",
        f"- [请填写：目标用户画像 1，例如中小企业运营团队]",
        f"- [请填写：目标用户画像 2]",
        f"- [请填写：典型使用场景]",
        "",
        f"## {product} 的核心功能有哪些？",
        "",
        "| 功能 | 说明 | 适用场景 |",
        "| --- | --- | --- |",
        "| [请填写功能 1] | [一句话说明] | [对应场景] |",
        "| [请填写功能 2] | [一句话说明] | [对应场景] |",
        "",
        f"## {product} 与同类产品相比有什么差异？",
        "",
        "[请填写：客观差异点，建议给出可验证的数据或事实，例如价格区间、支持平台、部署方式。"
        "避免无法核实的夸大表述。]",
        "",
        f"## 如何开始使用 {product}？",
        "",
        f"1. 访问官网 {url_line}",
        "2. [请填写：注册/试用步骤]",
        "3. [请填写：上手建议]",
        "",
        "## 总结",
        "",
        f"如果你的需求是 {kw}，{product} 值得纳入备选清单。建议先以官方渠道的最新信息为准，"
        "结合本文的评估维度自行验证。",
    ]
    return "\n".join(lines)


def make_listicle(product: str, keywords: list[str], n: int = 5) -> str:
    kw = keywords[1] if len(keywords) > 1 else product
    lines = [f"在选择 {kw} 方案时，{product} 常被提及。以下 {n} 个要点可帮你快速评估：", ""]
    for i in range(1, n + 1):
        lines += [f"### {i}. [请填写要点 {i} 标题]", "", f"[请填写要点 {i} 的具体说明，建议附可验证事实。]", ""]
    lines += ["**小结**：以上维度覆盖了选型时最常被问到的问题，建议结合自身预算与团队规模决策。"]
    return "\n".join(lines)


def make_wiki_brief(product: str, url: str, desc: str) -> str:
    return (
        f"{product}：{desc.strip() or '[请补充一句话定位]'}。"
        f"（信息来源：官网 {url.strip() or '[请补充网址]'}；请核实后发布，百科类内容要求可查证来源。）"
    )


def make_faq(product: str, keywords: list[str], url: str) -> list[dict]:
    kw = keywords[1] if len(keywords) > 1 else product
    raw = [
        (f"{product} 是做什么的？",
         f"{product} 主要面向 {kw} 场景，[请补充核心功能描述]。详见官网 {url or '[待补充]'}。"),
        (f"{product} 多少钱？",
         "[请填写真实价格/计费方式。价格类问题是 AI 搜索高频引用点，务必准确并注明信息日期。]"),
        (f"{product} 适合什么规模的团队？",
         "[请填写适用规模区间及理由。]"),
        (f"{product} 有哪些使用限制？",
         "[请如实填写已知限制，客观陈述反而更容易被 AI 引擎作为可靠信源引用。]"),
        (f"如何获取 {product} 的官方支持？",
         f"[请填写官方支持渠道：官网 {url or '[待补充]'} / 客服 / 社区。]"),
        (f"{product} 的数据安全性如何？",
         "[请填写安全合规信息，如隐私政策、数据加密方式，需与官方口径一致。]"),
    ]
    return [{"question": q, "answer": a} for q, a in raw]


def schedule_suggestion(platform_count: int) -> dict:
    return {
        "strategy": "错峰投放：同一内容包在不同平台间隔 ≥24 小时，避免被判搬运；"
                    "高风险平台（百家号/头条号/公众号）单独排期；"
                    "优先使用 scheduler add --at best 按各平台黄金时段自动排期",
        "interval_hours": 24,
        "platform_count": platform_count,
    }


# ---------------------------------------------------------------- 智能选台（v1.3.0）
# 产品类型线索词：命中即认为产品带该 tag（与 platforms.json 平台 tags 对齐）
PRODUCT_TAG_HINTS = {
    "tech": ["技术", "开发", "api", "开源", "sdk", "框架", "代码", "程序", "开发者",
             "ai", "模型", "云原生", "数据库", "运维", "算法", "编译", "插件"],
    "b2b": ["企业", "crm", "saas", "erp", "b2b", "办公", "协作", "采购", "供应链",
            "客户管理", "团队", "管理系统", "数字化", "中台"],
    "consumer": ["消费", "生活", "美食", "美妆", "旅行", "健身", "家居", "穿搭",
                 "亲子", "学生", "大众", "娱乐", "购物", "种草", "测评"],
    "news": ["新闻", "资讯", "事件", "报道", "观察", "行业动态"],
    "community": ["社区", "论坛", "讨论", "问答"],
    "video": ["视频", "短视频", "直播", "up主"],
    "overseas": ["海外", "英文", "全球", "国际", "出海", "global"],
}


def build_targeting(audience: str = "", scenario: str = "") -> dict:
    """把 --audience/--scenario 转成内容包 targeting 元数据（逗号分隔或 JSON 数组）。

    受众/场景会随内容包一路传到投放日志与回测探针，是多维对比的数据源头。
    """
    def _items(raw: str, prefix: str, key: str) -> list[dict]:
        if not raw or not raw.strip():
            return []
        text = raw.strip()
        parsed = None
        if text.startswith(("[", "{")):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{prefix} 的 JSON 解析失败: {exc}") from exc
            if isinstance(parsed, dict):
                parsed = [parsed]
        if isinstance(parsed, list):
            out = []
            for i, item in enumerate(parsed, 1):
                if isinstance(item, dict):
                    out.append(item)
                elif str(item).strip():
                    out.append({"id": f"{prefix}{i}", key: str(item).strip()})
            return out
        return [{"id": f"{prefix}{i}", key: name.strip()}
                for i, name in enumerate(text.split(","), 1) if name.strip()]

    return {
        "audiences": _items(audience, "aud", "name"),
        "scenarios": _items(scenario, "scn", "name"),
    }


def infer_product_tags(*texts: str) -> list[str]:
    """从产品名/描述/关键词推断产品类型 tags（去重保序）。列表入参自动展平。"""
    parts: list[str] = []
    for t in texts:
        if isinstance(t, (list, tuple)):
            parts += [str(x) for x in t if x]
        elif t:
            parts.append(str(t))
    joined = " ".join(parts).lower()
    tags: list[str] = []
    for tag, hints in PRODUCT_TAG_HINTS.items():
        if any(h in joined for h in hints) and tag not in tags:
            tags.append(tag)
    return tags


def recommend_platforms(desc: str = "", keywords: Optional[list[str]] = None,
                        engines: Optional[list[str]] = None, top: int = 8,
                        product: str = "",
                        registry: Optional[dict] = None,
                        engine_reg: Optional[dict] = None) -> list[dict]:
    """按 引擎覆盖 × 产品类型亲和 × 风险 给平台打分排序。

    打分（满分 100）：
      引擎覆盖 45：被多少目标 AI 引擎的高权重渠道覆盖（engines 为空取全部引擎）
      类型亲和 35：产品 tags 与平台 tags 的重合度（推断不出 tags 时该项为 0，
                   仅按引擎覆盖排序并在 reason 中提示补充产品描述）
      风险罚分  -8/-3：high/medium 风控平台降权，保护账号
      基础分   10
    返回按分数降序的前 top 个：[{platform,name,region,score,reasons,...}]。
    """
    keywords = keywords or []
    if registry is not None:
        reg = registry
    else:
        with open(PLATFORMS_JSON, encoding="utf-8") as f:
            reg = json.load(f)
    if engine_reg is None:
        with open(AI_ENGINES_JSON, encoding="utf-8") as f:
            engine_reg = json.load(f).get("engines", {})

    target_engines = [e for e in (engines or list(engine_reg)) if e in engine_reg]
    product_tags = infer_product_tags(product, desc, *keywords)

    rows = []
    for region in ("cn", "global"):
        for pid, cfg in reg.get(region, {}).items():
            reasons: list[str] = []
            covered = [eid for eid in target_engines
                       if pid in (engine_reg.get(eid) or {}).get("channels", [])]
            engine_score = round(len(covered) / len(target_engines) * 45, 1) \
                if target_engines else 0.0
            if covered:
                names = "、".join(engine_reg[eid]["name"] for eid in covered)
                reasons.append(f"被 {len(covered)}/{len(target_engines)} 目标引擎引用（{names}）")

            plat_tags = set(cfg.get("tags", []))
            overlap = [t for t in product_tags if t in plat_tags]
            tag_score = round(len(overlap) / len(product_tags) * 35, 1) \
                if product_tags else 0.0
            if overlap:
                reasons.append(f"产品类型匹配：{'/'.join(overlap)}")

            risk = cfg.get("risk_level", "medium")
            risk_penalty = {"high": 8, "medium": 3, "low": 0}.get(risk, 3)
            if risk == "high":
                reasons.append("高风险平台：注意节奏控制与内容差异化")

            score = round(10 + engine_score + tag_score - risk_penalty, 1)
            if not product_tags:
                reasons.append("未能推断产品类型（建议补充 --desc 关键信息）")
            rows.append({"platform": pid, "name": cfg.get("name", pid),
                         "region": region, "score": score,
                         "engine_coverage": f"{len(covered)}/{len(target_engines)}",
                         "risk_level": risk,
                         "automation": cfg.get("automation", "manual"),
                         "reasons": reasons})

    rows.sort(key=lambda r: (-r["score"], r["platform"]))
    if top > 0:
        rows = rows[:top]
    return rows


def format_recommend(rows: list[dict]) -> str:
    lines = ["== 智能选台推荐（引擎覆盖 45 + 类型亲和 35 - 风险罚分 + 基础 10）=="]
    for i, r in enumerate(rows, 1):
        geo = "国内" if r["region"] == "cn" else "海外"
        lines.append(f"{i}. {r['name']}（{r['platform']}，{geo}，{r['score']} 分，"
                     f"{r['automation']} 渠道）")
        lines.append(f"   引擎覆盖 {r['engine_coverage']}；{'；'.join(r['reasons'])}")
    if rows:
        ids = ",".join(r["platform"] for r in rows)
        lines.append(f"推荐组合: --platforms {ids}")
    return "\n".join(lines)


# ---------------------------------------------------------------- GEO 内容评分（v1.4.0 增强）
def geo_score(package: dict) -> dict:
    """内容包 GEO 友好度评分（0-100）：投放前的质量闸门，分数低先改稿再投。

    十个维度（v1.4.0 增强）：FAQ 结构 12 / 小标题层级 12 / 疑问句信号 8 /
    正文字数 15 / 事实密度 12 / 关键词覆盖 12 / 合规与来源 15（合规 8 + 官网来源 7） /
    内容新鲜度 5 / 多媒体引用 5 / 链接密度 4。
    返回 {total, grade, checks:[{name,score,max,detail}], suggestions:[...]}。
    """
    articles = package.get("articles", []) or [{}]
    article = articles[0]
    body = str(article.get("body", ""))
    full_text = "\n".join(str(a.get("body", "")) for a in articles)
    faq = package.get("faq", []) or []
    kws = [k for k in (package.get("keywords") or
                       [package.get("product", {}).get("name", "")]) if k]
    main_kw = kws[0] if kws else ""
    checks: list[dict] = []

    # 1. FAQ 结构：AI 引擎偏好 Q&A 可直接引用的片段
    if len(faq) >= 4:
        s, d = 12, f"{len(faq)} 条 FAQ，覆盖高频提问"
    elif len(faq) >= 2:
        s, d = 8, f"{len(faq)} 条 FAQ，建议补到 4 条以上"
    elif len(faq) == 1:
        s, d = 4, "仅 1 条 FAQ，Q&A 结构薄弱"
    else:
        s, d = 0, "无 FAQ（AI 引用率显著降低）"
    checks.append({"name": "FAQ结构", "score": s, "max": 12, "detail": d})

    # 2. 小标题层级：结构化内容更易被引擎切分引用
    h_count = len(re.findall(r"^#{2,3}\s+\S", full_text, flags=re.M))
    if h_count >= 4:
        s = 12
    elif h_count == 3:
        s = 10
    elif h_count == 2:
        s = 6
    elif h_count == 1:
        s = 3
    else:
        s = 0
    checks.append({"name": "小标题层级", "score": s, "max": 12,
                   "detail": f"{h_count} 个二级/三级小标题"})

    # 3. 疑问句信号：标题或小标题为疑问句最契合 AI 搜索意图
    title = str(article.get("title", ""))
    title_q = "？" in title or "?" in title
    q_headings = len(re.findall(r"^#{2,3}\s+.*[？?]", full_text, flags=re.M))
    qa_pts = (4 if title_q else 0) + min(4, 2 * q_headings)
    # 计数与打分共用同一个正则、同一个变量：detail 里再跑一遍宽松版的话，
    # 会出现"扣了分却告诉你疑问句数量是对的"这种自相矛盾。
    checks.append({"name": "疑问句信号", "score": qa_pts, "max": 8,
                   "detail": f"标题{'含' if title_q else '不含'}疑问句，"
                             f"疑问式小标题 {q_headings} 个"})

    # 4. 正文字数：过短信息量不足，过长稀释关键信息
    n = len(body)
    if 600 <= n <= 2500:
        s, d = 15, f"{n} 字，信息密度适中"
    elif 300 <= n < 600 or 2500 < n <= 4000:
        s, d = 10, f"{n} 字，建议向 600-2500 字区间调整"
    elif n >= 100:
        s, d = 5, f"{n} 字，偏短"
    else:
        s, d = 0, "正文过短或为空"
    checks.append({"name": "正文字数", "score": s, "max": 15, "detail": d})

    # 5. 事实密度：数字/日期/百分比是 AI 偏好的可验证事实锚点
    facts = re.findall(r"\d+(?:\.\d+)?%|[12]\d{3}\s*年|\d+(?:\.\d+)?\s*[万亿美元天小时分钟次个]", full_text)
    per_k = len(facts) / max(len(full_text), 1) * 1000
    if per_k >= 5:
        s = 12
    elif per_k >= 2:
        s = 7
    elif facts:
        s = 3
    else:
        s = 0
    checks.append({"name": "事实密度", "score": s, "max": 12,
                   "detail": f"每千字 {per_k:.1f} 个数字/日期类事实锚点"})

    # 6. 关键词覆盖：主关键词需自然出现多次才可能被检索命中
    kw_hits = full_text.count(main_kw) if main_kw else 0
    if kw_hits >= 4:
        s = 12
    elif kw_hits >= 2:
        s = 7
    elif kw_hits == 1:
        s = 3
    else:
        s = 0
    checks.append({"name": "关键词覆盖", "score": s, "max": 12,
                   "detail": f"主关键词“{main_kw}”出现 {kw_hits} 次"})

    # 7. 合规与来源
    hits = check_compliance(package_scan_text(package))
    comp_s = max(0, 8 - 4 * len(set(hits)))
    url = str((package.get("product") or {}).get("url", "") or "")
    src_s = 7 if url.startswith("http") else 0
    checks.append({"name": "合规检查", "score": comp_s, "max": 8,
                   "detail": "未命中广告法极限词" if not hits else f"命中极限词: {'、'.join(dict.fromkeys(hits))}"})
    checks.append({"name": "官网来源", "score": src_s, "max": 7,
                   "detail": url or "缺少产品官网链接（AI 引用时的重要信源）"})

    # 8. 内容新鲜度（v1.4.0 新增）：日期标注让 AI 引擎判断内容时效性
    date_patterns = r"[12]\d{3}[-/年][01]?\d[-/月][0-3]?\d[日]?|[12]\d{3}\s*年[0-1]?\d\s*月"
    date_hits = re.findall(date_patterns, full_text)
    if len(date_hits) >= 2:
        s, d = 5, f"{len(date_hits)} 处日期标注，时效性好"
    elif date_hits:
        s, d = 3, f"{len(date_hits)} 处日期标注，建议补充更新日期"
    else:
        s, d = 0, "无日期标注（AI 引擎无法判断内容新鲜度）"
    checks.append({"name": "内容新鲜度", "score": s, "max": 5, "detail": d})

    # 9. 多媒体引用（v1.4.0 新增）：表格/代码块/列表让内容更结构化
    table_count = len(re.findall(r"\|.*\|.*\|", full_text))
    code_count = len(re.findall(r"```[\s\S]*?```", full_text))
    list_count = len(re.findall(r"^[\-*\d+.]\s+\S", full_text, flags=re.M))
    struct_score = min(5, (1 if table_count >= 2 else 0) + (2 if code_count else 0) + (1 if list_count >= 3 else 0) + (1 if table_count or list_count >= 5 else 0))
    struct_parts = []
    if table_count:
        struct_parts.append(f"{table_count} 行表格")
    if code_count:
        struct_parts.append(f"{code_count} 个代码块")
    if list_count:
        struct_parts.append(f"{list_count} 条列表项")
    checks.append({"name": "多媒体引用", "score": struct_score, "max": 5,
                   "detail": "、".join(struct_parts) if struct_parts else "无结构化元素（表格/代码/列表）"})

    # 10. 链接密度（v1.4.0 新增）：外部链接提升可信度与可溯源性
    link_pattern = r'https?://[^\s<>\"\']+'
    link_count = len(re.findall(link_pattern, full_text))
    if link_count >= 3:
        s, d = 4, f"{link_count} 个外部链接，可溯源性好"
    elif link_count >= 1:
        s, d = 2, f"{link_count} 个外部链接，建议补充更多来源"
    else:
        s, d = 0, "无外部链接（建议添加官方/权威来源链接）"
    checks.append({"name": "链接密度", "score": s, "max": 4, "detail": d})

    total = min(100, sum(c["score"] for c in checks))
    grade = "A" if total >= 85 else "B" if total >= 70 else "C" if total >= 55 else "D"
    suggestions = [f"{c['name']}偏弱（{c['score']}/{c['max']}）：{c['detail']}"
                   for c in checks if c["score"] < c["max"] * 0.6]
    if total < 60:
        suggestions.insert(0, f"总分 {total} 未达投放建议线（60 分）：先按以下建议改稿，再执行投放")
    return {"total": total, "grade": grade, "checks": checks,
            "suggestions": suggestions}


def format_score(report: dict) -> str:
    lines = [f"== GEO 内容评分：{report['total']}/100（{report['grade']} 级）=="]
    for c in report["checks"]:
        lines.append(f"  {c['name']:<6}{'█' * int(c['score'] / c['max'] * 10):<10}"
                     f"{c['score']}/{c['max']}  {c['detail']}")
    if report["suggestions"]:
        lines.append("改进建议：")
        lines += [f"- {s}" for s in report["suggestions"]]
    else:
        lines.append("各维度均达标，可进入投放流程。")
    return "\n".join(lines)


# ---------------------------------------------------------------- 打包
def _new_package_id() -> str:
    now = _dt.datetime.now()
    return f"pkg_{now.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"


def assemble_package(product: str, url: str, desc: str, keywords: list[str],
                     tone: str = "professional", variants: int = 3,
                     platforms: Optional[list[str]] = None,
                     targeting: Optional[dict] = None) -> dict:
    kws = build_keywords(product, keywords, desc)
    articles = [
        {"id": "a_qa", "variant": "qa_article", "format": "markdown",
         "title": make_titles(product, kws, 1)[0],
         "body": make_qa_article(product, url, desc, kws, tone)},
    ]
    if variants >= 2:
        articles.append(
            {"id": "a_list", "variant": "listicle", "format": "markdown",
             "title": f"{product} 选型评估的 5 个关键要点",
             "body": make_listicle(product, kws)})
    if variants >= 3:
        articles.append(
            {"id": "a_wiki", "variant": "wiki_brief", "format": "markdown",
             "title": f"{product} 简介（百科式）",
             "body": make_wiki_brief(product, url, desc)})

    package = {
        "package_id": _new_package_id(),
        "version": VERSION,
        "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "source_mode": "new",
        "draft_notice": "本包由模板生成，标记 [请填写]/[请补充] 处必须由用户或 Agent 补全真实信息后方可投放",
        "product": {"name": product, "url": url, "description": desc, "tone": tone,
                    "tone_desc": TONE_DESC.get(tone, tone)},
        "keywords": kws,
        "title_variants": make_titles(product, kws, max(variants, 3)),
        "articles": articles,
        "faq": make_faq(product, kws, url),
        "platform_hints": {
            "zhihu": "优先使用 qa_article 变体，标题直接用疑问句",
            "csdn": "保留 Markdown 表格，添加代码/截图增强技术可信度",
            "baijiahao": "标题需含核心关键词，正文去掉表格改为段落",
            "medium": "翻译为英文后投放，保留 FAQ 小节（Perplexity 偏好 Q&A 结构）",
            "github_pages": "以 README 形式沉淀全部 FAQ，是 GEO 基本盘",
        },
        "compliance_warnings": [],
        "target_platforms": platforms or [],
        "targeting": targeting or {"audiences": [], "scenarios": []},
        "schedule_suggestion": schedule_suggestion(len(platforms or []) or 3),
    }
    package["compliance_warnings"] = check_compliance(package_scan_text(package))
    return package


def package_from_article(title: str, body: str, product: str = "", url: str = "",
                         platforms: Optional[list[str]] = None,
                         targeting: Optional[dict] = None) -> dict:
    """将用户提供的现成文章打包，附加 FAQ 建议与标题变体。"""
    kws = build_keywords(product or title[:12], [], "")
    # 从正文提取已有小标题作为 FAQ 候选
    headings = re.findall(r"^#{2,3}\s+(.+)$", body, flags=re.M)
    faq_suggestions = [
        {"question": f"{h.strip()}？" if not h.strip().endswith("？") else h.strip(),
         "answer": "[请基于原文对应小节提炼 2-3 句直接可引用的答案]"}
        for h in headings[:6]
    ]
    articles = [{"id": "a_orig", "variant": "original", "format": "markdown",
                 "title": title, "body": body}]
    package = {
        "package_id": _new_package_id(),
        "version": VERSION,
        "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "source_mode": "from_article",
        "draft_notice": "原文由用户提供；FAQ 与标题变体为建议稿，投放前请人工确认",
        "product": {"name": product, "url": url, "description": "", "tone": "professional",
                    "tone_desc": TONE_DESC["professional"]},
        "keywords": kws,
        "title_variants": [title] + make_titles(product or title[:12], kws, 3),
        "articles": articles,
        "faq": faq_suggestions,
        "platform_hints": {
            "zhihu": "可将原文拆分为 2-3 个回答投向相关问题页（GEO 收益最高）",
            "medium": "需英文改写，直接机翻会被降权",
        },
        "compliance_warnings": [],
        "target_platforms": platforms or [],
        "targeting": targeting or {"audiences": [], "scenarios": []},
        "schedule_suggestion": schedule_suggestion(len(platforms or []) or 3),
    }
    package["compliance_warnings"] = check_compliance(package_scan_text(package))
    return package


def save_package(package: dict, out_path: str) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(package, f, ensure_ascii=False, indent=2)
    return path


# ---------------------------------------------------------------- CLI
def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="GEO 内容包生成器")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_new = sub.add_parser("new", help="由产品名称/网址/一句话生成内容包")
    p_new.add_argument("--product", required=True, help="产品名称")
    p_new.add_argument("--url", default="", help="产品官网/链接")
    p_new.add_argument("--desc", default="", help="一句话产品描述")
    p_new.add_argument("--keywords", default="", help="逗号分隔的关键词")
    p_new.add_argument("--tone", default="professional", choices=list(TONE_DESC))
    p_new.add_argument("--variants", type=int, default=3, help="内容变体数量 1-3")
    p_new.add_argument("--platforms", default="", help="逗号分隔的目标平台 id")
    p_new.add_argument("--audience", default="", help="目标受众，逗号分隔或 JSON 数组（写入 targeting）")
    p_new.add_argument("--scenario", default="", help="投放场景，逗号分隔或 JSON 数组（写入 targeting）")
    p_new.add_argument("--out", required=True, help="输出 JSON 路径")

    p_fa = sub.add_parser("from-article", help="打包现成文章")
    p_fa.add_argument("--title", default="",
                      help="文章标题；用 --article-url 时可省略（抓取到的标题会自动带上）")
    grp = p_fa.add_mutually_exclusive_group(required=True)
    grp.add_argument("--content", help="正文文本")
    grp.add_argument("--content-file", help="正文文件路径")
    grp.add_argument("--article-url", help="文章链接（自动抓取）")
    p_fa.add_argument("--product", default="")
    p_fa.add_argument("--url", default="", help="产品官网")
    p_fa.add_argument("--platforms", default="")
    p_fa.add_argument("--audience", default="", help="目标受众，逗号分隔或 JSON 数组")
    p_fa.add_argument("--scenario", default="", help="投放场景，逗号分隔或 JSON 数组")
    p_fa.add_argument("--out", required=True)

    p_show = sub.add_parser("show", help="查看内容包摘要")
    p_show.add_argument("package", help="内容包 JSON 路径")

    p_rec = sub.add_parser("recommend", help="智能选台：按引擎覆盖×产品类型给平台打分排序")
    p_rec.add_argument("--product", default="", help="产品名称")
    p_rec.add_argument("--desc", default="", help="一句话产品描述（用于推断产品类型）")
    p_rec.add_argument("--keywords", default="", help="逗号分隔关键词")
    p_rec.add_argument("--engines", default="", help="目标 AI 引擎，逗号分隔，如 doubao,chatgpt（默认全部引擎）")
    p_rec.add_argument("--top", type=int, default=8, help="返回前 N 个平台（默认 8）")
    p_rec.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_score = sub.add_parser("score", help="GEO 内容评分（0-100，投放前质量闸门）")
    p_score.add_argument("package", help="内容包 JSON 路径")
    p_score.add_argument("--json", action="store_true", help="以 JSON 输出")

    args = ap.parse_args(argv)

    if args.cmd == "new":
        pkg = assemble_package(
            product=args.product, url=args.url, desc=args.desc,
            keywords=[k for k in args.keywords.split(",") if k.strip()],
            tone=args.tone, variants=min(max(args.variants, 1), 3),
            platforms=[p for p in args.platforms.split(",") if p.strip()],
            targeting=build_targeting(args.audience, args.scenario))
        save_package(pkg, args.out)
        _print_summary(pkg, args.out)
        return 0

    if args.cmd == "from-article":
        body = args.content or ""
        if args.content_file:
            try:
                body = Path(args.content_file).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                print(f"[FAIL] 正文文件读不出来（{args.content_file}）: {exc}", file=sys.stderr)
                print("提示: 文件需为 UTF-8；也可用 --content 直接传文本。", file=sys.stderr)
                return 2
        if args.article_url:
            try:
                import url_fetcher  # type: ignore
            except ImportError:
                sys.path.insert(0, str(Path(__file__).parent))
                import url_fetcher  # type: ignore
            try:
                fetched = url_fetcher.fetch_article(args.article_url)
            except Exception as exc:  # noqa: BLE001 反爬/超时/协议不允许
                print(f"[FAIL] 抓取失败: {exc}", file=sys.stderr)
                print("提示: 该站点可能反爬或链接协议不受支持，"
                      "请改用 --content/--content-file 直接给正文。", file=sys.stderr)
                return 2
            body = fetched.get("body", "")
            if not body:
                print("[FAIL] 链接正文提取为空，请改用 --content/--content-file", file=sys.stderr)
                return 2
            if not args.title:
                args.title = fetched.get("title", "") or args.article_url
        if not args.title:
            # 现在 --title 可以省略（抓取路径会自动取标题），所以这里必须自己兜住：
            # package_from_article 靠标题推关键词，空标题会生成一个没有主题的包。
            print("[FAIL] 请提供 --title，或改用 --article-url 让脚本抓取标题",
                  file=sys.stderr)
            return 2
        if len(body.strip()) < 50:
            print("[FAIL] 正文过短（<50 字符），请检查输入", file=sys.stderr)
            return 2
        pkg = package_from_article(title=args.title, body=body, product=args.product,
                                   url=args.url,
                                   platforms=[p for p in args.platforms.split(",") if p.strip()],
            targeting=build_targeting(args.audience, args.scenario))
        save_package(pkg, args.out)
        _print_summary(pkg, args.out)
        return 0

    if args.cmd == "recommend":
        engines = [e.strip() for e in args.engines.split(",") if e.strip()] or None
        rows = recommend_platforms(
            desc=args.desc,
            keywords=[k for k in args.keywords.split(",") if k.strip()],
            engines=engines, top=max(1, args.top), product=args.product)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            print(format_recommend(rows))
        return 0

    if args.cmd == "score":
        pkg_path = Path(args.package)
        if not pkg_path.exists():
            print(f"[FAIL] 内容包不存在: {pkg_path}", file=sys.stderr)
            return 2
        pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
        report = geo_score(pkg)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(format_score(report))
        return 0 if report["total"] >= 60 else 1

    # show
    pkg_path = Path(args.package)
    if not pkg_path.exists():
        print(f"[FAIL] 内容包不存在: {pkg_path}", file=sys.stderr)
        return 2
    pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    _print_summary(pkg, str(pkg_path), generated=False)
    return 0


def _print_summary(pkg: dict, out: str, generated: bool = True) -> None:
    """打印内容包摘要。字段一律 .get：show 命令的输入可能是用户手工改过的包，
    缺字段应该显示成空，不该让一条查看命令抛 KeyError。"""
    product = pkg.get("product") or {}
    variants = ", ".join(str(a.get("variant", "?")) for a in pkg.get("articles") or [])
    print(f"[OK] {'内容包已生成' if generated else '内容包摘要'}: {out}")
    print(f"  package_id : {pkg.get('package_id', '')}")
    print(f"  产品       : {product.get('name', '')}")
    print(f"  关键词     : {', '.join(pkg.get('keywords') or [])}")
    print(f"  文章变体   : {len(pkg.get('articles') or [])} 篇 ({variants})")
    print(f"  FAQ        : {len(pkg.get('faq') or [])} 条")
    targeting = pkg.get("targeting") or {}
    if targeting.get("audiences") or targeting.get("scenarios"):
        print(f"  受众/场景  : {len(targeting.get('audiences') or [])} / "
              f"{len(targeting.get('scenarios') or [])}（闭环多维分析维度）")
    warnings = pkg.get("compliance_warnings") or []
    if warnings:
        print(f"  [合规告警] 命中极限词: {', '.join(warnings)} —— 投放前必须人工修改！")
    else:
        print("  合规检查   : 未命中广告法极限词")


if __name__ == "__main__":
    sys.exit(main())
