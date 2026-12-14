# -*- coding: utf-8 -*-
"""v1.6.0 闭环增强回归：受众/场景/KPI → 计划 → 追踪 → 对比 → 优化。"""
import datetime as _dt
import json

import pytest

import content_generator as cg
import effect_tracker as et
import geo_campaign as gc


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """把闭环模块与探针的默认落点都指到测试临时目录。"""
    monkeypatch.setattr(gc, "CAMPAIGNS_FILE", tmp_path / "campaigns.json")
    monkeypatch.setattr(gc, "ACTIONS_FILE", tmp_path / "actions.json")
    monkeypatch.setattr(gc, "KPI_HISTORY_FILE", tmp_path / "history.jsonl")
    monkeypatch.setattr(et, "PROBES_FILE", tmp_path / "probes.json")
    return tmp_path


def _campaign(cid="cmp_test", engines=None):
    return gc.init_campaign(
        campaign_id=cid, product="云雀CRM", url="https://yunque.example.com",
        desc="面向中小企业的客户管理系统",
        audiences_raw=json.dumps([
            {"id": "smb", "name": "中小企业主", "keywords": ["中小企业"],
             "platforms": ["zhihu"]},
            {"id": "ops", "name": "运营负责人", "keywords": ["销售协同"],
             "platforms": ["csdn"]},
        ], ensure_ascii=False),
        scenarios_raw=json.dumps([
            {"id": "selection", "name": "选型对比", "intent": "comparison",
             "queries": ["{kw}怎么选？"], "platforms": ["zhihu", "csdn"]},
            {"id": "howto", "name": "上手实践", "intent": "how_to",
             "queries": ["{product}怎么用？"], "platforms": ["csdn"]},
        ], ensure_ascii=False),
        engines_raw=",".join(engines or ["doubao", "deepseek"]),
        platforms_raw="zhihu,csdn")


def _probe(cid, audience, scenario, result, stage="d1", engine="doubao",
           platform="zhihu", url="", day=1):
    return {
        "probe_id": f"PB_{audience}{scenario}{engine}{day}",
        "campaign_id": cid, "audience": audience, "audience_name": audience,
        "scenario": scenario, "scenario_name": scenario,
        "query": f"{audience}-{scenario}?", "engine": engine, "engine_name": engine,
        "platform": platform, "stage": stage, "day_offset": day,
        "status": "done", "result": result, "level": et.RESULT_LEVELS[result],
        "evidence_url": url, "error_type": "", "auto_check": {},
    }


# ---------------------------------------------------------------- 配置
def test_sample_template_is_complete():
    tpl = gc.campaign_config_template()
    assert {"audiences", "scenarios", "kpis", "engines", "platforms"} <= set(tpl)
    assert all(k["metric"] in gc.SUPPORTED_METRICS for k in tpl["kpis"])


def test_content_generator_build_targeting_accepts_plain_and_json():
    plain = cg.build_targeting("老板,运营", "选型,上手")
    assert [a["name"] for a in plain["audiences"]] == ["老板", "运营"]
    assert [s["name"] for s in plain["scenarios"]] == ["选型", "上手"]
    rich = cg.build_targeting('[{"id":"a1","name":"老板","keywords":["采购"]}]', "")
    assert rich["audiences"][0]["keywords"] == ["采购"]


def test_package_carries_targeting(tmp_path):
    out = tmp_path / "pkg.json"
    assert cg.main(["new", "--product", "云雀CRM", "--audience", "老板,运营",
                    "--scenario", "选型,上手", "--out", str(out)]) == 0
    pkg = json.loads(out.read_text(encoding="utf-8"))
    assert len(pkg["targeting"]["audiences"]) == 2
    assert len(pkg["targeting"]["scenarios"]) == 2


def test_init_defaults_duplicate_guard_and_replace(isolated):
    c = gc.init_campaign("basic", "云雀CRM")
    assert len(c["audiences"]) == 1 and len(c["scenarios"]) == 2
    assert len(c["kpis"]) == 5
    with pytest.raises(ValueError, match="已存在"):
        gc.init_campaign("basic", "云雀CRM")
    c2 = gc.init_campaign("basic", "另一个产品", replace=True)
    assert c2["product"] == "另一个产品"
    assert len(gc.load_campaigns()["campaigns"]) == 1


def test_init_rejects_unknown_metric(isolated):
    with pytest.raises(ValueError, match="未知 KPI"):
        gc.init_campaign("bad", "x", kpis_raw='[{"metric":"vanity","target":1}]')


# ---------------------------------------------------------------- 计划
def test_plan_scores_precision_coverage_and_renders_queries(isolated):
    c = _campaign()
    plan = gc.build_plan(c, top=5)
    zhihu = next(r for r in plan["platforms"] if r["platform"] == "zhihu")
    assert zhihu["engine_coverage"] == "2/2"
    assert zhihu["coverage"] == 100.0
    assert zhihu["combined"] == round(zhihu["precision"] * 0.6 + zhihu["coverage"] * 0.4, 1)
    assert "命中目标受众偏好平台" in zhihu["reasons"]
    assert plan["audience_count"] == 2 and plan["scenario_count"] == 2
    assert any("云雀CRM怎么用" in q for m in plan["queries"] for q in m["queries"])
    gc.save_plan("cmp_test", plan)
    assert gc.find_campaign("cmp_test")["last_plan"]["generated_at"]


# ---------------------------------------------------------------- 同步
def test_sync_enriches_real_probes_and_is_idempotent(isolated):
    tmp = isolated
    _campaign()
    gc.save_plan("cmp_test", gc.build_plan(gc.find_campaign("cmp_test"), top=4))
    pkg_path = tmp / "pkg.json"
    pkg_path.write_text(json.dumps({
        "package_id": "pkg_1", "product": {"name": "云雀CRM"},
        "keywords": ["云雀CRM", "客户管理"],
        "targeting": cg.build_targeting("中小企业主,运营负责人", "选型对比,上手实践"),
    }, ensure_ascii=False), encoding="utf-8")
    log = tmp / "log.jsonl"
    log.write_text("\n".join(json.dumps({
        "ts": "2026-12-01T09:00:00", "package_id": "pkg_1",
        "package_path": str(pkg_path), "platform": "zhihu",
        "status": "success", "url": "https://zhihu.example.com/p/1",
    }, ensure_ascii=False) for _ in range(1)) + "\n", encoding="utf-8")
    probes_path = tmp / "probes.json"

    first = gc.sync_campaign("cmp_test", str(pkg_path), days=[1],
                             probes_path=probes_path, log_path=log)
    probes = et.load_probes(probes_path)
    assert first["created"] > 0 and first["enriched"] == len(probes)
    assert {p["campaign_id"] for p in probes} == {"cmp_test"}
    assert {p["audience_name"] for p in probes} >= {"中小企业主", "运营负责人"}
    assert {p["scenario_name"] for p in probes} >= {"选型对比", "上手实践"}
    assert any(p["question"].endswith("？") for p in probes)

    second = gc.sync_campaign("cmp_test", str(pkg_path), days=[1],
                              probes_path=probes_path, log_path=log)
    assert second["created"] == 0 and second["enriched"] == len(probes)


def test_sync_dry_run_does_not_write(isolated):
    _campaign()
    result = gc.sync_campaign("cmp_test", days=[1], dry_run=True)
    assert result["dry_run"] is True and result["dimensions"] == 4
    assert not et.load_probes()


# ---------------------------------------------------------------- 指标 / 对比
def test_track_kpis_status_and_snapshot(isolated):
    c = _campaign()
    c["platforms"] = ["zhihu"]
    gc.save_campaign(c)
    probes = [
        _probe("cmp_test", "中小企业主", "选型对比", "cited", url="https://src/1"),
        _probe("cmp_test", "中小企业主", "选型对比", "cited", day=2),
        _probe("cmp_test", "运营负责人", "选型对比", "not_found", day=3),
    ]
    track = gc.evaluate_kpis(c, probes)
    by_id = {r["id"]: r for r in track["kpis"]}
    assert by_id["exposure"]["status"] == "met"
    assert by_id["exposure"]["actual"] == 0.6667
    assert by_id["citation"]["actual"] == 0.6667
    assert 0 < track["attainment"] <= 100

    snap = gc.snapshot_track("cmp_test", track)
    assert snap["delta"] is None and snap["entry"]["campaign_id"] == "cmp_test"
    track2 = gc.evaluate_kpis(c, probes)
    track2["kpis"][0]["actual"] = 1.0
    track2["attainment"] = 100.0
    snap2 = gc.snapshot_track("cmp_test", track2)
    assert snap2["delta"] == round(100.0 - track["attainment"], 1)
    assert len(gc.load_history()) == 2


def test_compare_dimensions_cross_tab_and_highlights(isolated):
    c = _campaign()
    c["min_samples"] = 1
    probes = [
        _probe("cmp_test", "中小企业主", "选型对比", "cited"),
        _probe("cmp_test", "中小企业主", "上手实践", "not_found"),
        _probe("cmp_test", "运营负责人", "选型对比", "not_found"),
        _probe("cmp_test", "运营负责人", "上手实践", "not_found"),
    ]
    result = gc.compare_dimensions(c, probes, dims=["audience", "scenario", "engine"])
    assert set(result["dimensions"]) == {"audience", "scenario", "engine"}
    aud = {r["key"]: r for r in result["dimensions"]["audience"]}
    assert aud["中小企业主"]["exposure_rate"] == 0.5
    assert aud["运营负责人"]["exposure_rate"] == 0.0
    assert result["cross"]["中小企业主"]["选型对比"]["exposure_rate"] == 1.0
    assert result["highlights"]["audience"]["gap"] == 0.5
    assert gc.format_compare(result).count("结论") >= 1


# ---------------------------------------------------------------- 优化闭环
def test_optimize_actions_dedupe_and_status_roundtrip(isolated):
    c = _campaign()
    probes = [_probe("cmp_test", "中小企业主", "选型对比", "not_found") for _ in range(4)]
    recs = gc.build_recommendations(c, probes)
    assert recs and recs[0]["priority"] in ("high", "medium")
    assert all(r["status"] == "open" and r["action_id"].startswith("AC_") for r in recs)
    first = gc.store_actions("cmp_test", recs)
    second = gc.store_actions("cmp_test", recs)
    assert first["added"] == len(recs) and second["added"] == 0
    aid = recs[0]["action_id"]
    assert gc.update_action(aid, "doing")["status"] == "doing"
    assert gc.update_action(aid, "done")["status"] == "done"
    assert gc.update_action("AC_missing", "done") is None


def test_loop_status_reports_next_step(isolated):
    c = _campaign()
    c["platforms"] = ["zhihu"]
    gc.save_campaign(c)
    empty = gc.loop_status("cmp_test")
    assert empty["loop_health"] == "not_started" and "投放" in empty["next_step"]

    et.save_probes([_probe("cmp_test", "smb", "selection", "not_found")])
    pending = [p for p in et.load_probes() if p["status"] == "pending"]
    assert gc.loop_status("cmp_test")["probes"] == 1

    rec = gc.build_recommendations(c, et.load_probes())[0]
    gc.store_actions("cmp_test", [rec])
    loop = gc.loop_status("cmp_test")
    assert loop["actions_total"] == 1 and loop["attainment"] > 0
    assert loop["next_step"] and isinstance(loop["completion"], float)


# ---------------------------------------------------------------- CLI
def test_cli_full_workflow(isolated):
    tmp = isolated
    assert gc.main(["sample", "--out", str(tmp / "tpl.json")]) == 0
    assert (tmp / "tpl.json").exists()
    assert gc.main(["init", "--id", "cli", "--product", "云雀CRM",
                    "--engines", "doubao", "--platforms", "zhihu"]) == 0
    assert gc.main(["plan", "--id", "cli", "--top", "3"]) == 0
    assert gc.main(["sync", "--id", "cli", "--days", "1", "--dry-run", "--json"]) == 0
    assert gc.main(["track", "--id", "cli", "--json"]) == 0
    assert gc.main(["compare", "--id", "cli", "--json"]) == 0
    assert gc.main(["optimize", "--id", "cli"]) == 0
    assert gc.main(["actions", "--id", "cli"]) == 0
    assert gc.main(["loop", "--id", "cli"]) == 0
    assert gc.main(["loop", "--id", "missing"]) == 2
    assert gc.main(["sync", "--id", "cli", "--days", "0"]) == 2


# ---------------------------------------------------------------- 报告闭环区块
def _report_fixture(isolated):
    c = _campaign()
    probes = [
        _probe("cmp_test", "中小企业主", "选型对比", "cited", url="https://src/1"),
        _probe("cmp_test", "中小企业主", "选型对比", "not_found", day=2),
        _probe("cmp_test", "运营负责人", "上手指引", "mentioned", day=3),
        _probe("cmp_test", "运营负责人", "上手指引", "not_found", day=4),
    ]
    et.save_probes(probes)
    gc.store_actions("cmp_test", gc.build_recommendations(c, probes))
    return c, probes


def test_campaign_report_data_and_sections(isolated):
    import report_builder as rb
    _report_fixture(isolated)
    data = gc.campaign_report_data("cmp_test")
    assert data["campaign"]["id"] == "cmp_test"
    assert data["track"]["kpis"] and data["loop"]["next_step"]
    assert data["actions"]
    sections = rb.campaign_sections(data)
    assert "投放闭环" in sections["title"]
    assert len(sections["kpi_rows"]) == 5 and sections["dim_rows"]
    assert sections["action_rows"] and sections["action_lines"]
    assert gc.campaign_report_data("missing") == {}
    assert rb.campaign_sections({}) == {}


def test_report_word_excel_ppt_include_campaign_blocks(isolated):
    import report_builder as rb
    from docx import Document
    from openpyxl import load_workbook
    from pptx import Presentation
    tmp = isolated
    _, probes = _report_fixture(isolated)
    stats = et.compute_stats(probes)
    warnings = []

    word = tmp / "r.docx"
    assert rb.build_word(stats, probes, word, {}, "闭环报告", warnings,
                         campaign="cmp_test") is True
    doc = Document(str(word))
    head = "\n".join(p.text for p in doc.paragraphs)
    assert "投放闭环" in head and "KPI 达成情况" in head
    assert any("判定" in c.text for t in doc.tables for row in t.rows for c in row.cells)

    excel = tmp / "r.xlsx"
    assert rb.build_excel(stats, probes, excel, "闭环报告", warnings,
                          campaign="cmp_test") is True
    assert "投放闭环" in load_workbook(str(excel)).sheetnames

    ppt = tmp / "r.pptx"
    assert rb.build_ppt(stats, probes, ppt, {}, "闭环报告", warnings,
                        campaign="cmp_test") is True
    prs = Presentation(str(ppt))
    all_text = "\n".join(sh.text for s in prs.slides for sh in s.shapes
                          if sh.has_text_frame)
    assert "投放闭环" in all_text


def test_report_without_campaign_unchanged(isolated):
    import report_builder as rb
    from openpyxl import load_workbook
    tmp = isolated
    _, probes = _report_fixture(isolated)
    warnings = []
    out = tmp / "plain.xlsx"
    assert rb.build_excel(et.compute_stats(probes), probes, out, "普通报告", warnings) is True
    assert "投放闭环" not in load_workbook(str(out)).sheetnames
    assert rb.load_campaign_report("", warnings) == {}


def test_report_cli_accepts_campaign(isolated):
    import report_builder as rb
    tmp = isolated
    _report_fixture(isolated)
    out_dir = tmp / "out"
    assert rb.main(["--format", "excel", "--out-dir", str(out_dir),
                    "--campaign", "cmp_test"]) == 0
    assert any(p.suffix == ".xlsx" for p in out_dir.iterdir())


def test_stats_summary_shows_audience_scenario_groups():
    probes = [
        _probe("cmp_test", "中小企业主", "选型对比", "cited"),
        _probe("cmp_test", "运营负责人", "选型对比", "not_found", day=2),
    ]
    text = et.format_summary(et.compute_stats(probes))
    assert "目标受众对比" in text and "投放场景对比" not in text
