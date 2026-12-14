# -*- coding: utf-8 -*-
"""report_builder.py 回归测试（真实生成三种格式文件并回读校验，输出全部到临时目录）。"""
import json
from pathlib import Path

import pytest

import effect_tracker as et
import report_builder as rb


def _seed_probes(probes_path: Path) -> list[dict]:
    def mk(i, engine, platform, stage, day, result, snippet=""):
        return {"probe_id": f"PB_r{i}", "engine": engine, "engine_name": engine,
                "platform": platform, "stage": stage, "day_offset": day,
                "due_at": f"2026-08-{20 + i}T09:00", "question": f"云雀CRM怎么样({i})？",
                "status": "done", "result": result, "level": et.RESULT_LEVELS[result],
                "answer_snippet": snippet, "evidence_url": "", "method": "manual",
                "recorded_at": "", "auto_check": {"alive": True, "checked_at": ""},
                "package_id": "pkg_r", "published_url": f"https://example.com/{i}"}
    probes = [
        mk(1, "DeepSeek", "zhihu", "d1", 1, "mentioned", "提到了云雀CRM"),
        mk(2, "DeepSeek", "zhihu", "d7", 7, "cited", "引用了知乎文章并附链接"),
        mk(3, "豆包", "toutiao", "d7", 7, "not_found"),
        mk(4, "豆包", "toutiao", "d30", 30, "partial"),
        mk(5, "通义千问", "baijiahao", "d30", 30, "cited", "回答引用百家号内容"),
        {"probe_id": "PB_e1", "engine": "kimi", "engine_name": "Kimi",
         "platform": "zhihu", "stage": "d1", "day_offset": 1,
         "due_at": "2026-08-26T09:00", "question": "云雀CRM怎么样(6)？",
         "status": "error", "result": "error", "level": None,
         "error_type": "login_blocked", "error_note": "弹出微信扫码登录",
         "answer_snippet": "", "evidence_url": "", "method": "browser",
         "recorded_at": "", "auto_check": {}, "package_id": "pkg_r",
         "published_url": "https://example.com/6"},
        {"probe_id": "PB_p", "status": "pending", "engine_name": "豆包",
         "platform": "toutiao", "stage": "d30", "day_offset": 30, "due_at": "",
         "question": "", "answer_snippet": "", "auto_check": {}, "package_id": "p"},
    ]
    et.save_probes(probes, probes_path)
    return probes


@pytest.fixture
def seeded(tmp_path, monkeypatch):
    probes_path = tmp_path / "effect_probes.json"
    _seed_probes(probes_path)
    monkeypatch.setattr(et, "PROBES_FILE", probes_path)
    return tmp_path


# ---------------------------------------------------------------- 工具
def test_resolve_desktop_honors_env_without_making_dirs(tmp_path, monkeypatch):
    target = tmp_path / "reports"
    monkeypatch.setenv("GCP_REPORT_DIR", str(target))
    assert rb.resolve_desktop() == target
    assert not target.exists()  # 解析不该建目录，建目录是写文件那一侧的事


def test_resolve_desktop_never_creates_home_desktop(tmp_path, monkeypatch):
    """没有桌面的机器（Linux 服务器/容器）上探测桌面不能凭空造一个 ~/Desktop。"""
    monkeypatch.delenv("GCP_REPORT_DIR", raising=False)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(rb.Path, "home", classmethod(lambda cls: fake_home))
    assert rb.resolve_desktop() == fake_home / "Desktop"
    assert not (fake_home / "Desktop").exists()


def test_clean_sanitizes():
    assert rb._clean(None) == ""
    assert rb._clean(123) == "123"
    assert rb._clean("正常文本") == "正常文本"


def test_clean_strips_xml_illegal_controls():
    """AI 回答里的控制字符会让三种格式全部生成失败，必须在消毒阶段剥掉。"""
    assert rb._clean("正常\x00文\r\n字\x07") == "正常文\r\n字"


def test_setup_matplotlib_font_does_not_crash():
    # 无论环境有无中文字体都不应抛异常
    rb.setup_matplotlib_font()


# ---------------------------------------------------------------- 图表
def test_make_charts_full(seeded, tmp_path):
    stats, _ = rb.load_report_data()
    warnings = []
    charts = rb.make_charts(stats, tmp_path, warnings)
    assert "dist" in charts and Path(charts["dist"]).exists()
    assert "trend" in charts and "engines" in charts


def test_make_charts_empty_stats_failopen(tmp_path):
    warnings = []
    charts = rb.make_charts(et.compute_stats([]), tmp_path, warnings)
    assert "dist" in charts           # 空数据柱状图仍可画
    assert "trend" not in charts      # 无趋势数据则不出趋势图，且不产生错误


# ---------------------------------------------------------------- Word
def test_build_word(seeded, tmp_path):
    stats, probes = rb.load_report_data()
    warnings = []
    charts = rb.make_charts(stats, tmp_path, warnings)
    out = tmp_path / "report.docx"
    assert rb.build_word(stats, probes, out, charts, "测试报告", warnings) is True
    from docx import Document
    doc = Document(out)
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "测试报告" in text and "总体结论" in text and "曝光率" in text
    assert any(len(t.rows) >= 2 for t in doc.tables)  # 明细表有数据行


def test_build_word_without_charts(seeded, tmp_path):
    stats, probes = rb.load_report_data()
    warnings = []
    out = tmp_path / "nochart.docx"
    assert rb.build_word(stats, probes, out, {}, "无图报告", warnings) is True
    assert out.exists()


# ---------------------------------------------------------------- Excel
def test_build_excel(seeded, tmp_path):
    stats, probes = rb.load_report_data()
    warnings = []
    out = tmp_path / "report.xlsx"
    assert rb.build_excel(stats, probes, out, "测试报告", warnings) is True
    from openpyxl import load_workbook
    wb = load_workbook(out)
    assert "汇总" in wb.sheetnames and "明细" in wb.sheetnames and "图表数据" in wb.sheetnames
    ws = wb["汇总"]
    assert any("曝光率" in str(ws.cell(row=r, column=1).value or "")
               for r in range(1, 20))
    det = wb["明细"]
    assert det.max_row >= 7  # 表头 + 6 探针
    # 原生图表已插入
    assert len(ws._charts) >= 1


def test_build_excel_empty_data(tmp_path):
    warnings = []
    out = tmp_path / "empty.xlsx"
    assert rb.build_excel(et.compute_stats([]), [], out, "空报告", warnings) is True
    assert out.exists()


# ---------------------------------------------------------------- PPT
def test_build_ppt(seeded, tmp_path):
    stats, probes = rb.load_report_data()
    warnings = []
    charts = rb.make_charts(stats, tmp_path, warnings)
    out = tmp_path / "report.pptx"
    assert rb.build_ppt(stats, probes, out, charts, "测试报告", warnings) is True
    from pptx import Presentation
    prs = Presentation(out)
    assert len(prs.slides) >= 5
    first_texts = [sh.text_frame.text for sh in prs.slides[0].shapes
                   if sh.has_text_frame]
    assert any("测试报告" in t for t in first_texts)


def test_build_ppt_without_charts_falls_back_to_text(seeded, tmp_path):
    stats, probes = rb.load_report_data()
    warnings = []
    out = tmp_path / "noimg.pptx"
    assert rb.build_ppt(stats, probes, out, {}, "纯文字报告", warnings) is True
    from pptx import Presentation
    prs = Presentation(out)
    all_text = " ".join(sh.text_frame.text for slide in prs.slides for sh in slide.shapes
                        if sh.has_text_frame)
    assert "阶段趋势" in all_text  # 图表缺失时以文字呈现趋势数据


# ---------------------------------------------------------------- CLI
def test_cli_all_formats_to_outdir(seeded, tmp_path, capsys):
    out_dir = tmp_path / "reports"
    rc = rb.main(["--format", "all", "--out-dir", str(out_dir), "--title", "冒烟报告"])
    assert rc == 0
    files = sorted(p.suffix for p in out_dir.iterdir())
    assert files == [".docx", ".pptx", ".xlsx"]
    out = capsys.readouterr().out
    assert out.count("[OK] 已生成") == 3


def test_cli_empty_data_still_succeeds(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(et, "PROBES_FILE", tmp_path / "none.json")
    rc = rb.main(["--format", "word", "--out-dir", str(tmp_path / "out")])
    assert rc == 0
    out = capsys.readouterr().out
    assert "[WARN] 当前无探针数据" in out
    assert "[OK] 已生成" in out


def test_cli_single_format(seeded, tmp_path):
    rc = rb.main(["--format", "excel", "--out-dir", str(tmp_path / "x")])
    assert rc == 0
    suffixes = [p.suffix for p in (tmp_path / "x").iterdir()]
    assert suffixes == [".xlsx"]


# ---------------------------------------------------------------- v1.2.0：执行失败口径与跨阶段对比
def test_summary_lines_mention_errors(seeded):
    stats, probes = rb.load_report_data()
    text = "\n".join(rb._summary_lines(stats, probes))
    assert "执行失败 1" in text and "不计入" in text and "登录拦截" in text


def test_detail_rows_error_label(seeded):
    stats, probes = rb.load_report_data()
    rows = rb._detail_rows(probes)
    kimi_row = next(r for r in rows if r[1] == "Kimi")
    assert kimi_row[4] == "执行失败（登录拦截）"
    assert "扫码" in kimi_row[5]  # error_note 兜底进片段列


def test_build_word_with_error_and_compare(seeded, tmp_path):
    stats, probes = rb.load_report_data()
    warnings = []
    out = tmp_path / "err.docx"
    assert rb.build_word(stats, probes, out, {}, "错误口径报告", warnings) is True
    from docx import Document
    doc = Document(out)
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "执行失败" in text and "跨阶段对比" in text and "结论" in text
    all_cells = [c.text for t in doc.tables for row in t.rows for c in row.cells]
    assert any("执行失败（登录拦截）" in c for c in all_cells)


def test_build_excel_with_error_and_compare(seeded, tmp_path):
    stats, probes = rb.load_report_data()
    warnings = []
    out = tmp_path / "err.xlsx"
    assert rb.build_excel(stats, probes, out, "错误口径", warnings) is True
    from openpyxl import load_workbook
    wb = load_workbook(out)
    assert "跨阶段对比" in wb.sheetnames
    cmp_ws = wb["跨阶段对比"]
    assert cmp_ws.cell(row=1, column=1).value == "阶段"
    assert cmp_ws.cell(row=1, column=4).value == "引用率"
    det = wb["明细"]
    result_col = [det.cell(row=r, column=5).value for r in range(2, det.max_row + 1)]
    assert any(v and "执行失败（登录拦截）" in str(v) for v in result_col)
    snippet_col = [det.cell(row=r, column=6).value for r in range(2, det.max_row + 1)]
    assert any(v and "扫码" in str(v) for v in snippet_col)


def test_build_excel_formula_injection_neutralized(tmp_path):
    """AI 回答以 = 开头时，Excel 单元格里必须是文本，不能是可执行公式。"""
    probes = [{"probe_id": "PB_x1", "engine": "doubao", "engine_name": "豆包",
               "platform": "zhihu", "stage": "d1", "day_offset": 1,
               "due_at": "2026-08-20T09:00", "question": "=cmd|' /C calc'!A0",
               "status": "done", "result": "cited", "level": 3,
               "answer_snippet": "=HYPERLINK(\"http://evil.example\",\"点我\")",
               "evidence_url": "", "method": "manual", "recorded_at": "",
               "auto_check": {}, "package_id": "pkg_x",
               "published_url": "https://example.com/1"}]
    out = tmp_path / "inj.xlsx"
    warnings = []
    assert rb.build_excel(et.compute_stats(probes), probes, out, "注入", warnings) is True
    from openpyxl import load_workbook
    det = load_workbook(out)["明细"]
    question = det.cell(row=2, column=4).value
    snippet = det.cell(row=2, column=6).value
    assert str(question).startswith("=") and det.cell(row=2, column=4).data_type == "s"
    assert det.cell(row=2, column=6).data_type == "s"
    assert str(snippet).startswith("=HYPERLINK")


def test_build_excel_control_char_snippet_does_not_fail(tmp_path):
    probes = [{"probe_id": "PB_x2", "engine": "doubao", "engine_name": "豆包",
               "platform": "zhihu", "stage": "d1", "day_offset": 1, "due_at": "",
               "question": "产品怎么样？", "status": "done", "result": "mentioned",
               "level": 2, "answer_snippet": "脏\x00字符\x08\x1f结尾",
               "evidence_url": "", "method": "manual", "recorded_at": "",
               "auto_check": {}, "package_id": "pkg_x",
               "published_url": "https://example.com/2"}]
    warnings = []
    out = tmp_path / "ctrl.xlsx"
    assert rb.build_excel(et.compute_stats(probes), probes, out, "控制字符", warnings) is True
    assert warnings == []
    from openpyxl import load_workbook
    assert load_workbook(out)["明细"].cell(row=2, column=6).value == "脏字符结尾"


def test_summary_link_health_is_per_url(tmp_path):
    """4 个探针共享 2 个链接时，在线状态必须写成 1/2，不能出现 4/2 这种超过 100%。"""
    def mk(pid, url, state, alive):
        return {"probe_id": pid, "engine": "doubao", "engine_name": "豆包",
                "platform": "zhihu", "stage": "d1", "day_offset": 1, "due_at": "",
                "question": "q", "status": "done", "result": "cited", "level": 3,
                "answer_snippet": "", "evidence_url": "", "method": "manual",
                "recorded_at": "", "package_id": "pkg_h", "published_url": url,
                "auto_check": {"alive": alive, "state": state,
                               "checked_at": "2026-10-20T09:00:00"}}
    probes = [mk("PB_h1", "https://a", "alive", True),
              mk("PB_h2", "https://a", "alive", True),
              mk("PB_h3", "https://b", "unknown", None),
              mk("PB_h4", "https://b", "unknown", None)]
    lines = rb._summary_lines(et.compute_stats(probes), probes)
    health_line = [ln for ln in lines if "文章在线状态" in ln]
    assert len(health_line) == 1
    assert "1/2" in health_line[0]
    assert "未能确认 1" in health_line[0]
    assert "不代表已失效" in health_line[0]


def test_build_ppt_has_compare_slide(seeded, tmp_path):
    stats, probes = rb.load_report_data()
    warnings = []
    out = tmp_path / "cmp.pptx"
    assert rb.build_ppt(stats, probes, out, {}, "对比报告", warnings) is True
    from pptx import Presentation
    prs = Presentation(out)
    all_text = " ".join(sh.text_frame.text for slide in prs.slides
                        for sh in slide.shapes if sh.has_text_frame)
    assert "跨阶段对比" in all_text and "执行失败" in all_text


def test_make_charts_engines_excludes_all_failed(seeded, tmp_path):
    """全部执行失败的引擎（有效样本 0）不进平台曝光率图，避免误读为 0% 曝光。"""
    stats, _ = rb.load_report_data()
    assert stats["per_engine"]["Kimi"]["total"] == 0
    assert stats["per_engine"]["Kimi"]["errors"] == 1
    warnings = []
    charts = rb.make_charts(stats, tmp_path, warnings)
    assert "engines" in charts and Path(charts["engines"]).exists()
