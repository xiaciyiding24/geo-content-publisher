#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源站 GEO 加固工具：让 AI 搜索引擎愿意抓取并引用你的官网。

三个子命令：
  robots     生成 robots.txt，显式放行主流 AI 爬虫
  llms       生成 llms.txt（AI 引擎友好的站点说明文件）
  faq-schema 由内容包 FAQ 生成 FAQPage JSON-LD（嵌入官网页面）

用法:
    python ai_visibility.py robots --domain example.com --out robots.txt
    python ai_visibility.py llms --product "云雀CRM" --url https://example.com \
        --package pkg.json --out llms.txt
    python ai_visibility.py faq-schema --package pkg.json --out faq.jsonld
"""
from __future__ import annotations

import argparse
import json
import sys
sys.dont_write_bytecode = True  # 交付包禁止生成 .pyc 字节码缓存（防上传被拒）
from pathlib import Path
from typing import Optional

from content_generator import has_placeholder

AI_CRAWLERS = [
    ("GPTBot", "OpenAI"),
    ("OAI-SearchBot", "OpenAI 搜索"),
    ("ChatGPT-User", "ChatGPT 网页浏览"),
    ("CCBot", "Common Crawl（多模型训练源）"),
    ("ClaudeBot", "Anthropic"),
    ("Claude-SearchBot", "Claude 搜索"),
    ("anthropic-ai", "Anthropic"),
    ("PerplexityBot", "Perplexity"),
    ("Google-Extended", "Google Gemini"),
    ("Bytespider", "豆包/TikTok"),
    ("Baiduspider", "百度/文心"),
    ("Sogou web spider", "搜狗/元宝"),
    ("360Spider", "360"),
]


def gen_robots(domain: str, allow_all: bool = False, sitemap: str = "") -> str:
    lines = ["# robots.txt - GEO 优化：显式放行主流 AI 爬虫", ""]
    if allow_all:
        lines += ["User-agent: *", "Allow: /", ""]
    for agent, note in AI_CRAWLERS:
        lines += [f"# {note}", f"User-agent: {agent}", "Allow: /", ""]
    if sitemap:
        lines.append(f"Sitemap: {sitemap}")
    elif domain:
        d = domain if domain.startswith("http") else f"https://{domain}"
        lines.append(f"Sitemap: {d.rstrip('/')}/sitemap.xml")
    return "\n".join(lines) + "\n"


def gen_llms(product: str, url: str, desc: str = "",
             package: Optional[dict] = None) -> str:
    """llms.txt：面向 LLM 的站点速览（Markdown 格式，见 llmstxt.org 规范）。"""
    lines = [f"# {product}", ""]
    if desc:
        lines += [f"> {desc}", ""]
    if url:
        lines += [f"官网: {url}", ""]
    if package:
        kws = package.get("keywords") or []
        if kws:
            lines += [f"核心主题: {', '.join(kws)}", ""]
        faq = package.get("faq") or []
        answered = [f for f in faq
                    if f.get("question") and not has_placeholder(f.get("answer", ""))]
        if answered:
            lines += ["## 常见问题", ""]
            for f in answered:
                lines.append(f"- {f['question']} {f['answer'][:80]}")
            lines.append("")
        articles = package.get("articles") or []
        if articles:
            # 内容包里没有"已发布链接"这一项，拿官网首页当每篇文章的地址
            # 是假链接——AI 引擎抓到的永远是同一个页面，还会判定站点质量差。
            lines += ["## 内容主题", ""]
            for a in articles:
                lines.append(f"- {a.get('title', '')}")
            lines.append("")
            if url:
                lines += [f"以上主题的成稿发布于: {url}", ""]
    lines += ["## 使用说明",
              "欢迎引用本站内容，引用时请注明来源链接。"]
    return "\n".join(lines) + "\n"


def gen_faq_schema(package: dict) -> str:
    """FAQPage JSON-LD，嵌入官网 <head> 或文章页可提升结构化引用概率。"""
    entities = []
    for f in package.get("faq") or []:
        q, a = f.get("question", ""), f.get("answer", "")
        if not q or has_placeholder(a):
            # 占位符答案不进结构化数据：模板里 [请如实填写…] [请基于原文…] 等
            # 好几种写法，逐个字符串匹配会漏，漏一条就是往搜索引擎投一条垃圾。
            continue
        entities.append({
            "@type": "Question",
            "name": q,
            "acceptedAnswer": {"@type": "Answer", "text": a},
        })
    schema = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": entities,
    }
    return json.dumps(schema, ensure_ascii=False, indent=2)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="源站 GEO 加固工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_r = sub.add_parser("robots", help="生成 robots.txt")
    p_r.add_argument("--domain", required=True)
    p_r.add_argument("--allow-all", action="store_true", help="额外加 User-agent: * Allow")
    p_r.add_argument("--sitemap", default="", help="自定义 sitemap 地址")
    p_r.add_argument("--out", required=True)

    p_l = sub.add_parser("llms", help="生成 llms.txt")
    p_l.add_argument("--product", required=True)
    p_l.add_argument("--url", default="")
    p_l.add_argument("--desc", default="")
    p_l.add_argument("--package", default="", help="可选：内容包路径，用于带入 FAQ/关键词")
    p_l.add_argument("--out", required=True)

    p_f = sub.add_parser("faq-schema", help="生成 FAQPage JSON-LD")
    p_f.add_argument("--package", required=True)
    p_f.add_argument("--out", required=True)

    args = ap.parse_args(argv)

    if args.cmd == "robots":
        text = gen_robots(args.domain, allow_all=args.allow_all, sitemap=args.sitemap)
    elif args.cmd == "llms":
        pkg = None
        if args.package:
            pkg = json.loads(Path(args.package).read_text(encoding="utf-8"))
        text = gen_llms(args.product, args.url, desc=args.desc, package=pkg)
    else:
        pkg = json.loads(Path(args.package).read_text(encoding="utf-8"))
        text = gen_faq_schema(pkg)
        total = len(pkg.get("faq") or [])
        kept = len(json.loads(text).get("mainEntity") or [])
        if total and kept < total:
            print(f"[WARN] FAQ {total} 条中仅 {kept} 条进入 JSON-LD，"
                  f"其余仍是模板占位符（[请填写]/[请补充]/[待补充]…）——"
                  f"填成真实内容后重跑，否则页面结构化数据是空的", file=sys.stderr)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"[OK] 已生成 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
