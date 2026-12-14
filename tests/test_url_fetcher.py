# -*- coding: utf-8 -*-
"""url_fetcher.py 回归测试（离线，使用构造 HTML）。"""
import url_fetcher as uf

SAMPLE_HTML = """
<html><head>
<title>页面标题 - 站点名</title>
<meta name="description" content="这是 meta 描述">
<meta property="og:title" content="OG 标题">
</head><body>
<h1>大标题</h1>
<h2>小节标题</h2>
<p>这是一个足够长的段落，用来测试正文提取功能是否正常工作。</p>
<p>短段落会被过滤</p>
<script>var noise = "不应出现";</script>
<style>.x { color: red; }</style>
<p>第二个有效段落，包含&nbsp;实体与多空白    字符的清洗测试内容。</p>
</body></html>
"""


def test_extract_title_prefers_og():
    r = uf.extract_article(SAMPLE_HTML)
    assert r["title"] == "OG 标题"


def test_extract_meta_description():
    r = uf.extract_article(SAMPLE_HTML)
    assert r["description"] == "这是 meta 描述"


def test_extract_paragraphs_skip_noise():
    r = uf.extract_article(SAMPLE_HTML)
    body = r["body"]
    assert "足够长的段落" in body
    assert "第二个有效段落" in body
    assert "noise" not in body
    assert "color" not in body
    assert r["paragraph_count"] == 2


def test_extract_short_paragraph_filtered():
    r = uf.extract_article(SAMPLE_HTML)
    assert "短段落会被过滤" not in r["body"]


def test_extract_headings():
    r = uf.extract_article(SAMPLE_HTML)
    levels = [(h["level"], h["text"]) for h in r["headings"]]
    assert ("h1", "大标题") in levels
    assert ("h2", "小节标题") in levels


def test_nested_skip_tags_depth():
    html = "<html><body><script><style>x</style></script><p>" + "正文内容" * 10 + "</p></body></html>"
    r = uf.extract_article(html)
    assert "正文内容" in r["body"]


def test_fallback_to_title_when_no_og():
    html = "<html><head><title>仅页面标题</title></head><body><p>" + "正文" * 20 + "</p></body></html>"
    r = uf.extract_article(html)
    assert r["title"] == "仅页面标题"


def test_empty_html():
    r = uf.extract_article("")
    assert r["title"] == "" and r["paragraph_count"] == 0
