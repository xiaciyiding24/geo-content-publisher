# -*- coding: utf-8 -*-
"""v1.3.0 升级回归测试：智能选台 / GEO 评分 / 黄金时段 / 变体轮投闭环 /
boost 补投建议 / auto-check 并行 / url_fetcher 解压与编码嗅探。"""
import datetime as dt
import gzip as gzip_mod
import json
import zlib as zlib_mod

import pytest

import content_generator as cg
import effect_tracker as et
import scheduler as sc
import url_fetcher as uf

NOW = dt.datetime(2026, 8, 25, 12, 0, 0)


@pytest.fixture
def package(tmp_path):
    pkg = {"package_id": "pkg_v130",
           "articles": [{"id": "a_qa", "title": "T", "body": "正文" * 30}],
           "faq": [], "keywords": []}
    path = tmp_path / "pkg.json"
    path.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    return path


# ================================================================ 智能选台
def test_infer_product_tags_matches():
    assert set(cg.infer_product_tags("开源 API 网关", "开发者工具", ["网关"])) >= {"tech"}
    assert "b2b" in cg.infer_product_tags("客户管理系统", "企业 CRM", [])
    assert "consumer" in cg.infer_product_tags("美妆生活方式好物", "", [])
    assert cg.infer_product_tags("无名产品") == []


def test_recommend_platforms_ranks_by_engine_and_tags():
    # 大众消费品 + 目标豆包：简书（低风险+consumer）应居首
    rows = cg.recommend_platforms(product="小星好物", desc="面向大众的生活消费品类",
                                  keywords=["好物"], engines=["doubao"], top=5)
    assert rows[0]["platform"] == "jianshu"
    assert rows[0]["score"] >= rows[-1]["score"]
    assert rows[0]["engine_coverage"] == "1/1"
    assert any("目标引擎" in r for r in rows[0]["reasons"])


def test_recommend_platforms_top_n_and_registry_injection():
    with open(cg.PLATFORMS_JSON, encoding="utf-8") as f:
        full_reg = json.load(f)
    rows = cg.recommend_platforms(desc="开发者工具", registry=full_reg,
                                  engine_reg={"deepseek": {"name": "DeepSeek",
                                                          "channels": ["csdn"]}},
                                  top=2)
    assert len(rows) <= 2
    assert rows[0]["platform"] == "csdn"  # 引擎覆盖 + tech 亲和


def test_recommend_platforms_unknown_engines_skipped():
    # 未知引擎被过滤：不崩、覆盖记 0/0，仍可按基础分+类型亲和排序
    rows = cg.recommend_platforms(desc="企业服务", engines=["fake_ai"], top=3)
    assert rows and all(r["engine_coverage"] == "0/0" for r in rows)


def test_format_recommend_lists_and_combo():
    rows = cg.recommend_platforms(desc="企业 CRM 系统", top=3)
    text = cg.format_recommend(rows)
    assert "智能选台推荐" in text and "--platforms" in text


# ================================================================ GEO 内容评分
def _good_package():
    return {
        "package_id": "pkg_score",
        "product": {"name": "云雀CRM", "url": "https://yq.example.com"},
        "keywords": ["云雀CRM"],
        "faq": [{"question": f"Q{i}？", "answer": "A"} for i in range(6)],
        "articles": [{
            "id": "a_qa", "variant": "qa_article", "title": "云雀CRM怎么样？",
            "body": ("## 云雀CRM 是什么？\n云雀CRM 是一款客户管理系统，2026 年上线。\n\n"
                     "## 云雀CRM 适合谁？\n适合 50 人以下团队，价格每月 99 元。\n\n"
                     "## 云雀CRM 怎么开始用？\n访问官网 https://yq.example.com 注册，支持 14 天试用。\n\n"
                     "## 与同类相比差异？\n支持 3 种部署方式，上线 30 天无故障运行。")}],
    }


def test_geo_score_good_package():
    r = cg.geo_score(_good_package())
    assert r["total"] >= 70 and r["grade"] in ("A", "B")
    checks = {c["name"]: c for c in r["checks"]}
    assert checks["FAQ结构"]["score"] == 12  # v1.4.0 满分调整为 12
    assert checks["合规检查"]["score"] == 8  # v1.4.0 满分调整为 8
    assert checks["官网来源"]["score"] == 7  # v1.4.0 满分调整为 7


def test_geo_score_bad_package():
    pkg = {"product": {"name": "X", "url": ""}, "keywords": [],
           "faq": [], "articles": [{"id": "a", "title": "X", "body": "最佳产品。"}]}
    r = cg.geo_score(pkg)
    assert r["total"] < 60 and r["grade"] == "D"
    assert r["suggestions"]
    assert any("极限词" in c["detail"] for c in r["checks"])


def test_geo_score_check_names_and_bounds():
    r = cg.geo_score(_good_package())
    assert r["total"] == min(100, sum(c["score"] for c in r["checks"]))
    names = {c["name"] for c in r["checks"]}
    # v1.4.0 新增 3 个评分维度
    assert names == {"FAQ结构", "小标题层级", "疑问句信号", "正文字数",
                     "事实密度", "关键词覆盖", "合规检查", "官网来源",
                     "内容新鲜度", "多媒体引用", "链接密度"}


def test_cli_recommend_json(capsys):
    rc = cg.main(["recommend", "--product", "X", "--desc", "企业 CRM",
                  "--json", "--top", "3"])
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) <= 3
    assert rows[0]["score"] >= rows[-1]["score"]


def test_cli_score_exit_codes(tmp_path, capsys):
    good = tmp_path / "g.json"
    good.write_text(json.dumps(_good_package(), ensure_ascii=False), encoding="utf-8")
    assert cg.main(["score", str(good)]) == 0
    assert "GEO 内容评分" in capsys.readouterr().out

    bad = tmp_path / "b.json"
    bad.write_text(json.dumps({"product": {"name": "X", "url": ""}, "keywords": [],
                               "faq": [], "articles": [{"id": "a", "title": "X", "body": "短"}]},
                              ensure_ascii=False), encoding="utf-8")
    assert cg.main(["score", str(bad)]) == 1


# ================================================================ 黄金时段
def test_next_best_time_same_day_and_next_day():
    # zhihu 活跃时段 [10,12) [20,23)
    assert sc.next_best_time("zhihu", now=dt.datetime(2026, 8, 25, 8, 30)) \
        == dt.datetime(2026, 8, 25, 10, 0)
    assert sc.next_best_time("zhihu", now=dt.datetime(2026, 8, 25, 9, 59)) \
        == dt.datetime(2026, 8, 25, 10, 0)
    # 22:30 起扫，23 点不在 [20,23)，顺延至次日 10 点
    assert sc.next_best_time("zhihu", now=dt.datetime(2026, 8, 25, 22, 30)) \
        == dt.datetime(2026, 8, 26, 10, 0)


def test_next_best_time_in_window_returns_next_hour():
    # 10:30 处于窗口内，从 11:00 起扫 → 11:00 命中
    assert sc.next_best_time("zhihu", now=dt.datetime(2026, 8, 25, 10, 30)) \
        == dt.datetime(2026, 8, 25, 11, 0)


def test_next_best_time_no_windows_fallback():
    # github_pages 无 peak_hours，兜底下一个整点
    assert sc.next_best_time("github_pages", now=dt.datetime(2026, 8, 25, 8, 5)) \
        == dt.datetime(2026, 8, 25, 9, 0)


def test_add_best_tasks_one_per_platform_staggered(tmp_path, package):
    queue = tmp_path / "queue.json"
    tasks = sc.add_best_tasks(str(package), ["zhihu", "juejin", "toutiao"],
                              queue_path=queue, now=dt.datetime(2026, 8, 25, 8, 0))
    assert [len(t["platforms"]) for t in tasks] == [1, 1, 1]
    assert {t["platforms"][0] for t in tasks} == {"zhihu", "juejin", "toutiao"}
    dues = [dt.datetime.fromisoformat(t["due_at"]) for t in tasks]
    assert min(dues) == dt.datetime(2026, 8, 25, 10, 0)  # zhihu/juejin 首个黄金档
    for a, b in zip(dues, dues[1:]):
        assert (b - a).total_seconds() >= 2 * 3600  # 错峰 ≥2h
    assert sc.load_queue(queue) == tasks


def test_cli_add_best_and_best_time(package, tmp_path, monkeypatch, capsys):
    queue = tmp_path / "queue.json"
    monkeypatch.setattr(sc, "QUEUE_FILE", queue)
    assert sc.main(["add", "--package", str(package), "--platforms", "zhihu,csdn",
                    "--at", "best", "--stagger-hours", "3"]) == 0
    out = capsys.readouterr().out
    assert "黄金时段" in out and "2 个任务" in out
    assert len(sc.load_queue(queue)) == 2

    assert sc.main(["best-time", "--platforms", "zhihu,toutiao"]) == 0
    out = capsys.readouterr().out
    assert "知乎" in out and "头条号" in out and "黄金时段" in out


# ================================================================ 回测：变体闭环
def _probe(engine, platform, result, variant=""):
    return {"probe_id": f"PB_{engine[:4]}_{platform}_{result}_{variant}",
            "platform": platform, "engine": engine, "engine_name": engine,
            "stage": "d1", "day_offset": 1, "status": "done", "result": result,
            "level": et.RESULT_LEVELS[result], "variant": variant}


def test_sync_probe_carries_article_and_variant(tmp_path):
    pkg = {"package_id": "pkg_v", "product": {"name": "云雀CRM"},
           "keywords": ["云雀CRM"]}
    pkg_path = tmp_path / "pkg.json"
    pkg_path.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    log = tmp_path / "log.jsonl"
    rec = {"ts": "2026-08-25T10:00:00", "package_id": "pkg_v",
           "package_path": str(pkg_path), "platform": "csdn",
           "article_id": "a_list", "variant": "listicle", "content_hash": "h",
           "mode": "api", "status": "success", "url": "", "error": "", "note": ""}
    log.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
    probes_path = tmp_path / "p.json"
    et.sync_probes(days=[1], log_path=log, probes_path=probes_path, now=NOW)
    probes = et.load_probes(probes_path)
    assert probes
    assert all(p["variant"] == "listicle" and p["article_id"] == "a_list"
               for p in probes)


def test_stats_per_variant_bucket():
    probes = [_probe("doubao", "zhihu", "cited", "qa_article"),
              _probe("kimi", "zhihu", "not_found", "listicle")]
    stats = et.compute_stats(probes)
    assert stats["per_variant"]["qa_article"]["rate"] == 1.0
    assert stats["per_variant"]["listicle"]["rate"] == 0.0
    assert stats["per_variant"]["qa_article"]["total"] == 1


def test_format_summary_variant_compare_line():
    probes = [_probe("doubao", "zhihu", "cited", "qa_article"),
              _probe("kimi", "zhihu", "not_found", "listicle")]
    summary = et.format_summary(et.compute_stats(probes))
    assert "变体对比" in summary
    assert "qa_article" in summary and "listicle" in summary


# ================================================================ boost 补投建议
def test_boost_recommendations_priorities_and_channels():
    engines = {"doubao": {"name": "豆包", "channels": ["toutiao", "zhihu", "baijiahao"]},
               "kimi": {"name": "Kimi", "channels": ["zhihu", "sohu"]}}
    probes = [
        _probe("doubao", "toutiao", "not_found"),
        _probe("doubao", "zhihu", "not_found"),
        _probe("kimi", "zhihu", "cited"),
        {"probe_id": "PB_err", "platform": "zhihu", "engine": "wenxin",
         "engine_name": "文心", "stage": "d1", "day_offset": 1,
         "status": "error", "result": "error", "level": None,
         "error_type": "login_blocked", "variant": ""},
    ]
    res = et.boost_recommendations(probes, engines=engines)
    by = {r["engine"]: r for r in res["engines"]}
    assert by["doubao"]["priority"] == "high"           # 曝光率 0
    assert by["doubao"]["missing_channels"] == ["baijiahao"]  # 已投 toutiao/zhihu
    assert by["kimi"]["priority"] == "low"              # 100% 曝光
    assert "wenxin" not in by                           # 全失败引擎归 probe-health
    assert res["engines"][0]["engine"] == "doubao"      # high 排最前


def test_boost_medium_priority_on_partial_exposure():
    engines = {"deepseek": {"name": "DeepSeek",
                            "channels": ["zhihu", "csdn", "juejin"]}}
    probes = [_probe("deepseek", "zhihu", "cited"),
              _probe("deepseek", "zhihu", "not_found"),
              _probe("deepseek", "zhihu", "not_found")]
    res = et.boost_recommendations(probes, engines=engines)
    row = res["engines"][0]
    assert row["priority"] == "medium"
    assert row["rate"] == pytest.approx(0.3333, abs=1e-4)
    assert set(row["missing_channels"]) == {"csdn", "juejin"}


def test_boost_no_valid_samples_empty():
    res = et.boost_recommendations([], engines={"doubao": {"name": "豆包", "channels": []}})
    assert res["engines"] == []
    text = et.format_boost(res)
    assert "尚无有效回测样本" in text


def test_format_boost_output():
    engines = {"doubao": {"name": "豆包", "channels": ["toutiao", "zhihu"]}}
    probes = [_probe("doubao", "zhihu", "not_found")]
    text = et.format_boost(et.boost_recommendations(probes, engines=engines))
    assert "补投建议" in text and "HIGH" in text and "toutiao" in text


# ================================================================ auto-check 并行
def test_auto_check_concurrent_offline(monkeypatch, tmp_path):
    probes = {"probes": [
        {"probe_id": f"PB_{i}", "published_url": f"https://x.example.com/{i}",
         "status": "done", "result": "cited", "level": 3, "platform": "zhihu",
         "engine": "doubao", "engine_name": "豆包", "stage": "d1",
         "day_offset": 1, "variant": ""}
        for i in range(5)]}
    p = tmp_path / "p.json"
    p.write_text(json.dumps(probes, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(et, "_url_alive", lambda u: not u.endswith("/3"))
    res = et.auto_check(probes_path=p, workers=3)
    assert (res["checked"], res["urls"], res["alive"], res["dead"], res["unknown"]) == \
        (5, 5, 4, 1, 0)
    assert res["dead_urls"] == ["https://x.example.com/3"]
    data = et.load_probes(p)
    assert data[3]["auto_check"]["alive"] is False
    assert data[3]["auto_check"]["state"] == "dead"
    assert data[0]["auto_check"]["alive"] is True
    assert data[0]["auto_check"]["state"] == "alive"


def test_auto_check_injected_fetch_still_serial_safe(tmp_path):
    probes = {"probes": [
        {"probe_id": "PB_1", "published_url": "https://x.example.com/a",
         "status": "done", "result": "cited", "level": 3, "platform": "zhihu",
         "engine": "doubao", "engine_name": "豆包", "stage": "d1",
         "day_offset": 1, "variant": ""}]}
    p = tmp_path / "p.json"
    p.write_text(json.dumps(probes, ensure_ascii=False), encoding="utf-8")
    calls = []

    def fetch(url):
        calls.append(url)
        return True

    res = et.auto_check(probes_path=p, fetch=fetch, workers=4)
    assert res["alive"] == 1 and calls == ["https://x.example.com/a"]


# ================================================================ url_fetcher 解压/编码
def test_decompress_gzip_deflate_identity():
    raw = "中文内容测试".encode("utf-8")
    assert uf._decompress(gzip_mod.compress(raw), "gzip") == raw
    assert uf._decompress(zlib_mod.compress(raw), "deflate") == raw
    assert uf._decompress(raw, "") == raw
    assert uf._decompress(raw, "identity") == raw


def test_sniff_charset_meta_and_header_priority():
    html_gb = ("<html><head><meta charset='gb18030'></head>"
               "<body>ok</body></html>").encode("gb18030")
    assert uf._sniff_charset(html_gb, None) == "gb18030"
    assert uf._sniff_charset(html_gb, "utf-8") == "utf-8"  # HTTP 头优先
    assert uf._sniff_charset(b"<html></html>", None) is None


class _FakeHeaders(dict):
    def get_content_charset(self):
        return None


def _fake_response(raw: bytes, encoding: str = ""):
    class FakeResp:
        headers = _FakeHeaders(**({"Content-Encoding": encoding} if encoding else {}))

        def read(self):
            return raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    return FakeResp()


def test_fetch_html_handles_gzip(monkeypatch):
    html = ("<html><head><meta charset='utf-8'><title>压缩页</title></head>"
            "<body><p>" + "正文" * 30 + "</p></body></html>")
    captured = {}

    def fake_urlopen(req, timeout=0):
        captured["accept_enc"] = {k.lower(): v for k, v in req.header_items()}
        return _fake_response(gzip_mod.compress(html.encode("utf-8")), "gzip")

    monkeypatch.setattr(uf.urllib.request, "urlopen", fake_urlopen)
    got = uf.fetch_html("https://x.example.com/a")
    assert "压缩页" in got and "正文" in got
    assert "gzip" in captured["accept_enc"].get("accept-encoding", "")


def test_fetch_html_decodes_gb18030_via_meta(monkeypatch):
    html = ("<html><head><meta charset='gb18030'><title>中文站</title></head>"
            "<body><p>内容</p></body></html>")
    monkeypatch.setattr(uf.urllib.request, "urlopen",
                        lambda req, timeout=0: _fake_response(html.encode("gb18030")))
    got = uf.fetch_html("https://gb.example.com/")
    assert "中文站" in got
