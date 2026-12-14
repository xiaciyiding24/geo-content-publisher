# -*- coding: utf-8 -*-
"""publisher.py 回归测试（全离线：fake API 注入 + 临时目录）。"""
import datetime as dt
import json

import pytest

import publisher as pub


@pytest.fixture
def package(tmp_path):
    pkg = {
        "package_id": "pkg_test_001",
        "version": "1.0.0",
        "created_at": "2026-08-25T10:00:00",
        "source_mode": "new",
        "product": {"name": "云雀CRM", "url": "https://yq.example.com"},
        "keywords": ["云雀CRM", "客户管理"],
        "title_variants": ["云雀CRM怎么样？完整评测", "备选标题"],
        "articles": [
            {"id": "a_qa", "variant": "qa_article", "format": "markdown",
             "title": "云雀CRM怎么样？", "body": "## 是什么\n正文内容若干。"},
            {"id": "a_list", "variant": "listicle", "format": "markdown",
             "title": "5 个要点", "body": "列表文正文。"},
        ],
        "faq": [{"question": "多少钱？", "answer": "每月 99 元"}],
    }
    path = tmp_path / "pkg.json"
    path.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    return path, pkg


# ---------------------------------------------------------------- 注册表
def test_registry_loads_and_has_platforms():
    reg = pub.load_platforms()
    assert len(reg["cn"]) >= 8
    assert len(reg["global"]) >= 6


def test_lookup_platform_cn_and_global():
    assert pub.lookup_platform("zhihu")["name"] == "知乎(文章)"
    assert pub.lookup_platform("medium")["region"] == "global"
    assert pub.lookup_platform("no_such_platform") is None


def test_registry_rate_fields_present():
    reg = pub.load_platforms()
    for region in ("cn", "global"):
        for pid, cfg in reg[region].items():
            assert "min_interval_hours" in cfg, pid
            assert "daily_limit" in cfg, pid


# ---------------------------------------------------------------- AI 引擎解析
def test_load_engines_registry():
    engines = pub.load_engines()
    for eid in ("doubao", "deepseek", "chatgpt", "qianwen", "kimi",
                "wenxin", "yuanbao", "perplexity"):
        assert eid in engines
        assert engines[eid]["channels"]
        assert engines[eid]["probe_questions"]


def test_resolve_engine_platforms_single():
    platforms, unknown = pub.resolve_engine_platforms(["doubao"])
    assert platforms == ["toutiao", "zhihu", "baijiahao", "jianshu"]
    assert unknown == []


def test_resolve_engine_platforms_merge_dedup_and_unknown():
    platforms, unknown = pub.resolve_engine_platforms(["doubao", "wenxin", "fake_ai"])
    assert "zhihu" in platforms and platforms.count("zhihu") == 1  # 去重
    assert "baijiahao" in platforms
    assert unknown == ["fake_ai"]


def test_cli_engines_dry_run(package, tmp_path, monkeypatch, capsys):
    pkg_path, _ = package
    monkeypatch.setattr(pub, "PUBLISH_LOG", tmp_path / "log.jsonl")
    rc = pub.main(["--package", str(pkg_path), "--engines", "doubao", "--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "toutiao" in out and "zhihu" in out


def test_cli_no_platforms_resolved(package, monkeypatch):
    pkg_path, _ = package
    rc = pub.main(["--package", str(pkg_path), "--engines", "fake_ai"])
    assert rc == 2


# ---------------------------------------------------------------- 工具
def test_content_hash_stable_and_distinct():
    h1 = pub.content_hash("正文A")
    assert h1 == pub.content_hash("正文A")
    assert h1 != pub.content_hash("正文B")
    assert len(h1) == 16


def test_read_log_missing_file(tmp_path):
    assert pub.read_log(tmp_path / "nope.jsonl") == []


def test_read_log_corrupt_line_isolated(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text('{"a": 1}\n损坏行{"b": 2}\n', encoding="utf-8")
    assert pub.read_log(log) == [{"a": 1}]


def test_select_article_default_and_by_id(package):
    _, pkg = package
    assert pub.select_article(pkg, None)["id"] == "a_qa"
    assert pub.select_article(pkg, "a_list")["id"] == "a_list"
    with pytest.raises(ValueError):
        pub.select_article(pkg, "missing")
    with pytest.raises(ValueError):
        pub.select_article({"articles": []}, None)


def test_md_to_simple_html():
    html = pub._md_to_simple_html("# 大标题\n## 小节\n- 项目一\n普通段落 **加粗**")
    assert "<h1>大标题</h1>" in html
    assert "<h2>小节</h2>" in html
    assert "<li>项目一</li>" in html
    assert "<p>普通段落 加粗</p>" in html


# ---------------------------------------------------------------- 节奏控制
CFG = {"id": "zhihu", "daily_limit": 2, "min_interval_hours": 24}
NOW = dt.datetime(2026, 8, 25, 12, 0, 0)


def test_rate_limit_pass_when_empty():
    assert pub.check_rate_limit("zhihu", CFG, [], now=NOW) is None


def test_rate_limit_daily_cap():
    records = [{"platform": "zhihu", "status": "success", "ts": "2026-08-25T08:00:00"},
               {"platform": "zhihu", "status": "success", "ts": "2026-08-25T09:00:00"}]
    reason = pub.check_rate_limit("zhihu", CFG, records, now=NOW)
    assert reason and "今日上限" in reason


def test_rate_limit_interval():
    records = [{"platform": "zhihu", "status": "success", "ts": "2026-08-25T00:00:00"}]
    reason = pub.check_rate_limit("zhihu", CFG, records, now=NOW)
    assert reason and "距上次发布不足" in reason


def test_rate_limit_ignores_other_platform_and_failed():
    records = [{"platform": "csdn", "status": "success", "ts": "2026-08-25T11:00:00"},
               {"platform": "zhihu", "status": "failed", "ts": "2026-08-25T11:00:00"}]
    assert pub.check_rate_limit("zhihu", CFG, records, now=NOW) is None


def test_rate_limit_bad_timestamp_passes():
    records = [{"platform": "zhihu", "status": "success", "ts": "不是时间"}]
    assert pub.check_rate_limit("zhihu", CFG, records, now=NOW) is None


# ---------------------------------------------------------------- 手动兜底
def test_publish_manual_artifacts(package, tmp_path):
    _, pkg = package
    cfg = pub.lookup_platform("wechat_mp")
    res = pub.publish_manual(pkg, pkg["articles"][0], cfg, tmp_path)
    assert res["status"] == "draft_ready" and res["mode"] == "manual"
    article_md = tmp_path / "manual" / "wechat_mp" / pkg["package_id"] / "article.md"
    assert article_md.exists()
    content = article_md.read_text(encoding="utf-8")
    assert "云雀CRM怎么样？完整评测" in content  # 使用 title_variants 首项
    assert (article_md.parent / "instructions.txt").exists()
    assert (article_md.parent / "faq.txt").exists()


# ---------------------------------------------------------------- API 渠道
def test_publish_api_devto_success(package):
    _, pkg = package
    cfg = pub.lookup_platform("devto")
    calls = []

    def fake_post(url, headers, payload, timeout=30):
        calls.append((url, headers, payload))
        return {"url": "https://dev.to/x/test-post"}

    res = pub.publish_api(pkg, pkg["articles"][0], cfg, post_json=fake_post,
                          env={"DEVTO_API_KEY": "k123"})
    assert res["status"] == "success" and res["url"].startswith("https://dev.to")
    assert calls[0][1]["api-key"] == "k123"
    assert calls[0][2]["article"]["published"] is True


def test_publish_api_devto_missing_key(package):
    _, pkg = package
    cfg = pub.lookup_platform("devto")
    res = pub.publish_api(pkg, pkg["articles"][0], cfg, env={})
    assert res["status"] == "skipped" and "DEVTO_API_KEY" in res["error"]


def test_publish_api_devto_failure(package):
    _, pkg = package
    cfg = pub.lookup_platform("devto")
    res = pub.publish_api(pkg, pkg["articles"][0], cfg,
                          post_json=lambda *a, **k: {"error": "bad request"},
                          env={"DEVTO_API_KEY": "k"})
    assert res["status"] == "failed"


def test_publish_api_unknown_platform(package):
    _, pkg = package
    res = pub.publish_api(pkg, pkg["articles"][0], {"id": "zhihu"}, env={})
    assert res["status"] == "skipped"


# ---------------------------------------------------------------- 路由与降级
def test_publish_one_manual_platform(package, tmp_path):
    _, pkg = package
    cfg = pub.lookup_platform("wechat_mp")  # automation=manual
    res = pub.publish_one(pkg, pkg["articles"][0], cfg, mode="auto",
                          out_dir=tmp_path, auto_submit=False, headless=True)
    assert res["mode"] == "manual" and res["status"] == "draft_ready"


def test_publish_one_api_fallback_to_manual_without_key(package, tmp_path):
    _, pkg = package
    cfg = pub.lookup_platform("devto")
    res = pub.publish_one(pkg, pkg["articles"][0], cfg, mode="api",
                          out_dir=tmp_path, auto_submit=False, headless=True, env={})
    assert res["mode"] == "manual"
    assert "降级" in res["note"]


def test_publish_one_playwright_missing_falls_back(package, tmp_path, monkeypatch):
    """未安装 playwright 时 auto 模式应降级为手动成品稿而不是报错。"""
    import builtins
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("playwright"):
            raise ImportError("no playwright")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    _, pkg = package
    cfg = pub.lookup_platform("zhihu")  # automation=playwright
    res = pub.publish_one(pkg, pkg["articles"][0], cfg, mode="auto",
                          out_dir=tmp_path, auto_submit=False, headless=True)
    assert res["mode"] == "manual" and "降级" in res["note"]


# ---------------------------------------------------------------- run 主流程
def test_run_dry_run_no_side_effects(package, tmp_path):
    pkg_path, _ = package
    log = tmp_path / "log.jsonl"
    results = pub.run(pkg_path, ["zhihu", "csdn"], mode="auto",
                      out_dir=tmp_path / "out", dry_run=True, log_path=log)
    assert [r["status"] for r in results] == ["dry_run", "dry_run"]
    assert not log.exists()


def test_run_unknown_platform(package, tmp_path):
    pkg_path, _ = package
    results = pub.run(pkg_path, ["fake_platform"], dry_run=False,
                      out_dir=tmp_path / "out", log_path=tmp_path / "log.jsonl")
    assert results[0]["status"] == "unknown_platform"


def test_run_manual_mode_success_and_log(package, tmp_path):
    pkg_path, pkg = package
    log = tmp_path / "log.jsonl"
    results = pub.run(pkg_path, ["wechat_mp"], mode="manual",
                      out_dir=tmp_path / "out", log_path=log)
    assert results[0]["status"] == "draft_ready"
    records = pub.read_log(log)
    assert len(records) == 1
    assert records[0]["platform"] == "wechat_mp"
    assert records[0]["content_hash"] == pub.content_hash(pkg["articles"][0]["body"])


def test_run_duplicate_skipped_then_force(package, tmp_path):
    pkg_path, pkg = package
    log = tmp_path / "log.jsonl"
    first = pub.run(pkg_path, ["wechat_mp"], mode="manual",
                    out_dir=tmp_path / "out", log_path=log)
    assert first[0]["status"] == "draft_ready"
    # 手动把状态改为 success 模拟已发布
    records = pub.read_log(log)
    records[0]["status"] = "success"
    log.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records),
                   encoding="utf-8")
    second = pub.run(pkg_path, ["wechat_mp"], mode="manual",
                     out_dir=tmp_path / "out", log_path=log)
    assert second[0]["status"] == "duplicate_skipped"
    third = pub.run(pkg_path, ["wechat_mp"], mode="manual", force=True,
                    out_dir=tmp_path / "out", log_path=log)
    assert third[0]["status"] == "draft_ready"


def test_run_rate_limited(package, tmp_path):
    pkg_path, _ = package
    log = tmp_path / "log.jsonl"
    today = dt.datetime.now().strftime("%Y-%m-%d")
    records = [{"ts": f"{today}T08:00:00", "package_id": "other", "platform": "wechat_mp",
                "content_hash": "x", "status": "success"}]
    log.write_text(json.dumps(records[0], ensure_ascii=False) + "\n", encoding="utf-8")
    results = pub.run(pkg_path, ["wechat_mp"], mode="manual",
                      out_dir=tmp_path / "out", log_path=log)
    assert results[0]["status"] == "rate_limited"


def test_run_article_id_selection(package, tmp_path):
    pkg_path, pkg = package
    log = tmp_path / "log.jsonl"
    results = pub.run(pkg_path, ["wechat_mp"], mode="manual", article_id="a_list",
                      out_dir=tmp_path / "out", log_path=log)
    assert results[0]["article_id"] == "a_list"


def test_run_dedupes_duplicate_platforms(package, tmp_path):
    """v1.1.1：平台 id 重复传入时每平台只投放一次，不产生重复日志。"""
    pkg_path, _ = package
    log = tmp_path / "log.jsonl"
    results = pub.run(pkg_path, ["wechat_mp", "wechat_mp"], mode="manual",
                      out_dir=tmp_path / "out", log_path=log)
    assert [r["platform"] for r in results] == ["wechat_mp"]
    assert len(log.read_text(encoding="utf-8").strip().splitlines()) == 1


# ---------------------------------------------------------------- CLI
def test_cli_dry_run(package, tmp_path, monkeypatch, capsys):
    pkg_path, _ = package
    monkeypatch.setattr(pub, "PUBLISH_LOG", tmp_path / "log.jsonl")
    rc = pub.main(["--package", str(pkg_path), "--platforms", "zhihu", "--dry-run"])
    assert rc == 0
    assert "dry_run" in capsys.readouterr().out


def test_cli_missing_package(tmp_path):
    rc = pub.main(["--package", str(tmp_path / "nope.json"), "--platforms", "zhihu"])
    assert rc == 2


# ---------------------------------------------------------------- v1.3.0 注册表扩容
def test_registry_v130_expansion_25_platforms():
    reg = pub.load_platforms()
    cn_ids, global_ids = set(reg["cn"]), set(reg["global"])
    for pid in ("xiaohongshu", "weibo", "bilibili", "cnblogs", "oschina",
                "51cto", "tencent_cloud"):
        assert pid in cn_ids, pid
    for pid in ("reddit", "quora", "wordpress", "hackernews"):
        assert pid in global_ids, pid
    assert len(cn_ids) + len(global_ids) == 25
    # 全平台必备 tags（智能选台依赖）；peak_hours 可选但格式必须合法
    for region in ("cn", "global"):
        for pid, cfg in reg[region].items():
            assert isinstance(cfg.get("tags"), list) and cfg["tags"], pid
            for b, e in cfg.get("peak_hours") or []:
                assert 0 <= b < e <= 24, (pid, b, e)


def test_registry_wordpress_automation_api():
    cfg = pub.lookup_platform("wordpress")
    assert cfg["automation"] == "api" and cfg["region"] == "global"


def test_engine_channels_expanded_v130():
    engines = pub.load_engines()
    assert "cnblogs" in engines["deepseek"]["channels"]
    assert "oschina" in engines["deepseek"]["channels"]
    assert "reddit" in engines["chatgpt"]["channels"]
    assert "wordpress" in engines["perplexity"]["channels"]
    assert "tencent_cloud" in engines["yuanbao"]["channels"]
    # 豆包渠道口径稳定，不随扩容漂移
    assert engines["doubao"]["channels"] == ["toutiao", "zhihu", "baijiahao", "jianshu"]


# ---------------------------------------------------------------- v1.3.0 性能：日志索引
def test_build_log_index_only_success():
    records = [
        {"platform": "zhihu", "status": "success", "ts": "2026-08-25T10:00:00"},
        {"platform": "zhihu", "status": "failed", "ts": "2026-08-25T11:00:00"},
        {"platform": "csdn", "status": "success", "ts": "2026-08-25T12:00:00"},
    ]
    idx = pub.build_log_index(records)
    assert set(idx) == {"zhihu", "csdn"}
    assert len(idx["zhihu"]) == 1


def test_check_rate_limit_index_matches_records_verdict():
    cfg = {"min_interval_hours": 24, "daily_limit": 2}
    records = [{"platform": "zhihu", "status": "success", "ts": "2026-08-25T10:00:00"}]
    now = dt.datetime(2026, 8, 25, 20, 0)
    via_records = pub.check_rate_limit("zhihu", cfg, records=records, now=now)
    via_index = pub.check_rate_limit("zhihu", cfg, index=pub.build_log_index(records), now=now)
    assert via_records == via_index and via_index is not None


def test_check_rate_limit_daily_limit_via_index():
    cfg = {"min_interval_hours": 1, "daily_limit": 2}
    records = [{"platform": "zhihu", "status": "success", "ts": f"2026-08-25T{h}:00:00"}
               for h in (8, 9, 10)]
    err = pub.check_rate_limit("zhihu", cfg, index=pub.build_log_index(records),
                               now=dt.datetime(2026, 8, 25, 12, 0))
    assert err and "上限" in err


# ---------------------------------------------------------------- v1.3.0 UTM 追踪
def test_apply_utm_replaces_product_url():
    body = "详见 https://yq.example.com 了解更多。"
    new_body, tagged = pub.apply_utm(body, "https://yq.example.com", "zhihu", "pkg_abc_20260831")
    assert tagged == ("https://yq.example.com?utm_source=zhihu"
                      "&utm_medium=geo&utm_campaign=pkg_abc_20260831")
    assert tagged in new_body and new_body.startswith("详见")


def test_apply_utm_query_url_uses_ampersand():
    url = "https://yq.example.com?a=1"
    _, tagged = pub.apply_utm(f"看 {url}", url, "csdn", "p1")
    assert "utm_source=csdn" in tagged
    assert tagged.startswith("https://yq.example.com?a=1&")


def test_apply_utm_url_absent_returns_untouched():
    body, tagged = pub.apply_utm("正文没有链接", "https://x.example.com", "zhihu", "p")
    assert body == "正文没有链接" and tagged == ""


# ---------------------------------------------------------------- v1.3.0 WordPress API
def test_publish_api_wordpress_success(package):
    calls = []

    def fake_post(url, headers, payload):
        calls.append((url, headers, payload))
        return {"link": "https://blog.example.com/?p=101", "id": 101}

    _, pkg = package
    cfg = pub.lookup_platform("wordpress")
    res = pub.publish_api(pkg, pkg["articles"][0], cfg, post_json=fake_post,
                          env={"WORDPRESS_SITE": "https://blog.example.com",
                               "WORDPRESS_USER": "admin",
                               "WORDPRESS_APP_PASSWORD": "xxxx xxxx"})
    assert res["status"] == "success" and res["url"].startswith("https://blog.example.com")
    url, headers, payload = calls[0]
    assert url == "https://blog.example.com/wp-json/wp/v2/posts"
    assert headers["Authorization"].startswith("Basic ")
    assert payload["status"] == "publish" and payload["title"]


def test_publish_api_wordpress_missing_env(package):
    _, pkg = package
    res = pub.publish_api(pkg, pkg["articles"][0], pub.lookup_platform("wordpress"),
                          post_json=lambda *a: {}, env={})
    assert res["status"] == "skipped" and "WORDPRESS" in res["error"]


# ---------------------------------------------------------------- v1.3.0 并行投放
def test_run_parallel_workers_result_order_and_log(package, tmp_path):
    pkg_path, _ = package
    log = tmp_path / "log.jsonl"
    platforms = ["wechat_mp", "github_pages", "csdn", "juejin"]
    results = pub.run(pkg_path, platforms, mode="manual", out_dir=tmp_path / "out",
                      workers=3, log_path=log)
    # 结果必须按平台输入顺序返回，且全部落日志
    assert [r["platform"] for r in results] == platforms
    assert all(r["status"] == "draft_ready" for r in results)
    assert len(log.read_text(encoding="utf-8").strip().splitlines()) == 4


def test_run_browser_platforms_execute_with_workers(package, tmp_path, monkeypatch):
    executed = []

    def fake_publish_one(pkg, article, cfg, mode="auto", out_dir=None,
                         auto_submit=False, headless=False, post_json=None, env=None):
        executed.append(cfg["id"])
        return {"mode": "manual", "status": "draft_ready", "url": "",
                "error": "", "note": ""}

    monkeypatch.setattr(pub, "publish_one", fake_publish_one)
    log = tmp_path / "log.jsonl"
    results = pub.run(package[0], ["csdn", "wechat_mp", "juejin"], mode="auto",
                      workers=4, out_dir=tmp_path / "out", log_path=log)
    assert sorted(executed) == ["csdn", "juejin", "wechat_mp"]
    assert all(r["status"] == "draft_ready" for r in results)


# ---------------------------------------------------------------- v1.3.0 变体轮投
def test_run_rotate_variants_assignment(package, tmp_path):
    pkg_path, _ = package  # articles = [a_qa, a_list]
    results = pub.run(pkg_path, ["wechat_mp", "github_pages", "csdn"], mode="manual",
                      rotate_variants=True, out_dir=tmp_path / "out",
                      log_path=tmp_path / "log.jsonl")
    assert [r["article_id"] for r in results] == ["a_qa", "a_list", "a_qa"]
    assert [r["variant"] for r in results] == ["qa_article", "listicle", "qa_article"]


def test_run_without_rotate_uses_first_article(package, tmp_path):
    results = pub.run(package[0], ["wechat_mp", "github_pages"], mode="manual",
                      out_dir=tmp_path / "out", log_path=tmp_path / "log.jsonl")
    assert {r["article_id"] for r in results} == {"a_qa"}


def test_dry_run_plan_includes_rotated_article(package, tmp_path):
    results = pub.run(package[0], ["wechat_mp", "github_pages"], mode="manual",
                      dry_run=True, rotate_variants=True, log_path=tmp_path / "log.jsonl")
    assert "article=a_qa" in results[0]["plan"]
    assert "article=a_list" in results[1]["plan"]


def test_run_utm_flag_recorded(package, tmp_path):
    pkg_path, pkg = package
    pkg["articles"][0]["body"] = f"详见 {pkg['product']['url']} 了解。"
    p2 = tmp_path / "pkg_utm.json"
    p2.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    log = tmp_path / "log.jsonl"
    pub.run(p2, ["wechat_mp"], mode="manual", utm=True,
            out_dir=tmp_path / "out", log_path=log)
    rec = json.loads(log.read_text(encoding="utf-8").strip())
    assert rec["utm"] is True
    assert "utm_source=wechat_mp" in rec["utm_url"]


def test_run_no_utm_flag_keeps_record_clean(package, tmp_path):
    log = tmp_path / "log.jsonl"
    pub.run(package[0], ["wechat_mp"], mode="manual",
            out_dir=tmp_path / "out", log_path=log)
    rec = json.loads(log.read_text(encoding="utf-8").strip())
    assert "utm" not in rec
