# -*- coding: utf-8 -*-
"""effect_tracker.py 回归测试（全离线：临时日志/探针库）。"""
import datetime as dt
import json

import pytest

import effect_tracker as et

NOW = dt.datetime(2026, 8, 25, 12, 0, 0)


@pytest.fixture
def env(tmp_path):
    """临时发布日志 + 探针库 + 内容包。"""
    pkg = {"package_id": "pkg_fx_001",
           "product": {"name": "云雀CRM"},
           "keywords": ["云雀CRM", "客户管理"]}
    pkg_path = tmp_path / "pkg.json"
    pkg_path.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")

    log = tmp_path / "publish_log.jsonl"
    rec = {"ts": "2026-08-25T10:00:00", "package_id": "pkg_fx_001",
           "package_path": str(pkg_path), "platform": "zhihu",
           "article_id": "a_qa", "content_hash": "h", "mode": "playwright",
           "status": "success", "url": "https://zhuanlan.zhihu.com/p/1",
           "error": "", "note": ""}
    log.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
    probes = tmp_path / "probes.json"
    return {"log": log, "probes": probes, "pkg": pkg_path}


# ---------------------------------------------------------------- 同步
def test_sync_creates_probes_per_engine_and_stage(env):
    res = et.sync_probes(days=[1, 7], log_path=env["log"], probes_path=env["probes"], now=NOW)
    probes = et.load_probes(env["probes"])
    # zhihu 被 11 个引擎的 channels 覆盖（v1.4.0 扩容：新增 coze/baichuan/wanwu/minimax/zhipu）
    engines = {p["engine"] for p in probes}
    expected_engines = {"doubao", "deepseek", "qianwen", "kimi", "wenxin", "yuanbao",
                       "coze", "baichuan", "wanwu", "minimax", "zhipu"}
    assert expected_engines <= engines
    assert len(probes) == 22  # 11 引擎 × 2 阶段
    assert "chatgpt" not in engines
    assert res["created"] == 22
    assert {p["stage"] for p in probes} == {"d1", "d7"}


def test_sync_includes_draft_ready_records(tmp_path):
    """手动成品稿（draft_ready）也纳入回测，人工发布后同样可追踪。"""
    pkg = {"package_id": "pkg_dr", "product": {"name": "云雀CRM"},
           "keywords": ["云雀CRM"]}
    pkg_path = tmp_path / "pkg.json"
    pkg_path.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    log = tmp_path / "publish_log.jsonl"
    rec = {"ts": "2026-08-25T10:00:00", "package_id": "pkg_dr",
           "package_path": str(pkg_path), "platform": "toutiao",
           "article_id": "a_qa", "content_hash": "h", "mode": "manual",
           "status": "draft_ready", "url": "", "error": "", "note": ""}
    log.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
    probes_path = tmp_path / "probes.json"
    res = et.sync_probes(days=[1], log_path=log, probes_path=probes_path, now=NOW)
    assert res["created"] > 0
    assert "doubao" in {p["engine"] for p in et.load_probes(probes_path)}


def test_sync_due_date_offset(env):
    et.sync_probes(days=[1, 7, 30], engines=["deepseek"],
                   log_path=env["log"], probes_path=env["probes"], now=NOW)
    probes = et.load_probes(env["probes"])
    dues = {p["stage"]: p["due_at"] for p in probes}
    assert dues["d1"].startswith("2026-08-26")
    assert dues["d7"].startswith("2026-09-01")
    assert dues["d30"].startswith("2026-09-24")


def test_sync_question_uses_product(env):
    et.sync_probes(days=[1], engines=["doubao"], log_path=env["log"],
                   probes_path=env["probes"], now=NOW)
    probe = et.load_probes(env["probes"])[0]
    assert "云雀CRM" in probe["question"]
    assert probe["engine_name"] == "豆包"
    assert probe["published_url"].endswith("/p/1")


def test_sync_idempotent(env):
    r1 = et.sync_probes(days=[1], engines=["deepseek"], log_path=env["log"],
                        probes_path=env["probes"], now=NOW)
    r2 = et.sync_probes(days=[1], engines=["deepseek"], log_path=env["log"],
                        probes_path=env["probes"], now=NOW)
    assert r1["created"] > 0 and r2["created"] == 0


def test_sync_ignores_failed_records(env):
    lines = env["log"].read_text(encoding="utf-8")
    extra = json.loads(lines.strip())
    extra["status"] = "failed"
    extra["platform"] = "csdn"
    env["log"].write_text(lines + json.dumps(extra, ensure_ascii=False) + "\n",
                          encoding="utf-8")
    et.sync_probes(days=[1], engines=["deepseek"], log_path=env["log"],
                   probes_path=env["probes"], now=NOW)
    assert {p["platform"] for p in et.load_probes(env["probes"])} == {"zhihu"}


def test_sync_unknown_engine_skipped(env):
    res = et.sync_probes(days=[1], engines=["no_such_engine"],
                         log_path=env["log"], probes_path=env["probes"], now=NOW)
    assert res["created"] == 0


def test_sync_missing_package_fallback(tmp_path):
    log = tmp_path / "log.jsonl"
    rec = {"ts": "2026-08-25T10:00:00", "package_id": "pkg_gone",
           "package_path": str(tmp_path / "gone.json"), "platform": "zhihu",
           "status": "success", "url": ""}
    log.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
    probes_path = tmp_path / "probes.json"
    et.sync_probes(days=[1], engines=["deepseek"], log_path=log,
                   probes_path=probes_path, now=NOW)
    probe = et.load_probes(probes_path)[0]
    assert "pkg_gone" in probe["question"]  # 用 package_id 兜底，不留空问题


# ---------------------------------------------------------------- 录入
def _seed_probe(env, probe_id="PB_test0001"):
    probes = [{"probe_id": probe_id, "package_id": "pkg_fx_001", "platform": "zhihu",
               "engine": "deepseek", "engine_name": "DeepSeek", "stage": "d1",
               "day_offset": 1, "due_at": "2026-08-26T10:00", "question": "云雀CRM怎么样？",
               "published_url": "", "status": "pending", "result": None, "level": None,
               "answer_snippet": "", "evidence_url": "", "method": "",
               "recorded_at": "", "auto_check": {}}]
    et.save_probes(probes, env["probes"])
    return probe_id


def test_record_result_success(env):
    pid = _seed_probe(env)
    probe = et.record_result(pid, "cited", snippet="回答提到云雀CRM并附链接",
                             url="https://zhuanlan.zhihu.com/p/1",
                             probes_path=env["probes"], now=NOW)
    assert probe["status"] == "done" and probe["level"] == 3
    assert et.load_probes(env["probes"])[0]["answer_snippet"].startswith("回答")


def test_record_result_not_found_level_zero(env):
    pid = _seed_probe(env)
    probe = et.record_result(pid, "not_found", probes_path=env["probes"], now=NOW)
    assert probe["level"] == 0


def test_record_result_invalid_raises(env):
    pid = _seed_probe(env)
    with pytest.raises(ValueError):
        et.record_result(pid, "great", probes_path=env["probes"])


def test_record_result_missing_probe(env):
    _seed_probe(env)
    assert et.record_result("PB_missing", "cited", probes_path=env["probes"]) is None


# ---------------------------------------------------------------- 到期
def test_due_probes(env):
    _seed_probe(env, "PB_due000001")
    probes = et.load_probes(env["probes"])
    probes[0]["due_at"] = "2026-08-25T09:00"  # 已到期
    et.save_probes(probes, env["probes"])
    assert len(et.due_probes(probes, now=NOW)) == 1
    probes[0]["status"] = "done"
    assert et.due_probes(probes, now=NOW) == []


# ---------------------------------------------------------------- auto-check
def test_auto_check_with_fake_fetch(env):
    et.sync_probes(days=[1], engines=["deepseek"], log_path=env["log"],
                   probes_path=env["probes"], now=NOW)
    calls = []

    def fake_fetch(url):
        calls.append(url)
        return True

    res = et.auto_check(probes_path=env["probes"], fetch=fake_fetch, now=NOW)
    assert res["checked"] == 1 and res["alive"] == 1
    assert res["dead"] == 0 and res["unknown"] == 0
    assert res["alive_urls"] == [et.load_probes(env["probes"])[0]["published_url"]]
    probe = et.load_probes(env["probes"])[0]
    assert probe["auto_check"]["alive"] is True
    assert probe["auto_check"]["state"] == "alive"


def test_auto_check_dead_link_failopen(env):
    et.sync_probes(days=[1], engines=["deepseek"], log_path=env["log"],
                   probes_path=env["probes"], now=NOW)
    res = et.auto_check(probes_path=env["probes"], fetch=lambda u: False, now=NOW)
    assert res["dead"] == 1 and res["alive"] == 0
    assert et.load_probes(env["probes"])[0]["auto_check"]["state"] == "dead"


def test_auto_check_unknown_is_not_dead(env):
    """探测判不了（断网/风控）必须记 unknown，绝不能写成"已失效"。"""
    et.sync_probes(days=[1], engines=["deepseek"], log_path=env["log"],
                   probes_path=env["probes"], now=NOW)

    def boom(url):
        raise TimeoutError("network down")

    res = et.auto_check(probes_path=env["probes"], fetch=boom, now=NOW)
    assert res["dead"] == 0 and res["unknown"] == 1
    probe = et.load_probes(env["probes"])[0]
    assert probe["auto_check"]["alive"] is None
    assert probe["auto_check"]["state"] == "unknown"


def test_auto_check_returns_none_is_unknown(env):
    et.sync_probes(days=[1], engines=["deepseek"], log_path=env["log"],
                   probes_path=env["probes"], now=NOW)
    res = et.auto_check(probes_path=env["probes"], fetch=lambda u: None, now=NOW)
    assert (res["alive"], res["dead"], res["unknown"]) == (0, 0, 1)
    assert res["unknown_urls"] == [et.load_probes(env["probes"])[0]["published_url"]]


def test_url_alive_transport_error_is_none():
    """_url_alive 自己：连不上/DNS 失败 → None，不是 False。"""
    assert et._url_alive("not-a-url") is None  # 非 http 链接直接判不了
    assert et._url_alive("https://this-host-does-not-exist.invalid/a") is None


def test_url_alive_anti_bot_codes_are_none(monkeypatch):
    import urllib.error

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(et.urllib.request, "urlopen", lambda *a, **k: _Resp())
    assert et._url_alive("https://x.example.com/ok") is True

    def raise_code(code):
        def _f(*a, **k):
            raise urllib.error.HTTPError("https://x.example.com", code, "no", None, None)
        return _f

    for code, want in ((404, False), (410, False), (451, False),
                       (403, None), (429, None), (500, None), (400, None)):
        monkeypatch.setattr(et.urllib.request, "urlopen", raise_code(code))
        assert et._url_alive(f"https://x.example.com/{code}") is want, code


def test_link_health_counts_unique_urls_not_probes():
    """同一链接被多个探针引用时，分子分母必须同一口径（去重 URL）。"""
    probes = [{"published_url": "https://a", "auto_check": {"alive": True, "state": "alive"}},
              {"published_url": "https://a", "auto_check": {"alive": True, "state": "alive"}},
              {"published_url": "https://b", "auto_check": {"alive": None, "state": "unknown"}},
              {"published_url": "", "auto_check": {"alive": True, "state": "alive"}}]
    health = et.link_health(probes)
    assert health["urls"] == 2
    assert (health["alive"], health["dead"], health["unknown"]) == (1, 0, 1)


def test_link_health_supports_legacy_bool_probes():
    """v1.5.0 之前的探针文件只有 alive 布尔值，汇总要认。"""
    health = et.link_health([
        {"published_url": "https://a", "auto_check": {"alive": True}},
        {"published_url": "https://b", "auto_check": {"alive": False}},
    ])
    assert (health["alive"], health["dead"], health["unknown"]) == (1, 1, 0)


# ---------------------------------------------------------------- 统计
def _mixed_probes():
    def mk(i, engine, platform, stage, day, result):
        return {"probe_id": f"PB_m{i}", "engine": engine, "engine_name": engine,
                "platform": platform, "stage": stage, "day_offset": day,
                "status": "done", "result": result,
                "level": et.RESULT_LEVELS[result], "due_at": "", "question": "",
                "answer_snippet": "", "evidence_url": "", "method": "manual",
                "recorded_at": "", "auto_check": {}, "package_id": "p"}
    return [
        mk(1, "DeepSeek", "zhihu", "d1", 1, "cited"),
        mk(2, "DeepSeek", "zhihu", "d7", 7, "mentioned"),
        mk(3, "豆包", "toutiao", "d7", 7, "not_found"),
        mk(4, "豆包", "toutiao", "d30", 30, "cited"),
        {"probe_id": "PB_p", "status": "pending", "engine_name": "豆包",
         "platform": "toutiao", "stage": "d30", "day_offset": 30},
    ]


def test_compute_stats():
    stats = et.compute_stats(_mixed_probes())
    assert stats["total_probes"] == 5 and stats["pending"] == 1 and stats["done"] == 4
    assert stats["counts"]["cited"] == 2 and stats["counts"]["not_found"] == 1
    assert stats["citation_rate"] == 0.75  # (2 cited + 1 mentioned)/4
    assert stats["score"] == round((3 + 2 + 0 + 3) / 12 * 100, 1)
    assert stats["per_engine"]["DeepSeek"]["rate"] == 1.0
    assert stats["per_engine"]["豆包"]["rate"] == 0.5
    assert [t["stage"] for t in stats["trend"]] == ["d1", "d7", "d30"]


def test_compute_stats_empty():
    stats = et.compute_stats([])
    assert stats["done"] == 0 and stats["citation_rate"] == 0.0
    assert stats["trend"] == []


def test_format_summary_with_and_without_data():
    text = et.format_summary(et.compute_stats(_mixed_probes()))
    assert "曝光率" in text and "DeepSeek" in text and "阶段趋势" in text
    text2 = et.format_summary(et.compute_stats([]))
    assert "尚无有效回测记录" in text2


# ---------------------------------------------------------------- 执行失败（v1.2.0）
def _mk_error(i, engine="kimi", engine_name="Kimi", stage="d1", day=1,
              error_type="login_blocked", platform="zhihu"):
    return {"probe_id": f"PB_e{i}", "engine": engine, "engine_name": engine_name,
            "platform": platform, "stage": stage, "day_offset": day,
            "status": "error", "result": "error", "level": None,
            "error_type": error_type, "error_note": "弹登录",
            "due_at": "", "question": "", "answer_snippet": "",
            "evidence_url": "", "method": "browser", "recorded_at": "",
            "auto_check": {}, "package_id": "p"}


def test_record_error_marks_status_and_type(env):
    pid = _seed_probe(env)
    probe = et.record_result(pid, "error", error_type="login_blocked",
                             note="弹出扫码登录", probes_path=env["probes"], now=NOW)
    assert probe["status"] == "error" and probe["result"] == "error"
    assert probe["level"] is None
    assert probe["error_type"] == "login_blocked"
    assert probe["error_note"] == "弹出扫码登录"


def test_record_error_default_type_other(env):
    pid = _seed_probe(env)
    probe = et.record_result(pid, "error", probes_path=env["probes"], now=NOW)
    assert probe["error_type"] == "other"


def test_record_error_invalid_type_raises(env):
    pid = _seed_probe(env)
    with pytest.raises(ValueError):
        et.record_result(pid, "error", error_type="bad_type", probes_path=env["probes"])


def test_record_result_invalid_still_raises(env):
    pid = _seed_probe(env)
    with pytest.raises(ValueError):
        et.record_result(pid, "great", probes_path=env["probes"])


def test_error_excluded_from_exposure_rate():
    probes = _mixed_probes()[:4] + [_mk_error(1), _mk_error(2, error_type="network_error")]
    stats = et.compute_stats(probes)
    assert stats["done"] == 4 and stats["errors"] == 2
    assert stats["pending"] == 0
    assert stats["citation_rate"] == 0.75  # 分母仍是 4 条有效样本
    assert stats["error_breakdown"] == {"login_blocked": 1, "network_error": 1}
    assert stats["per_engine"]["Kimi"]["errors"] == 2
    assert stats["per_engine"]["Kimi"]["total"] == 0  # 全失败引擎有效样本为 0


def test_error_probe_rerecorded_as_valid(env):
    """执行失败修复适配后重跑，可直接用四级结果覆盖，error 字段随之清空。"""
    pid = _seed_probe(env)
    et.record_result(pid, "error", error_type="js_input_failed",
                     probes_path=env["probes"], now=NOW)
    probe = et.record_result(pid, "cited", snippet="已引用",
                             url="https://zhuanlan.zhihu.com/p/1",
                             probes_path=env["probes"], now=NOW)
    assert probe["status"] == "done" and probe["level"] == 3
    assert probe["error_type"] == "" and probe["error_note"] == ""
    stats = et.compute_stats(et.load_probes(env["probes"]))
    assert stats["errors"] == 0 and stats["citation_rate"] == 1.0


def test_trend_includes_cited_rate_and_errors():
    probes = _mixed_probes()[:4] + [_mk_error(1, stage="d1", day=1)]
    stats = et.compute_stats(probes)
    trend = {t["stage"]: t for t in stats["trend"]}
    assert trend["d1"]["cited_rate"] == 1.0 and trend["d1"]["errors"] == 1
    assert trend["d7"]["cited"] == 0 and trend["d7"]["errors"] == 0


def test_format_summary_shows_error_line():
    text = et.format_summary(et.compute_stats(_mixed_probes()[:4] + [_mk_error(1)]))
    assert "执行失败 1 条" in text and "登录拦截" in text and "不计入曝光率" in text


# ---------------------------------------------------------------- 跨阶段对比（v1.2.0）
def _compare_probes():
    def mk(i, stage, day, result, engine="DeepSeek", url=""):
        return {"probe_id": f"PB_c{i}", "engine": engine, "engine_name": engine,
                "platform": "zhihu", "stage": stage, "day_offset": day,
                "status": "done", "result": result,
                "level": et.RESULT_LEVELS[result], "due_at": "", "question": "",
                "answer_snippet": "", "evidence_url": url, "method": "manual",
                "recorded_at": "", "auto_check": {}, "package_id": "p"}
    return [
        mk(1, "d1", 1, "cited", url="https://a.com/1"),
        mk(2, "d1", 1, "cited", url="https://a.com/2"),
        mk(3, "d7", 7, "mentioned"),
        mk(4, "d30", 30, "not_found"),
        mk(5, "d30", 30, "partial"),
    ]


def test_compare_stages_decay_detected():
    cmp_res = et.compare_stages(_compare_probes())
    stages = {s["stage"]: s for s in cmp_res["stages"]}
    assert stages["d1"]["cited_rate"] == 1.0
    assert stages["d30"]["cited_rate"] == 0.0
    assert stages["d1"]["evidence_rate"] == 1.0  # 两条被引用均留存链接
    assert "流失" in cmp_res["verdict"]  # 100% → 0%，降幅超 10pp


def test_compare_stages_stable():
    probes = _compare_probes()
    for p in probes:
        if p["stage"] == "d30":  # d30 两条也均被引用，引用率与 d1 持平
            p["result"], p["level"] = "cited", 3
    cmp_res = et.compare_stages(probes)
    assert "稳定" in cmp_res["verdict"] or "升" in cmp_res["verdict"]


def test_compare_stages_insufficient_data():
    cmp_res = et.compare_stages(_compare_probes()[:2])  # 仅 d1 一个阶段
    assert "样本不足" in cmp_res["verdict"]


def test_compare_per_engine_matrix():
    cmp_res = et.compare_stages(_compare_probes())
    assert cmp_res["per_engine"]["DeepSeek"]["d1"]["cited_rate"] == 1.0
    assert cmp_res["per_engine"]["DeepSeek"]["d30"]["valid"] == 2


def test_format_compare_output():
    text = et.format_compare(et.compare_stages(_compare_probes()))
    assert "跨阶段对比" in text and "d30" in text and "结论" in text


# ---------------------------------------------------------------- 探针健康度（v1.2.0）
def test_probe_health_flags_broken_engine():
    probes = _mixed_probes()[:2] + [
        _mk_error(1), _mk_error(2), _mk_error(3, error_type="js_input_failed"),
    ]
    health = et.probe_health(probes, engines={"kimi": {"name": "Kimi"}})
    kimi = next(r for r in health["engines"] if r["engine"] == "kimi")
    assert kimi["attempts"] == 3 and kimi["errors"] == 3
    assert kimi["error_rate"] == 1.0 and kimi["flag"] == "需维护"
    assert kimi["error_types"] == {"login_blocked": 2, "js_input_failed": 1}
    assert health["total_errors"] == 3
    assert any("Kimi" in s for s in health["suggestions"])


def test_probe_health_no_data_engine():
    health = et.probe_health([], engines={"kimi": {"name": "Kimi"}})
    kimi = health["engines"][0]
    assert kimi["flag"] == "无数据" and kimi["attempts"] == 0
    assert any("Kimi" in s for s in health["suggestions"])  # 从未复核也提示


def test_probe_health_stale_adapter():
    engines = {"kimi": {"name": "Kimi",
                        "probe_adapter": {"status": "ok", "verified_at": "2026-07-01"}}}
    health = et.probe_health([], engines=engines,
                             today=dt.date(2026, 8, 31))
    kimi = health["engines"][0]
    assert kimi["adapter_stale"] is True
    assert any("30" in s for s in health["suggestions"])


def test_mark_adapter_writes_registry(tmp_path):
    reg = tmp_path / "engines.json"
    reg.write_text(json.dumps({"engines": {"kimi": {"name": "Kimi"}}},
                              ensure_ascii=False), encoding="utf-8")
    assert et.mark_adapter("kimi", "ok", engines_path=reg,
                           today=dt.date(2026, 8, 31)) is True
    data = json.loads(reg.read_text(encoding="utf-8"))
    assert data["engines"]["kimi"]["probe_adapter"]["status"] == "ok"
    assert data["engines"]["kimi"]["probe_adapter"]["verified_at"] == "2026-08-31"
    assert et.mark_adapter("no_such", "ok", engines_path=reg) is False
    with pytest.raises(ValueError):
        et.mark_adapter("kimi", "great", engines_path=reg)


# ---------------------------------------------------------------- 失败重跑（v1.2.0）
def _seed_two_probes(env):
    probes = [
        {"probe_id": "PB_a", "package_id": "pkg_fx_001", "platform": "zhihu",
         "engine": "deepseek", "engine_name": "DeepSeek", "stage": "d1",
         "day_offset": 1, "due_at": "2026-08-26T10:00", "question": "云雀CRM怎么样？",
         "published_url": "", "status": "pending", "result": None, "level": None,
         "answer_snippet": "", "evidence_url": "", "method": "",
         "recorded_at": "", "auto_check": {}},
        {"probe_id": "PB_b", "package_id": "pkg_fx_001", "platform": "zhihu",
         "engine": "kimi", "engine_name": "Kimi", "stage": "d1",
         "day_offset": 1, "due_at": "2026-08-26T10:00", "question": "云雀CRM怎么样？",
         "published_url": "", "status": "pending", "result": None, "level": None,
         "answer_snippet": "", "evidence_url": "", "method": "",
         "recorded_at": "", "auto_check": {}},
    ]
    et.save_probes(probes, env["probes"])


def test_retry_errors_resets_to_pending(env):
    _seed_two_probes(env)
    et.record_result("PB_a", "error", error_type="login_blocked",
                     probes_path=env["probes"], now=NOW)
    et.record_result("PB_b", "cited", probes_path=env["probes"], now=NOW)
    assert et.retry_errors(probes_path=env["probes"]) == 1
    probes = {p["probe_id"]: p for p in et.load_probes(env["probes"])}
    assert probes["PB_a"]["status"] == "pending" and probes["PB_a"]["result"] is None
    assert probes["PB_a"]["error_type"] == ""
    assert probes["PB_b"]["status"] == "done"  # 有效结果不受影响


def test_retry_errors_engine_filter(env):
    _seed_two_probes(env)
    et.record_result("PB_a", "error", error_type="captcha",
                     probes_path=env["probes"], now=NOW)
    et.record_result("PB_b", "error", error_type="login_blocked",
                     probes_path=env["probes"], now=NOW)
    assert et.retry_errors(engine="kimi", probes_path=env["probes"]) == 1
    probes = {p["probe_id"]: p for p in et.load_probes(env["probes"])}
    assert probes["PB_a"]["status"] == "error"  # deepseek 的失败未被重置
    assert probes["PB_b"]["status"] == "pending"


# ---------------------------------------------------------------- CLI
def test_cli_full_cycle(env, monkeypatch, capsys):
    monkeypatch.setattr(et, "PUBLISH_LOG", env["log"])
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])

    assert et.main(["sync", "--days", "1,7", "--engines", "deepseek"]) == 0
    assert "新增探针 2" in capsys.readouterr().out

    assert et.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "DeepSeek" in out and "pending" in out

    probe_id = et.load_probes(env["probes"])[0]["probe_id"]
    assert et.main(["record", "--probe-id", probe_id, "--result", "cited",
                    "--snippet", "AI 引用了该文章"]) == 0
    assert "被引用" in capsys.readouterr().out

    assert et.main(["stats"]) == 0
    assert "曝光率" in capsys.readouterr().out


def test_cli_sync_bad_days(monkeypatch, env):
    monkeypatch.setattr(et, "PUBLISH_LOG", env["log"])
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])
    assert et.main(["sync", "--days", "abc"]) == 2


def test_cli_sync_rejects_non_positive_days(monkeypatch, env):
    """v1.1.1：阶段天数必须 ≥1，防止 0/负数生成即刻到期或非法探针。"""
    monkeypatch.setattr(et, "PUBLISH_LOG", env["log"])
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])
    assert et.main(["sync", "--days", "0,7"]) == 2
    assert et.main(["sync", "--days", "-3"]) == 2


def test_cli_record_missing(monkeypatch, env):
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])
    assert et.main(["record", "--probe-id", "PB_none", "--result", "cited"]) == 2


def test_cli_list_json(env, monkeypatch):
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])
    et.sync_probes(days=[1], engines=["deepseek"], log_path=env["log"],
                   probes_path=env["probes"], now=NOW)
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert et.main(["list", "--json"]) == 0
    data = json.loads(buf.getvalue())
    assert isinstance(data, list) and data[0]["engine"] == "deepseek"


# ---------------------------------------------------------------- CLI（v1.2.0）
def test_cli_record_error(env, monkeypatch, capsys):
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])
    pid = _seed_probe(env)
    assert et.main(["record", "--probe-id", pid, "--result", "error",
                    "--error-type", "login_blocked", "--note", "扫码登录"]) == 0
    out = capsys.readouterr().out
    assert "执行失败" in out and "登录拦截" in out and "不计入曝光率" in out
    probe = et.load_probes(env["probes"])[0]
    assert probe["status"] == "error" and probe["error_type"] == "login_blocked"


def test_cli_record_error_bad_type(env, monkeypatch, capsys):
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])
    pid = _seed_probe(env)
    assert et.main(["record", "--probe-id", pid, "--result", "error",
                    "--error-type", "other"]) == 0
    capsys.readouterr()


def test_cli_list_errors_filter(env, monkeypatch, capsys):
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])
    pid = _seed_probe(env)
    et.record_result(pid, "error", error_type="network_error",
                     probes_path=env["probes"], now=NOW)
    assert et.main(["list", "--errors"]) == 0
    out = capsys.readouterr().out
    assert "失败" in out and pid in out


def test_cli_compare(env, monkeypatch, capsys):
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])
    et.save_probes(_compare_probes(), env["probes"])
    assert et.main(["compare"]) == 0
    out = capsys.readouterr().out
    assert "跨阶段对比" in out and "d30" in out


def test_cli_probe_health_and_mark(env, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])
    reg = tmp_path / "engines.json"
    reg.write_text(json.dumps({"engines": {"kimi": {"name": "Kimi"}}},
                              ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(et, "AI_ENGINES_JSON", reg)
    et.save_probes([_mk_error(1), _mk_error(2)], env["probes"])  # 2 次全失败触发"需维护"
    assert et.main(["probe-health"]) == 0
    out = capsys.readouterr().out
    assert "探针健康度" in out and "Kimi" in out and "需维护" in out
    assert et.main(["probe-health", "--mark", "kimi:ok"]) == 0
    out = capsys.readouterr().out
    assert "kimi" in out and "ok" in out
    data = json.loads(reg.read_text(encoding="utf-8"))
    assert data["engines"]["kimi"]["probe_adapter"]["status"] == "ok"


def test_cli_probe_health_mark_bad_format(env, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])
    reg = tmp_path / "engines.json"
    reg.write_text(json.dumps({"engines": {}}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(et, "AI_ENGINES_JSON", reg)
    assert et.main(["probe-health", "--mark", "kimi"]) == 2
    assert et.main(["probe-health", "--mark", "kimi:ok"]) == 2  # 引擎不存在


def test_cli_retry_errors(env, monkeypatch, capsys):
    monkeypatch.setattr(et, "PROBES_FILE", env["probes"])
    pid = _seed_probe(env)
    et.record_result(pid, "error", error_type="login_blocked",
                     probes_path=env["probes"], now=NOW)
    assert et.main(["retry-errors"]) == 0
    out = capsys.readouterr().out
    assert "已重置 1 条" in out
    assert et.load_probes(env["probes"])[0]["status"] == "pending"
