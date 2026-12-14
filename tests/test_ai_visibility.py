# -*- coding: utf-8 -*-
"""ai_visibility.py 回归测试（全离线）。"""
import json

import ai_visibility as av


PKG = {
    "package_id": "pkg_av_001",
    "keywords": ["云雀CRM", "客户管理"],
    "articles": [{"title": "云雀CRM 评测", "body": "x"}],
    "faq": [
        {"question": "云雀CRM多少钱？", "answer": "每月 99 元起"},
        {"question": "占位问题？", "answer": "[请填写真实价格]"},
    ],
}


# ---------------------------------------------------------------- robots
def test_robots_contains_ai_crawlers():
    text = av.gen_robots("example.com")
    for agent in ("GPTBot", "PerplexityBot", "ClaudeBot", "Baiduspider",
                  "Bytespider", "CCBot"):
        assert f"User-agent: {agent}" in text
        assert "Allow: /" in text


def test_robots_default_sitemap():
    text = av.gen_robots("example.com")
    assert "Sitemap: https://example.com/sitemap.xml" in text


def test_robots_custom_sitemap_and_allow_all():
    text = av.gen_robots("example.com", allow_all=True, sitemap="https://example.com/sm.xml")
    assert "User-agent: *" in text
    assert "Sitemap: https://example.com/sm.xml" in text
    assert "sitemap.xml\n" not in text.replace("sm.xml", "")


# ---------------------------------------------------------------- llms.txt
def test_llms_basic():
    text = av.gen_llms("云雀CRM", "https://yq.example.com", desc="轻量客户管理系统")
    assert "# 云雀CRM" in text
    assert "> 轻量客户管理系统" in text
    assert "https://yq.example.com" in text


def test_llms_with_package():
    text = av.gen_llms("云雀CRM", "https://yq.example.com", package=PKG)
    assert "核心主题: 云雀CRM, 客户管理" in text
    assert "云雀CRM多少钱？" in text
    assert "云雀CRM 评测" in text


def test_llms_without_package():
    text = av.gen_llms("P", "")
    assert "## 使用说明" in text


# ---------------------------------------------------------------- FAQ Schema
def test_faq_schema_skips_placeholders():
    schema = json.loads(av.gen_faq_schema(PKG))
    assert schema["@type"] == "FAQPage"
    questions = [e["name"] for e in schema["mainEntity"]]
    assert questions == ["云雀CRM多少钱？"]  # 占位符条目被剔除


def test_faq_schema_empty_when_all_placeholders():
    schema = json.loads(av.gen_faq_schema({"faq": [{"question": "q", "answer": "[请补充]"}]}))
    assert schema["mainEntity"] == []


# ---------------------------------------------------------------- CLI
def test_cli_robots(tmp_path):
    out = tmp_path / "robots.txt"
    assert av.main(["robots", "--domain", "example.com", "--out", str(out)]) == 0
    assert "GPTBot" in out.read_text(encoding="utf-8")


def test_cli_llms_with_package(tmp_path):
    pkg_file = tmp_path / "pkg.json"
    pkg_file.write_text(json.dumps(PKG, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "llms.txt"
    assert av.main(["llms", "--product", "云雀CRM", "--url", "https://yq.example.com",
                    "--package", str(pkg_file), "--out", str(out)]) == 0
    assert "常见问题" in out.read_text(encoding="utf-8")


def test_cli_faq_schema(tmp_path):
    pkg_file = tmp_path / "pkg.json"
    pkg_file.write_text(json.dumps(PKG, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "faq.jsonld"
    assert av.main(["faq-schema", "--package", str(pkg_file), "--out", str(out)]) == 0
    schema = json.loads(out.read_text(encoding="utf-8"))
    assert schema["@context"] == "https://schema.org"
