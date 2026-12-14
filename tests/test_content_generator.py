# -*- coding: utf-8 -*-
"""content_generator.py 回归测试（全离线）。"""
import json

import pytest

import content_generator as cg


# ---------------------------------------------------------------- 合规检查
def test_compliance_clean_text():
    assert cg.check_compliance("这款产品广受好评，值得纳入备选清单") == []


def test_compliance_hits_banned_words():
    hits = cg.check_compliance("我们是行业第一，效果100%，零风险")
    assert "第一" in hits and "100%" in hits and "零风险" in hits


def test_compliance_dedup_keeps_order():
    hits = cg.check_compliance("最佳，还是最佳，同时顶级")
    assert hits == ["最佳", "顶级"]


# ---------------------------------------------------------------- 关键词
def test_build_keywords_product_first():
    kws = cg.build_keywords("云雀CRM", ["客户管理"], "")
    assert kws[0] == "云雀CRM" and "客户管理" in kws


def test_build_keywords_no_dup_and_cap():
    kws = cg.build_keywords("P", ["A", "A", "B"], "这是一段足够长的中文描述用于测试兜底分词")
    assert kws.count("A") == 1
    assert len(kws) <= 8


def test_build_keywords_extracts_from_desc():
    kws = cg.build_keywords("P", [], "面向中小企业的轻量客户管理系统")
    assert any(len(k) >= 4 for k in kws)


def test_build_keywords_filters_verb_fragments():
    """v1.1.1：描述分词过滤含需/要/够/以的动词碎片，不再产出“内容需要足够”类垃圾词。"""
    kws = cg.build_keywords("测试产品", ["冒烟"], "冒烟用描述内容需要足够长以便通过检查")
    assert all(k in ("测试产品", "冒烟") for k in kws)


# ---------------------------------------------------------------- 模板生成
def test_make_titles_count_and_product():
    titles = cg.make_titles("云雀CRM", ["云雀CRM", "客户管理"], 3)
    assert len(titles) == 3
    assert all("云雀CRM" in t for t in titles)


def test_make_titles_min_one():
    assert len(cg.make_titles("X", [], 0)) == 1


def test_make_qa_article_structure():
    body = cg.make_qa_article("云雀CRM", "https://yq.example.com", "轻量CRM",
                              ["云雀CRM", "客户管理"], "professional")
    assert "## 云雀CRM 是什么？" in body
    assert "https://yq.example.com" in body
    assert "[请填写" in body or "[请补充" in body  # 占位符必须存在，等待补全


def test_make_qa_article_placeholder_when_no_desc():
    body = cg.make_qa_article("X", "", "", ["X"], "friendly")
    assert "[请补充" in body


def test_make_listicle_points():
    body = cg.make_listicle("P", ["P", "选型"], 5)
    assert "### 5." in body and "小结" in body


def test_make_faq_six_pairs():
    faq = cg.make_faq("云雀CRM", ["云雀CRM"], "https://yq.example.com")
    assert len(faq) == 6
    assert all(f["question"] and f["answer"] for f in faq)


# ---------------------------------------------------------------- 内容包
def test_assemble_package_full():
    pkg = cg.assemble_package("云雀CRM", "https://yq.example.com", "轻量客户管理系统",
                              ["客户管理"], variants=3, platforms=["zhihu", "csdn"])
    assert pkg["package_id"].startswith("pkg_")
    assert pkg["source_mode"] == "new"
    assert len(pkg["articles"]) == 3
    variants = {a["variant"] for a in pkg["articles"]}
    assert variants == {"qa_article", "listicle", "wiki_brief"}
    assert pkg["target_platforms"] == ["zhihu", "csdn"]
    assert len(pkg["title_variants"]) >= 3
    assert pkg["schedule_suggestion"]["interval_hours"] == 24


def test_assemble_package_single_variant():
    pkg = cg.assemble_package("X", "", "", [], variants=1)
    assert len(pkg["articles"]) == 1


def test_assemble_package_compliance_warning():
    pkg = cg.assemble_package("全网最好的产品", "", "稳赚不赔", [])
    assert "最好" in "".join(pkg["compliance_warnings"]) or pkg["compliance_warnings"]


def test_save_and_load_package(tmp_path):
    pkg = cg.assemble_package("P", "", "", [])
    out = cg.save_package(pkg, str(tmp_path / "sub" / "pkg.json"))
    assert out.exists()
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["package_id"] == pkg["package_id"]


# ---------------------------------------------------------------- from-article
def test_package_from_article_basic():
    body = "## 功能介绍\n详细内容。\n## 定价说明\n价格内容。"
    pkg = cg.package_from_article("某产品评测", body, product="某产品",
                                  platforms=["zhihu"])
    assert pkg["source_mode"] == "from_article"
    assert len(pkg["articles"]) == 1
    assert pkg["articles"][0]["variant"] == "original"
    # 从正文小标题提取了 FAQ 候选
    questions = [f["question"] for f in pkg["faq"]]
    assert "功能介绍？" in questions and "定价说明？" in questions


def test_package_from_article_title_variant_first_is_original():
    pkg = cg.package_from_article("原标题", "## 小节\n内容 " * 10)
    assert pkg["title_variants"][0] == "原标题"


def test_package_from_article_compliance():
    pkg = cg.package_from_article("史上最强工具", "这是史上最强的工具，绝对好用。")
    assert "最强" in pkg["compliance_warnings"] or "史上最强" in "".join(pkg["compliance_warnings"])


# ---------------------------------------------------------------- CLI
def test_cli_new_and_show(tmp_path, capsys):
    out = tmp_path / "pkg.json"
    rc = cg.main(["new", "--product", "云雀CRM", "--url", "https://yq.example.com",
                  "--desc", "轻量客户管理系统", "--keywords", "CRM,客户管理",
                  "--platforms", "zhihu", "--out", str(out)])
    assert rc == 0
    assert out.exists()
    text = capsys.readouterr().out
    assert "内容包已生成" in text

    rc = cg.main(["show", str(out)])
    assert rc == 0
    assert "云雀CRM" in capsys.readouterr().out


def test_cli_from_article_content(tmp_path):
    out = tmp_path / "pkg.json"
    rc = cg.main(["from-article", "--title", "测试文章",
                  "--content", "## 小节一\n" + "内容" * 40,
                  "--out", str(out)])
    assert rc == 0
    assert json.loads(out.read_text(encoding="utf-8"))["source_mode"] == "from_article"


def test_cli_from_article_content_file(tmp_path):
    draft = tmp_path / "draft.md"
    draft.write_text("## 小节\n" + "正文内容" * 30, encoding="utf-8")
    out = tmp_path / "pkg.json"
    rc = cg.main(["from-article", "--title", "文件稿", "--content-file", str(draft),
                  "--out", str(out)])
    assert rc == 0


def test_cli_from_article_too_short(tmp_path):
    out = tmp_path / "pkg.json"
    rc = cg.main(["from-article", "--title", "短", "--content", "太短", "--out", str(out)])
    assert rc == 2


def test_cli_show_missing_file(tmp_path):
    rc = cg.main(["show", str(tmp_path / "nope.json")])
    assert rc == 2
