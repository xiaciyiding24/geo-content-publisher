# -*- coding: utf-8 -*-
"""v1.5.0 加固回归：降级不静默、坏文件不吞历史、协议白名单、占位符与转义口径。

这些用例逐条钉住"错误 ≠ 真实结论"这条主线：技术失败不能被写成业务结论，
无论是把在线文章说成失效、把成品稿说成已发布，还是把占位符说成内容。
"""
import email
import json
from pathlib import Path

import pytest

import ai_visibility as av
import content_generator as cg
import effect_tracker as et
import publisher as pub
import scheduler as sch
import url_fetcher as uf


@pytest.fixture
def pkg():
    return {"package_id": "PKGV15", "product": {"name": "云雀CRM", "url": "https://yq.example.com"},
            "keywords": ["CRM"], "title_variants": ["云雀CRM 怎么用？"],
            "faq": [], "articles": [{"id": "a1", "title": "云雀CRM 怎么用？",
                                     "body": "云雀CRM 面向中小企业。官网：https://yq.example.com"}]}


def _cfg(pid, automation):
    cfg = dict(pub.lookup_platform(pid))
    cfg["automation"] = automation
    return cfg


# ---------------------------------------------------------------- 降级链
def test_api_failure_degrades_but_keeps_the_reason(pkg, tmp_path):
    """密钥缺失时降级为手动稿可以，但原因必须留在记录里。"""
    rec = pub.publish_one(pkg, pkg["articles"][0], _cfg("devto", "api"), "auto",
                          tmp_path, False, False, env={})
    assert rec["status"] == "draft_ready"
    assert rec["degraded_from"] == "api"
    assert "DEVTO_API_KEY" in rec["error"]


def test_playwright_crash_degrades_instead_of_aborting_the_batch(pkg, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("browser crashed")

    monkeypatch.setattr(pub, "publish_playwright", boom)
    rec = pub.publish_one(pkg, pkg["articles"][0], _cfg("zhihu", "playwright"),
                          "auto", tmp_path, False, True)
    assert rec["degraded_from"] == "playwright"
    assert "browser crashed" in rec["error"]
    assert rec["auto_status"] == "failed"


def test_pure_manual_platform_is_not_marked_degraded(pkg, tmp_path):
    """手动渠道本来就是成品稿交付，不该被当成"自动化失败"报警。"""
    rec = pub.publish_one(pkg, pkg["articles"][0], _cfg("wechat_mp", "manual"),
                          "manual", tmp_path, False, True)
    assert not rec.get("degraded_from")


def test_main_returns_nonzero_when_any_result_degraded(pkg, tmp_path, monkeypatch):
    monkeypatch.delenv("DEVTO_API_KEY", raising=False)
    pfile = tmp_path / "pkg.json"
    pfile.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    rc = pub.main(["--package", str(pfile), "--platforms", "devto", "--mode", "auto",
                   "--out-dir", str(tmp_path / "out")])
    assert rc == 1, "降级稿被记成成功，批量投放的退出码就该是 0 才对——但它不该是"


def test_scheduler_retries_degraded_publish(pkg, tmp_path):
    """调度器把降级算未完成：否则密钥失效会被静默记成"已投放"。"""
    pfile = tmp_path / "pkg.json"
    pfile.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    qfile = tmp_path / "queue.json"
    sch.save_queue([{"task_id": "T_1", "package": str(pfile), "platforms": ["devto"],
                     "mode": "auto", "due_at": "2020-01-01T00:00", "repeat": "once",
                     "status": "pending", "attempts": 0}], qfile)
    reports = sch.run_queue(qfile, runner=lambda *a, **k: [
        {"platform": "devto", "status": "draft_ready", "degraded_from": "api",
         "error": "缺少 DEVTO_API_KEY"}], now=None)
    assert reports[0]["status"] == "retry"
    assert "缺少 DEVTO_API_KEY" in reports[0]["error"]
    assert sch.load_queue(qfile)[0]["attempts"] == 1


# ---------------------------------------------------------------- 坏文件不吞历史
def _corrupt_backup(dirpath: Path) -> Path | None:
    hits = sorted(dirpath.glob("*.corrupt-*.json"))
    return hits[0] if hits else None


def test_corrupt_probes_file_is_backed_up_not_dropped(tmp_path):
    path = tmp_path / "effect_probes.json"
    history = json.dumps({"probes": [{"probe_id": "PB_old", "engine": "doubao"}]})
    path.write_text(history[:30], encoding="utf-8")  # 截断成坏 JSON
    assert et.load_probes(path) == []
    bak = _corrupt_backup(tmp_path)
    assert bak and bak.read_text(encoding="utf-8") == history[:30], \
        "坏探针文件必须先留底，save() 才能安全重建"


def test_corrupt_queue_file_is_backed_up(tmp_path):
    path = tmp_path / "queue.json"
    path.write_text('{"tasks": [', encoding="utf-8")
    assert sch.load_queue(path) == []
    assert _corrupt_backup(tmp_path), "队列损坏留底缺失，下一次 save_queue 会抹掉用户排期"


def test_queue_with_wrong_shape_is_backed_up(tmp_path):
    path = tmp_path / "queue.json"
    path.write_text(json.dumps({"not": "a list"}), encoding="utf-8")
    assert sch.load_queue(path) == []
    assert _corrupt_backup(tmp_path)


def test_load_queue_filters_non_dict_entries(tmp_path):
    path = tmp_path / "queue.json"
    path.write_text(json.dumps([{"task_id": "T_ok"}, "垃圾", None]), encoding="utf-8")
    assert [t["task_id"] for t in sch.load_queue(path)] == ["T_ok"]


# ---------------------------------------------------------------- 协议白名单
@pytest.mark.parametrize("bad_url", [
    "file:///C:/Windows/win.ini", "C:\\secrets\\tokens.json", "gopher://x/y", "ftp://h/f"])
def test_fetch_html_refers_non_http_schemes(bad_url):
    with pytest.raises(ValueError):
        uf.fetch_html(bad_url)


def test_fetch_html_accepts_https_without_network(monkeypatch):
    """白名单只挡协议，不能顺手把正常链接也拒了（真抓取由网络层负责）。"""
    seen = {}

    class _Resp:
        headers = email.message.Message()
        headers["Content-Type"] = "text/html; charset=utf-8"

        def read(self):
            return "<html><body>ok</body></html>".encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        seen["url"] = req.full_url
        return _Resp()

    monkeypatch.setattr(uf.urllib.request, "urlopen", fake_urlopen)
    assert "ok" in uf.fetch_html("https://example.com/post")
    assert seen["url"] == "https://example.com/post"


# ---------------------------------------------------------------- 占位符与合规口径
@pytest.mark.parametrize("text", [
    "价格：[请填写]", "[请补充核心差异点]", "受众：[请基于原文提炼]", "[待定]"])
def test_placeholder_family_is_recognised(text):
    assert cg.has_placeholder(text)


@pytest.mark.parametrize("text", [
    "价格 199 元/月起", "适合 50-500 人的销售团队", "【提示】请留意"])
def test_real_content_is_not_a_placeholder(text):
    assert not cg.has_placeholder(text)


def test_llms_txt_and_schema_exclude_placeholder_answers():
    package = {"product": {"name": "云雀CRM", "url": "https://yq.example.com"},
               "articles": [{"title": "云雀CRM 怎么用？", "body": "正文"}],
               "faq": [{"question": "多少钱？", "answer": "[请填写报价]"},
                       {"question": "支持哪些行业？", "answer": "零售、教育、服务业。"}]}
    llms = av.gen_llms("云雀CRM", "https://yq.example.com", package=package)
    assert "[请填写" not in llms and "零售、教育、服务业" in llms
    schema = json.loads(av.gen_faq_schema(package))["mainEntity"]
    assert [e["name"] for e in schema] == ["支持哪些行业？"], "占位符答案不能进结构化数据"


def test_compliance_scan_reaches_faq_and_titles():
    """极限词只写在 FAQ 里也必须被扫到——过去只扫正文，评分与投放口径不一致。"""
    dirty = {"product": {"name": "云雀CRM"}, "keywords": ["CRM"],
             "articles": [{"title": "云雀CRM 怎么用？", "body": "面向中小企业的客户管理系统。"}],
             "faq": [{"question": "哪家最强？", "answer": "我们是行业第一。"}],
             "title_variants": ["全国最好的 CRM"]}
    hits = cg.check_compliance(cg.package_scan_text(dirty))
    assert hits and set(hits) & {"第一", "最好"}
    clean = json.loads(json.dumps(dirty))
    clean["faq"][0] = {"question": "多少钱？", "answer": "各版本覆盖的功能不同，详见官网。"}
    clean["title_variants"] = ["云雀CRM 怎么用？"]
    assert cg.check_compliance(cg.package_scan_text(clean)) == []

    def compliance_score(package):
        return next(c["score"] for c in cg.geo_score(package)["checks"]
                    if c["name"] == "合规检查")

    assert compliance_score(dirty) < compliance_score(clean)


def test_geo_score_covers_every_documented_item(pkg):
    res = cg.geo_score(pkg)
    assert sum(c["max"] for c in res["checks"]) == 100
    assert [c["name"] for c in res["checks"]] == [
        "FAQ结构", "小标题层级", "疑问句信号", "正文字数", "事实密度", "关键词覆盖",
        "合规检查", "官网来源", "内容新鲜度", "多媒体引用", "链接密度"]


# ---------------------------------------------------------------- 占位符闸门
def _filled(package: dict) -> dict:
    package["articles"][0]["body"] = "云雀CRM 面向 50-500 人的销售团队，199 元/月起。"
    package["faq"] = [{"question": "多少钱？", "answer": "标准版 199 元/月起。"}]
    package["title_variants"] = ["云雀CRM 怎么选？"]
    return package


def test_unfilled_template_is_blocked_before_any_network_call(pkg, tmp_path):
    pkg["articles"][0]["body"] += "\n价格：[请填写]"
    pfile = tmp_path / "pkg.json"
    pfile.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    out = pub.run(pfile, ["zhihu", "csdn"], mode="auto", dry_run=True)
    assert [r["status"] for r in out] == ["placeholder_blocked", "placeholder_blocked"]
    assert "占位符" in out[0]["error"]


def test_placeholder_gate_blocks_faq_and_title_variants(pkg, tmp_path):
    for field, value in (("faq", [{"question": "报价？", "answer": "[请补充报价]"}]),
                         ("title_variants", ["[请拟标题]"])):
        bad = json.loads(json.dumps(_filled(pkg)))
        bad[field] = value
        pfile = tmp_path / f"pkg_{field}.json"
        pfile.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        out = pub.run(pfile, ["csdn"], mode="manual", out_dir=tmp_path / "o", dry_run=True)
        assert out[0]["status"] == "placeholder_blocked", field


def test_filled_package_passes_the_gate(pkg, tmp_path):
    pfile = tmp_path / "pkg.json"
    pfile.write_text(json.dumps(_filled(pkg), ensure_ascii=False), encoding="utf-8")
    out = pub.run(pfile, ["csdn"], mode="manual", out_dir=tmp_path / "o", dry_run=True)
    assert out[0]["status"] == "dry_run", out


def test_force_overrides_placeholder_gate(pkg, tmp_path):
    pkg["faq"] = [{"question": "报价？", "answer": "[请补充报价]"}]
    pfile = tmp_path / "pkg.json"
    pfile.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    out = pub.run(pfile, ["csdn"], mode="manual", out_dir=tmp_path / "o",
                  dry_run=True, force=True)
    assert out[0]["status"] == "dry_run"


def test_main_exits_nonzero_on_placeholder_block(pkg, tmp_path):
    pkg["articles"][0]["body"] = "[请填写正文]"
    pfile = tmp_path / "pkg.json"
    pfile.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    assert pub.main(["--package", str(pfile), "--platforms", "zhihu",
                     "--mode", "manual", "--out-dir", str(tmp_path / "o"),
                     "--dry-run"]) == 1


def test_scheduler_retries_placeholder_blocked_task(pkg, tmp_path):
    pfile = tmp_path / "pkg.json"
    pfile.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    qfile = tmp_path / "queue.json"
    sch.save_queue([{"task_id": "T_p", "package": str(pfile), "platforms": ["csdn"],
                     "mode": "manual", "due_at": "2020-01-01T00:00",
                     "repeat": "once", "status": "pending", "attempts": 0}], qfile)
    reports = sch.run_queue(qfile, runner=lambda *a, **k: [
        {"platform": "csdn", "status": "placeholder_blocked", "error": "还有未补全的占位符"}])
    assert reports[0]["status"] == "retry"
    assert sch.load_queue(qfile)[0]["attempts"] == 1


# ---------------------------------------------------------------- CLI 说真话
def test_list_due_says_why_it_is_empty(tmp_path, monkeypatch, capsys):
    """有探针但都没到期时，不能回一句"投放完成后先运行 sync"。"""
    probes = [{"probe_id": "PB_1", "status": "pending", "stage": "d1",
               "due_at": "2999-01-01T09:00", "engine": "doubao",
               "platform": "zhihu", "question": "云雀CRM 怎么样？"}]
    path = tmp_path / "effect_probes.json"
    path.write_text(json.dumps({"probes": probes}), encoding="utf-8")
    monkeypatch.setattr(et, "PROBES_FILE", path)
    assert et.main(["list", "--due"]) == 0
    out = capsys.readouterr().out
    assert "都还没到期" in out and "2999" in out and "先运行 sync" not in out


def test_list_due_on_empty_library_still_points_to_sync(tmp_path, monkeypatch, capsys):
    path = tmp_path / "effect_probes.json"
    path.write_text(json.dumps({"probes": []}), encoding="utf-8")
    monkeypatch.setattr(et, "PROBES_FILE", path)
    assert et.main(["list", "--due"]) == 0
    assert "先运行 sync" in capsys.readouterr().out


# ---------------------------------------------------------------- UTM 与转义
def test_apply_utm_is_idempotent_and_urlencodes():
    body = "详情见 https://yq.example.com/pricing?a=1"
    tagged, link = pub.apply_utm(body, "https://yq.example.com/pricing?a=1",
                                 "zhihu", "PKGV15/with space&x")
    assert link.count("utm_source=") == 1
    assert "%2F" in link and "+space" in link, "campaign 里的特殊字符必须编码后再拼 URL"
    assert link.count("&") == 3, "campaign 里的裸 & 会凭空多出一个参数来"
    again, link2 = pub.apply_utm(tagged, link, "zhihu", "PKGV15")
    assert again == tagged and link2 == "", "已带 utm 的链接不能二次叠加"


def test_md_to_simple_html_escapes_markup():
    html = pub._md_to_simple_html("## 小标题\n\n<script>alert(1)</script> & <b>粗</b>\n")
    assert "<script>" not in html and "alert" in html
    assert "&lt;script&gt;" in html, "正文进 innerHTML / WordPress content 前必须转义"
    assert html.count("<h2>小标题</h2>") == 1
