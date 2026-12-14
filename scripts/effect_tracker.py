#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GEO 投放效果回测跟踪器。

投放完毕后按阶段（默认次日/一周/一月，可自定义）生成回测探针：
向目标 AI 平台（豆包/DeepSeek/GPT/千问…）提问预设问题，检查产品是否被
提及或引用，录入结果后可在对话框查看统计，或调用 report_builder 生成
Word/Excel/PPT 图文报告。

回测判定口径（由 Agent 向 AI 平台实际提问后录入，脚本不编造结果）：
  cited      回答中出现产品且带来源链接/明确引用      3 分
  mentioned  回答中提到产品名但无引用链接              2 分
  partial    间接提及（如出现在对比列表/相关推荐中）    1 分
  not_found  完全未提及（AI 正常作答但确实没提到）      0 分
  error      执行失败（登录拦截/JS 输入失败/网络不通等），
             不计入曝光率与综合得分，修复适配后可 retry-errors 重跑

用法:
    python effect_tracker.py sync --days 1,7,30 [--engines deepseek,doubao]
    python effect_tracker.py list [--due] [--errors] [--json]
    python effect_tracker.py record --probe-id PB_xxx --result cited --snippet "..." --url ...
    python effect_tracker.py record --probe-id PB_xxx --result error --error-type login_blocked
    python effect_tracker.py retry-errors [--engine kimi]
    python effect_tracker.py compare [--json]
    python effect_tracker.py probe-health [--json] [--mark kimi:ok]
    python effect_tracker.py boost [--json]      # v1.3.0 曝光缺口补投建议
    python effect_tracker.py auto-check
    python effect_tracker.py stats [--json]
    python effect_tracker.py report --format all [--out-dir DIR] [--title T]
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
sys.dont_write_bytecode = True  # 交付包禁止生成 .pyc 字节码缓存
import urllib.request
import uuid
from pathlib import Path
from typing import Callable, Optional

try:
    import runtime_paths as rp
except ImportError:  # 以脚本方式直接执行时 scripts/ 不在 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import runtime_paths as rp

SKILL_ROOT = rp.SKILL_ROOT
PROBES_FILE = rp.probes_file()
PUBLISH_LOG = rp.publish_log()
AI_ENGINES_JSON = rp.registry("ai_engines.json")

DEFAULT_DAYS = [1, 7, 30]
RESULT_LEVELS = {"cited": 3, "mentioned": 2, "partial": 1, "not_found": 0}
RESULT_LABELS = {"cited": "被引用（带来源）", "mentioned": "被提及",
                 "partial": "间接提及", "not_found": "未提及", "error": "执行失败"}
# 执行失败：平台强约束导致的自动化提问失败，与"真实未提及"严格区分，不进曝光率分母
ERROR_RESULT = "error"
ERROR_TYPES = {
    "login_blocked": "登录拦截",
    "captcha": "人机验证拦截",
    "js_input_failed": "JS 输入失败",
    "page_redirect": "页面跳转/前端改版",
    "page_anomaly": "页面结构异常",
    "network_error": "网络不通/超时",
    "other": "其他执行异常",
}
ADAPTER_STATUSES = {"ok", "degraded", "broken"}  # 探针适配状态（probe-health --mark 写入）
ADAPTER_REVIEW_DAYS = 30  # 探针适配信息超过该天数未复核时给出维护提醒
# 可生成探针的发布状态：已发布成功 / 浏览器已填写待确认 / 手动成品稿就绪（人工发布后用 log-publish 回填）
PUBLISH_OK_STATUSES = {"success", "needs_confirm", "draft_ready"}


def error_label(error_type: str) -> str:
    """执行失败类型的中文标签，未知类型兜底为"其他执行异常"。"""
    return ERROR_TYPES.get(error_type or "other", ERROR_TYPES["other"])


# ---------------------------------------------------------------- 读写
def load_probes(probes_path: Optional[Path] = None) -> list[dict]:
    path = probes_path or PROBES_FILE
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        probes = data.get("probes", []) if isinstance(data, dict) else []
        return probes if isinstance(probes, list) else []
    except (json.JSONDecodeError, UnicodeDecodeError):
        # 解析失败不能静默返回 []：紧接着的 save_probes 会用它覆盖整份历史，
        # 用户全部回测记录就此蒸发。改为先把坏文件挪开再从零开始。
        bad = rp.backup_corrupt(path)
        if bad:
            print(f"[WARN] 探针文件损坏，已备份为 {bad.name} 并重建空探针集",
                  file=sys.stderr)
        else:
            print(f"[WARN] 探针文件损坏且无法备份（{path}），本次以空探针集运行",
                  file=sys.stderr)
        return []


def save_probes(probes: list[dict], probes_path: Optional[Path] = None) -> None:
    path = probes_path or PROBES_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"probes": probes}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(path)


def load_engines() -> dict:
    with open(AI_ENGINES_JSON, encoding="utf-8") as f:
        return json.load(f).get("engines", {})


def _read_publish_log(log_path: Optional[Path] = None) -> list[dict]:
    path = log_path or PUBLISH_LOG
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
            if rec.get("status") in PUBLISH_OK_STATUSES:
                records.append(rec)
        except json.JSONDecodeError:
            continue
    return records


def _product_from_package(package_path: str) -> tuple[str, str]:
    """返回 (产品名, 关键词)；读取失败时用 package_id 兜底。"""
    try:
        pkg = json.loads(Path(package_path).read_text(encoding="utf-8"))
        name = (pkg.get("product") or {}).get("name") or pkg.get("package_id", "产品")
        kws = pkg.get("keywords") or []
        # kws[0] 恒为产品名（build_keywords 放在首位），提问要用的是第一个真实关键词
        kw = kws[1] if len(kws) > 1 else (kws[0] if kws else name)
        return name, kw
    except (OSError, json.JSONDecodeError):
        return "产品", "产品"


def _engines_for_platform(platform: str, engine_registry: Optional[dict] = None) -> list[str]:
    """平台被哪些引擎的渠道覆盖。可传入已加载注册表避免逐条重读文件（v1.3.0 性能）。"""
    engines = engine_registry if engine_registry is not None else load_engines()
    return [eid for eid, cfg in engines.items()
            if platform in cfg.get("channels", [])]


def _make_question(engine_cfg: dict, product: str, kw: str, query: str = "") -> str:
    """生成探针提问。query 来自内容包 targeting 的场景提问词，优先于引擎通用模板。"""
    tpl = query or (engine_cfg.get("probe_questions") or ["{product}怎么样？"])[0]
    try:
        return tpl.format(product=product, kw=kw)
    except (KeyError, IndexError):
        return f"{product}怎么样？"


def _targeting_from_package(package_path: str) -> dict:
    """读取内容包里的受众/场景维度；缺字段或读失败时返回空结构（老包兼容）。"""
    empty = {"audiences": [], "scenarios": [], "campaign_id": ""}
    try:
        pkg = json.loads(Path(package_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return empty
    tgt = pkg.get("targeting") or {}
    if not isinstance(tgt, dict):
        return empty
    return {
        "audiences": tgt.get("audiences") or [],
        "scenarios": tgt.get("scenarios") or [],
        "campaign_id": str(tgt.get("campaign_id") or ""),
    }


def _dim_pair(item, index: int) -> tuple[str, str]:
    """受众/场景既可能是字符串也可能是dict，统一成 (id, name)。"""
    if isinstance(item, dict):
        return str(item.get("id") or ""), str(item.get("name") or item.get("id") or "")
    name = str(item or "")
    return f"dim_{index + 1}", name


# ---------------------------------------------------------------- 同步探针
def sync_probes(days: Optional[list[int]] = None, engines: Optional[list[str]] = None,
                log_path: Optional[Path] = None, probes_path: Optional[Path] = None,
                now: Optional[_dt.datetime] = None,
                target_pairs: Optional[list[dict]] = None,
                campaign_id: str = "",
                package_ids: Optional[set[str]] = None) -> dict:
    """从发布日志生成回测探针（幂等：同 包+平台+引擎+阶段 不重复创建）。

    v1.3.0 性能：引擎注册表单次加载、内容包按路径缓存、平台->引擎映射复用，
    大日志量下由 每记录×重读文件 降为单次读+内存查表；探针新增
    article_id/variant 字段，回测统计可按内容变体对比（A/B 轮投闭环）。
    v1.6.0 去重键在受众/场景存在时扩展为 包+平台+引擎+阶段+受众+场景，
    老探针（无受众/场景）仍用原 4 元组，历史口径不变。
    """
    days = sorted(set(days or DEFAULT_DAYS))
    now = now or _dt.datetime.now()
    probes = load_probes(probes_path)
    existing = set()
    for p in probes:
        aid, sid = str(p.get("audience") or ""), str(p.get("scenario") or "")
        dim = (aid, sid) if (aid or sid) else ()
        existing.add((p.get("package_id"), p.get("platform"), p.get("engine"),
                      p.get("stage")) + dim)
    engine_reg = load_engines()
    platform_engines_cache: dict[str, list[str]] = {}
    package_cache: dict[str, tuple[str, str]] = {}
    targeting_cache: dict[str, dict] = {}
    created = 0

    for rec in _read_publish_log(log_path):
        if package_ids is not None and str(rec.get("package_id", "")) not in package_ids:
            continue
        platform = rec.get("platform", "")
        if platform not in platform_engines_cache:
            platform_engines_cache[platform] = engines or _engines_for_platform(platform, engine_reg)
        target_engines = platform_engines_cache[platform]
        pkg_path = rec.get("package_path", "")
        if pkg_path not in package_cache:
            package_cache[pkg_path] = _product_from_package(pkg_path)
        product, kw = package_cache[pkg_path]
        if not product or product == "产品":
            product = rec.get("package_id", "产品")
            kw = product
        if pkg_path not in targeting_cache:
            targeting_cache[pkg_path] = _targeting_from_package(pkg_path)
        tgt = targeting_cache[pkg_path]
        audiences = tgt["audiences"]
        scenarios = tgt["scenarios"]
        # 受众×场景×提问词组成维度对；老内容包没有 targeting 时退化成单个空对，
        # 生成的探针与旧版完全一致（相同 4 元组去重键），不破坏历史口径。
        pairs: list[tuple[str, str, str, str, str]] = []
        if target_pairs:
            # 闭环战役显式指定维度对：受众/场景 id 与 campaign 配置一致，
            # 多次 sync 的去重键稳定，不会因内容包里的不同命名重复生成探针。
            for d in target_pairs:
                pairs.append((str(d.get("audience", "")), str(d.get("audience_name", "")),
                              str(d.get("scenario", "")), str(d.get("scenario_name", "")),
                              str(d.get("query", ""))))
        elif scenarios:
            for si, sc in enumerate(scenarios):
                sid, sname = _dim_pair(sc, si)
                queries = (sc.get("queries") or [""]) if isinstance(sc, dict) else [""]
                for q in queries:
                    ai = len(pairs) % max(1, len(audiences))
                    aid, aname = _dim_pair(audiences[ai], ai) if audiences else ("", "")
                    pairs.append((aid, aname, sid, sname, str(q)))
        elif audiences:
            for ai, a in enumerate(audiences):
                aid, aname = _dim_pair(a, ai)
                pairs.append((aid, aname, "", "", ""))
        if not pairs:
            pairs.append(("", "", "", "", ""))
        try:
            base_dt = _dt.datetime.fromisoformat(str(rec.get("ts", "")))
        except ValueError:
            base_dt = now

        for eidx, eid in enumerate(target_engines):
            ecfg = engine_reg.get(eid)
            if ecfg is None:
                continue
            for dayi, day in enumerate(days):
                stage = f"d{day}"
                aid, aname, sid, sname, query = pairs[(eidx * len(days) + dayi) % len(pairs)]
                dim_key = (aid, sid) if (aid or sid) else ()
                key = (rec.get("package_id"), platform, eid, stage) + dim_key
                if key in existing:
                    continue
                existing.add(key)
                question = _make_question(ecfg, product, kw, query)
                probes.append({
                    "probe_id": f"PB_{uuid.uuid4().hex[:8]}",
                    "created_at": now.isoformat(timespec="seconds"),
                    "package_id": rec.get("package_id", ""),
                    "platform": platform,
                    "article_id": rec.get("article_id", ""),
                    "variant": rec.get("variant", ""),
                    "campaign_id": campaign_id or tgt["campaign_id"],
                    "audience": aid,
                    "audience_name": aname,
                    "scenario": sid,
                    "scenario_name": sname,
                    "query": query,
                    "engine": eid,
                    "engine_name": ecfg.get("name", eid),
                    "stage": stage,
                    "day_offset": day,
                    "due_at": (base_dt + _dt.timedelta(days=day)).isoformat(timespec="minutes"),
                    "question": question,
                    "published_url": rec.get("url", ""),
                    "status": "pending",
                    "result": None,
                    "level": None,
                    "error_type": "",
                    "error_note": "",
                    "answer_snippet": "",
                    "evidence_url": "",
                    "method": "",
                    "recorded_at": "",
                    "auto_check": {},
                })
                created += 1

    save_probes(probes, probes_path)
    return {"created": created, "total": len(probes), "days": days}


# ---------------------------------------------------------------- 查询与录入
def due_probes(probes: list[dict], now: Optional[_dt.datetime] = None) -> list[dict]:
    now = now or _dt.datetime.now()
    out = []
    broken: list[str] = []
    for p in probes:
        if p.get("status") != "pending":
            continue
        try:
            due = _dt.datetime.fromisoformat(str(p.get("due_at", "")))
        except ValueError:
            broken.append(str(p.get("probe_id", "?")))
            continue
        if due <= now:
            out.append(p)
    if broken:
        # 到期时间读不出来的探针永远不会出现在 --due 里，回测就悄悄漏了这一段。
        print(f"[WARN] {len(broken)} 个待回测探针的 due_at 无法解析，已跳过："
              f"{', '.join(broken[:8])}{'…' if len(broken) > 8 else ''}", file=sys.stderr)
    return out


def record_result(probe_id: str, result: str, snippet: str = "", url: str = "",
                  method: str = "manual", error_type: str = "", note: str = "",
                  probes_path: Optional[Path] = None,
                  now: Optional[_dt.datetime] = None) -> Optional[dict]:
    """录入回测结果。result=error 表示执行失败（不计入曝光率），需附 error_type。

    对同一条探针重复录入会覆盖旧结果：执行失败修复适配后重跑，
    可直接用四级结果覆盖 error 记录（error_type/error_note 随之清空）。
    """
    if result != ERROR_RESULT and result not in RESULT_LEVELS:
        raise ValueError(f"result 仅支持 {list(RESULT_LEVELS) + [ERROR_RESULT]}")
    if result == ERROR_RESULT:
        error_type = error_type or "other"
        if error_type not in ERROR_TYPES:
            raise ValueError(f"error_type 仅支持 {list(ERROR_TYPES)}")
    probes = load_probes(probes_path)
    for p in probes:
        if p.get("probe_id") == probe_id:
            if result == ERROR_RESULT:
                p["status"] = "error"
                p["result"] = ERROR_RESULT
                p["level"] = None
                p["error_type"] = error_type
                p["error_note"] = note
            else:
                p["status"] = "done"
                p["result"] = result
                p["level"] = RESULT_LEVELS[result]
                p["error_type"] = ""
                p["error_note"] = ""
            p["answer_snippet"] = snippet
            p["evidence_url"] = url
            p["method"] = method
            p["recorded_at"] = (now or _dt.datetime.now()).isoformat(timespec="seconds")
            save_probes(probes, probes_path)
            return p
    return None


def retry_errors(engine: Optional[str] = None, probes_path: Optional[Path] = None) -> int:
    """把执行失败的探针重置回 pending，供修复探针适配后重新提问。返回重置条数。"""
    probes = load_probes(probes_path)
    reset = 0
    for p in probes:
        if p.get("status") != "error" and p.get("result") != ERROR_RESULT:
            continue
        if engine and p.get("engine") != engine:
            continue
        p["status"] = "pending"
        p["result"] = None
        p["level"] = None
        p["error_type"] = ""
        p["error_note"] = ""
        p["answer_snippet"] = ""
        p["evidence_url"] = ""
        p["method"] = ""
        p["recorded_at"] = ""
        reset += 1
    if reset:
        save_probes(probes, probes_path)
    return reset


DEAD_CODES = frozenset({404, 410, 451})


def _url_alive(url: str) -> Optional[bool]:
    """链接状态探测：True=仍可访问，False=服务端明确回了 404/410/451（真删除），
    None=判不了（超时/DNS/连接被拒/风控 403/限流 429/5xx/非 http 链接）。

    None 绝不能折叠成 False：这个函数的输出会被持久化进探针，再进 Word/Excel 报告，
    一次断网就把全部已发布文章写成"已失效"，用户据此删稿重投才是真正的损失。
    403/429 也必须是 None——知乎/头条一类站点对无 Cookie 的探测请求默认回 403，
    把它当成"文章已失效"会系统性地误伤全部投放结果。
    """
    import urllib.error
    if not str(url).startswith(("http://", "https://")):
        return None
    req = urllib.request.Request(url, method="GET",
                                 headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status < 400  # 3xx 已被 urlopen 跟随，落到这里只剩 2xx
    except urllib.error.HTTPError as exc:
        return False if exc.code in DEAD_CODES else None
    except Exception:  # noqa: BLE001 超时/连接重置/DNS/TLS 均属"判不了"
        return None


def auto_check(probes_path: Optional[Path] = None,
               fetch: Optional[Callable[[str], Optional[bool]]] = None,
               now: Optional[_dt.datetime] = None,
               workers: int = 8) -> dict:
    """自动检查已发布文章链接是否仍然在线（三态：在线/失效/未能确认）。

    v1.3.0 性能：默认走线程池并发探测（workers=8，单链接 15s 超时下批量链接
    检查由串行累加变为近似最慢一条的耗时）；注入 fetch（测试）或 workers<=1
    时保持串行。
    v1.5.0 校正：探测异常记 unknown 而不是 dead——执行失败不等于真实失效。
    """
    probes = load_probes(probes_path)
    ts = (now or _dt.datetime.now()).isoformat(timespec="seconds")
    urls: list[str] = []
    seen: set[str] = set()
    for p in probes:
        url = p.get("published_url", "")
        if url and url not in seen:
            seen.add(url)
            urls.append(url)

    checker = fetch or _url_alive
    if fetch is not None or workers <= 1 or len(urls) <= 1:
        state_map = {u: _safe_check(checker, u) for u in urls}
    else:
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {u: pool.submit(_safe_check, checker, u) for u in urls}
            state_map = {u: f.result() for u, f in futures.items()}

    checked = alive = dead = unknown = 0
    for p in probes:
        url = p.get("published_url", "")
        if not url:
            continue
        ok = state_map.get(url)  # None = 未能确认
        p["auto_check"] = {"checked_at": ts, "alive": ok,
                           "state": {True: "alive", False: "dead"}.get(ok, "unknown")}
        checked += 1
        if ok is True:
            alive += 1
        elif ok is False:
            dead += 1
        else:
            unknown += 1
    save_probes(probes, probes_path)
    return {"checked": checked, "urls": len(urls), "alive": alive, "dead": dead,
            "unknown": unknown,
            "alive_urls": sorted(u for u, ok in state_map.items() if ok is True),
            "dead_urls": sorted(u for u, ok in state_map.items() if ok is False),
            "unknown_urls": sorted(u for u, ok in state_map.items() if ok is None)}


def _safe_check(checker: Callable[[str], Optional[bool]], url: str) -> Optional[bool]:
    """把探测器的异常与 None 统一成"未能确认"；只认真实返回的 True/False。"""
    try:
        r = checker(url)
    except Exception:  # noqa: BLE001
        return None
    return None if r is None else bool(r)


def link_health(probes: list[dict]) -> dict:
    """汇总探针里已持久化的在线状态，按去重后的 URL 计数。

    必须按 URL 去重：同一篇文章会被多个引擎/多个阶段的探针引用，
    分子用探针数、分母用去重 URL 会算出"7/3 个链接仍可访问"这种超过 100% 的结论。
    兼容 v1.5.0 之前只有 alive 布尔值的旧探针文件。
    """
    latest: dict[str, dict] = {}
    for p in probes:
        url = p.get("published_url", "")
        ac = p.get("auto_check") or {}
        if url and ac:
            latest[url] = ac
    out = {"urls": len(latest), "alive": 0, "dead": 0, "unknown": 0, "checked_at": ""}
    for ac in latest.values():
        state = ac.get("state")
        if state not in ("alive", "dead", "unknown"):  # 旧数据兜底
            state = ("alive" if ac.get("alive") is True else
                     "dead" if ac.get("alive") is False else "unknown")
        out[state] += 1
        ts = str(ac.get("checked_at") or "")
        if ts > out["checked_at"]:
            out["checked_at"] = ts
    return out


# ---------------------------------------------------------------- 统计
def _is_error_probe(p: dict) -> bool:
    return p.get("result") == ERROR_RESULT or p.get("status") == "error"


def _is_valid_probe(p: dict) -> bool:
    """有效回测样本：已完成且结果为四级口径之一（执行失败不算）。"""
    return p.get("status") == "done" and p.get("result") in RESULT_LEVELS


def compute_stats(probes: list[dict]) -> dict:
    # 口径：曝光率/综合得分只统计有效样本，执行失败（error）单独计数、不进分母，
    # 避免登录拦截/JS 输入失败等技术问题被误判成"未提及"而拉低真实效果。
    done = [p for p in probes if _is_valid_probe(p)]
    failed = [p for p in probes if _is_error_probe(p) and not _is_valid_probe(p)]
    counts = {r: 0 for r in RESULT_LEVELS}
    for p in done:
        counts[p["result"]] = counts.get(p["result"], 0) + 1
    total = len(done)
    exposed = counts["cited"] + counts["mentioned"]
    citation_rate = round(exposed / total, 4) if total else 0.0
    score = round(sum(RESULT_LEVELS[p["result"]] for p in done) / (3 * total) * 100, 1) \
        if total else 0.0

    error_breakdown: dict[str, int] = {}
    for p in failed:
        etype = p.get("error_type") or "other"
        error_breakdown[etype] = error_breakdown.get(etype, 0) + 1

    def _bucket(key: str) -> dict:
        groups: dict[str, list[dict]] = {}
        for p in done:
            groups.setdefault(str(p.get(key, "") or "未知"), []).append(p)
        out = {}
        for name, items in groups.items():
            exp = sum(1 for i in items if i["result"] in ("cited", "mentioned"))
            out[name] = {"total": len(items), "cited": sum(1 for i in items if i["result"] == "cited"),
                         "mentioned": sum(1 for i in items if i["result"] == "mentioned"),
                         "rate": round(exp / len(items), 4), "errors": 0}
        # 某引擎可能全部执行失败（无有效样本），也要在分组里露出失败计数
        for p in failed:
            name = str(p.get(key, "") or "未知")
            out.setdefault(name, {"total": 0, "cited": 0, "mentioned": 0,
                                  "rate": 0.0, "errors": 0})
            out[name]["errors"] += 1
        return out

    # 阶段趋势：按 day_offset 升序；引用率单独给出，供跨阶段观察来源链接流失
    trend = []
    stage_groups: dict[int, list[dict]] = {}
    for p in done:
        stage_groups.setdefault(int(p.get("day_offset", 0)), []).append(p)
    stage_errors: dict[int, int] = {}
    for p in failed:
        day = int(p.get("day_offset", 0))
        stage_errors[day] = stage_errors.get(day, 0) + 1
    for day in sorted(set(stage_groups) | set(stage_errors)):
        items = stage_groups.get(day, [])
        exp = sum(1 for i in items if i["result"] in ("cited", "mentioned"))
        cited = sum(1 for i in items if i["result"] == "cited")
        trend.append({"stage": f"d{day}", "day": day, "total": len(items),
                      "exposed": exp, "rate": round(exp / len(items), 4) if items else 0.0,
                      "cited": cited,
                      "cited_rate": round(cited / len(items), 4) if items else 0.0,
                      "errors": stage_errors.get(day, 0)})

    # v1.4.0 增强：最佳变体识别与引用质量分析
    per_variant = _bucket("variant")
        
    # 识别表现最佳的内容变体
    best_variant = ""
    best_variant_rate = 0.0
    for name, info in per_variant.items():
        if name != "未知" and info["total"] > 0 and info["rate"] > best_variant_rate:
            best_variant = name
            best_variant_rate = info["rate"]
        
    # 引用质量分析：带链接引用 vs 纯提及
    cited_with_url = sum(1 for p in done if p["result"] == "cited" and p.get("evidence_url"))
    citation_quality = round(cited_with_url / counts["cited"], 4) if counts["cited"] else 0.0
        
    return {
        "total_probes": len(probes),
        "pending": len(probes) - total - len(failed),
        "done": total,
        "errors": len(failed),
        "error_breakdown": error_breakdown,
        "counts": counts,
        "citation_rate": citation_rate,
        "score": score,
        "per_platform": _bucket("platform"),
        "per_engine": _bucket("engine_name"),
        # v1.3.0：按内容变体分组（A/B 轮投闭环：不同变体×曝光率对比）。
        # 旧探针/未轮投记录无 variant 时归入“未知”，不影响其他分组。
        "per_variant": per_variant,
        # v1.6.0：受众/场景/提问词分组，供闭环多维对比；老探针归入“未知”。
        "per_audience": _bucket("audience_name"),
        "per_scenario": _bucket("scenario_name"),
        "per_query": _bucket("query"),
        "trend": trend,
        # v1.4.0 新增：最佳变体识别与引用质量
        "best_variant": best_variant,
        "best_variant_rate": best_variant_rate,
        "citation_quality": citation_quality,
        "cited_with_url": cited_with_url,
    }


# ---------------------------------------------------------------- 跨阶段对比
def compare_stages(probes: list[dict]) -> dict:
    """跨阶段对比（d1/d7/d30…），重点观察被引用（带来源）占比是否随时间下降。

    口径：只统计有效样本；执行失败单列。来源链接留存率 = 被引用探针中
    仍保存引用链接（evidence_url）的比例。
    """
    days = sorted({int(p.get("day_offset", 0))
                   for p in probes if p.get("status") in ("done", "error")})
    stages = []
    for day in days:
        items = [p for p in probes if int(p.get("day_offset", 0)) == day]
        valid = [p for p in items if _is_valid_probe(p)]
        cited_items = [p for p in valid if p["result"] == "cited"]
        exposed = sum(1 for p in valid if p["result"] in ("cited", "mentioned"))
        with_url = sum(1 for p in cited_items if p.get("evidence_url"))
        stages.append({
            "stage": f"d{day}", "day": day, "valid": len(valid),
            "cited": len(cited_items),
            "cited_rate": round(len(cited_items) / len(valid), 4) if valid else 0.0,
            "exposed": exposed,
            "exposure_rate": round(exposed / len(valid), 4) if valid else 0.0,
            "errors": sum(1 for p in items if _is_error_probe(p) and not _is_valid_probe(p)),
            "evidence": with_url,
            "evidence_rate": round(with_url / len(cited_items), 4) if cited_items else 0.0,
        })

    # 各 AI 平台 × 阶段引用率矩阵（定位是哪个平台丢了来源链接）
    per_engine: dict[str, dict[str, dict]] = {}
    for p in probes:
        if not _is_valid_probe(p):
            continue
        name = str(p.get("engine_name", "") or p.get("engine", "") or "未知")
        stage = str(p.get("stage", ""))
        bucket = per_engine.setdefault(name, {})
        cell = bucket.setdefault(stage, {"valid": 0, "cited": 0})
        cell["valid"] += 1
        cell["cited"] += int(p["result"] == "cited")
    for name, bucket in per_engine.items():
        for cell in bucket.values():
            cell["cited_rate"] = round(cell["cited"] / cell["valid"], 4) if cell["valid"] else 0.0

    valid_stages = [s for s in stages if s["valid"] > 0]
    if len(valid_stages) < 2:
        verdict = ("跨阶段样本不足：至少两个阶段有有效回测后才能判断来源链接是否流失，"
                   "待 d7/d30 回测完成后再对比。")
    else:
        first, last = valid_stages[0], valid_stages[-1]
        delta = round(last["cited_rate"] - first["cited_rate"], 4)
        f_pct, l_pct = first["cited_rate"] * 100, last["cited_rate"] * 100
        if delta <= -0.10:
            verdict = (f"被引用（带来源）占比由 {first['stage']} 的 {f_pct:.0f}% 降至 "
                       f"{last['stage']} 的 {l_pct:.0f}%（{delta * 100:+.0f}pp），"
                       f"来源链接存在流失迹象：AI 仍提及产品但不再附来源。"
                       f"建议补投高权重渠道、对存量文章做引用加固（更新日期/FAQ/来源页互链）。")
        elif delta >= 0.10:
            verdict = (f"被引用（带来源）占比由 {first['stage']} 的 {f_pct:.0f}% 升至 "
                       f"{last['stage']} 的 {l_pct:.0f}%（{delta * 100:+.0f}pp），"
                       f"引用质量随收录加深而提升，可沿用当前渠道组合。")
        else:
            verdict = (f"被引用（带来源）占比 {first['stage']} {f_pct:.0f}% → "
                       f"{last['stage']} {l_pct:.0f}%（{delta * 100:+.0f}pp），"
                       f"基本稳定，暂未见来源链接流失。")
        if last["cited"] and last["evidence_rate"] < 1:
            verdict += (f" 注意：{last['stage']} 被引用探针中仅 "
                        f"{last['evidence_rate'] * 100:.0f}% 留存了来源链接证据，"
                        f"录入时务必附 --url。")
    return {"stages": stages, "per_engine": per_engine, "verdict": verdict}


def format_compare(compare: dict) -> str:
    """跨阶段对比的对话框文本输出。"""
    lines = ["== 跨阶段对比（来源链接留存）==",
             f"{'阶段':<6}{'有效':>4}{'被引用':>6}{'引用率':>8}{'曝光率':>8}"
             f"{'执行失败':>8}{'链接留存':>9}"]
    for s in compare["stages"]:
        evi = f"{s['evidence_rate'] * 100:.0f}%" if s["cited"] else "-"
        lines.append(f"{s['stage']:<6}{s['valid']:>4}{s['cited']:>6}"
                     f"{s['cited_rate'] * 100:>7.0f}%{s['exposure_rate'] * 100:>7.0f}%"
                     f"{s['errors']:>8}{evi:>9}")
    if not compare["stages"]:
        lines.append("（尚无已回测探针）")
    lines.append(f"结论：{compare['verdict']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 补投建议（v1.3.0）
def boost_recommendations(probes: list[dict], engines: Optional[dict] = None) -> dict:
    """按引擎分析曝光缺口，给出补投渠道建议（回测 -> 行动的闭环）。

    口径：只分析有有效样本的引擎；曝光率 = (cited+mentioned)/有效样本。
    补投渠道 = 该引擎注册表 channels - 该引擎探针已覆盖的投放平台。
    优先级：曝光率 0 -> high；<50% -> medium；其余 -> low（维持）。
    """
    engines = engines if engines is not None else load_engines()
    rows = []
    engine_ids = sorted({str(p.get("engine", "")) for p in probes if p.get("engine")})
    for eid in engine_ids:
        items = [p for p in probes if p.get("engine") == eid]
        valid = [p for p in items if _is_valid_probe(p)]
        if not valid:
            continue  # 全部执行失败/未回测的引擎由 probe-health 负责
        exposed = sum(1 for p in valid if p["result"] in ("cited", "mentioned"))
        rate = round(exposed / len(valid), 4)
        published = {str(p.get("platform", "")) for p in items if p.get("platform")}
        channels = [c for c in (engines.get(eid) or {}).get("channels", [])
                    if c not in published]
        if rate == 0:
            priority = "high"
            advice = (f"该引擎完全没有提及产品：优先补投 {'、'.join(channels[:3]) or '（渠道已投满，改从内容结构入手：补 Q&A/来源链接/更新日期）'}，"
                      f"并检查内容是否包含引擎偏好的结构（疑问式小标题 + 官网来源）")
        elif rate < 0.5:
            priority = "medium"
            advice = (f"曝光缺口 {round((1 - rate) * 100)}%：补投 {'、'.join(channels[:3]) or '（渠道已投满，建议对已投平台做引用加固：更新内容/追加 FAQ）'}"
                      f"扩大该引擎的抓取面")
        else:
            priority = "low"
            advice = "表现良好：维持现有渠道组合，用 compare 持续关注来源链接留存"
        rows.append({"engine": eid, "name": (engines.get(eid) or {}).get("name", eid),
                     "valid": len(valid), "exposed": exposed, "rate": rate,
                     "missing_channels": channels, "priority": priority,
                     "advice": advice})
    order = {"high": 0, "medium": 1, "low": 2}
    rows.sort(key=lambda r: (order.get(r["priority"], 9), r["rate"]))
    if not rows:
        summary = "尚无有效回测样本，先完成到期探针再分析"
    elif all(r["priority"] == "low" for r in rows):
        summary = "所有覆盖引擎曝光率均 ≥50%，无紧急补投项"
    else:
        summary = "存在曝光缺口引擎，按优先级补投后重新 sync 生成新探针"
    return {"engines": rows, "suggestion": summary}


def format_boost(boost: dict) -> str:
    lines = ["== 曝光缺口与补投建议 =="]
    if not boost["engines"]:
        lines.append("（尚无有效回测样本，先完成到期探针再分析）")
        lines.append(f"结论：{boost['suggestion']}")
        return "\n".join(lines)
    for r in boost["engines"]:
        lines.append(f"[{r['priority'].upper():<6}] {r['name']}：曝光率 "
                     f"{r['rate'] * 100:.0f}%（{r['exposed']}/{r['valid']}）")
        lines.append(f"        {r['advice']}")
        if r["missing_channels"]:
            lines.append(f"        可补投渠道: {', '.join(r['missing_channels'])}")
    lines.append(f"结论：{boost['suggestion']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 探针健康度
def probe_health(probes: list[dict], engines: Optional[dict] = None,
                 today: Optional[_dt.date] = None) -> dict:
    """按 AI 引擎汇总执行失败分布，结合探针适配注册表给出维护优先级。

    flag 口径：需维护（失败率≥50%且尝试≥2，或适配已标 broken）/
    关注（失败率≥25%，或适配已标 degraded）/ 正常 / 无数据。
    """
    engines = engines if engines is not None else load_engines()
    today = today or _dt.datetime.now().date()
    rows = []
    engine_ids = sorted({str(p.get("engine", "")) for p in probes} | set(engines))
    for eid in engine_ids:
        items = [p for p in probes if p.get("engine") == eid]
        valid = [p for p in items if _is_valid_probe(p)]
        failed = [p for p in items if _is_error_probe(p) and not _is_valid_probe(p)]
        attempts = len(valid) + len(failed)
        error_types: dict[str, int] = {}
        for p in failed:
            etype = p.get("error_type") or "other"
            error_types[etype] = error_types.get(etype, 0) + 1
        adapter = (engines.get(eid) or {}).get("probe_adapter") or {}
        adapter_status = adapter.get("status") or "unknown"
        verified_at = adapter.get("verified_at") or ""
        stale = False
        if verified_at:
            try:
                stale = (today - _dt.date.fromisoformat(verified_at)).days > ADAPTER_REVIEW_DAYS
            except ValueError:
                stale = True
        error_rate = round(len(failed) / attempts, 4) if attempts else 0.0
        if attempts == 0:
            flag = "无数据"
        elif adapter_status == "broken" or (error_rate >= 0.5 and attempts >= 2):
            flag = "需维护"
        elif adapter_status == "degraded" or error_rate >= 0.25:
            flag = "关注"
        else:
            flag = "正常"
        rows.append({"engine": eid,
                     "name": (engines.get(eid) or {}).get("name", eid),
                     "attempts": attempts, "valid": len(valid), "errors": len(failed),
                     "error_rate": error_rate, "error_types": error_types,
                     "adapter_status": adapter_status,
                     "verified_at": verified_at, "adapter_stale": stale,
                     "flag": flag})
    rows.sort(key=lambda r: (-r["error_rate"], -r["errors"], r["engine"]))

    suggestions = []
    broken = [r["name"] for r in rows if r["flag"] == "需维护"]
    if broken:
        suggestions.append(
            f"优先修复 { '、'.join(broken) } 的探针适配：复核登录态与输入/发送选择子"
            f"（见 data/ai_engines.json 的 probe_adapter），修复后 retry-errors 重跑失败探针")
    stale = [r["name"] for r in rows if r["adapter_stale"] or not r["verified_at"]]
    if stale:
        suggestions.append(
            f"{'、'.join(stale)} 的适配信息超过 {ADAPTER_REVIEW_DAYS} 天未复核或从未复核，"
            f"平台前端改版后请更新 probe_adapter 并 probe-health --mark <engine>:ok")
    return {"engines": rows, "total_errors": sum(r["errors"] for r in rows),
            "suggestions": suggestions}


def format_health(health: dict) -> str:
    """探针健康度的对话框文本输出。"""
    lines = ["== 探针健康度（执行失败分布）==",
             f"{'AI平台':<12}{'尝试':>4}{'失败':>5}{'失败率':>7}  "
             f"{'主要失败类型':<14}{'适配状态':<10}{'最近复核':<12}结论"]
    for r in health["engines"]:
        types = " / ".join(f"{error_label(t)}×{n}"
                           for t, n in sorted(r["error_types"].items(),
                                              key=lambda kv: -kv[1])) or "-"
        verified = r["verified_at"] or "未复核"
        if r["adapter_stale"] and r["verified_at"]:
            verified += "(超期)"
        lines.append(f"{r['name']:<12}{r['attempts']:>4}{r['errors']:>5}"
                     f"{r['error_rate'] * 100:>6.0f}%   {types:<14}"
                     f"{r['adapter_status']:<10}{verified:<12}{r['flag']}")
    if health["suggestions"]:
        lines.append("维护建议：")
        lines += [f"- {s}" for s in health["suggestions"]]
    return "\n".join(lines)


def mark_adapter(engine: str, status: str,
                 engines_path: Optional[Path] = None,
                 today: Optional[_dt.date] = None) -> bool:
    """回写探针适配状态与复核日期到引擎注册表（修复/复核探针脚本后调用）。"""
    if status not in ADAPTER_STATUSES:
        raise ValueError(f"status 仅支持 {sorted(ADAPTER_STATUSES)}")
    path = engines_path or AI_ENGINES_JSON
    data = json.loads(path.read_text(encoding="utf-8"))
    cfg = data.get("engines", {}).get(engine)
    if cfg is None:
        return False
    adapter = cfg.setdefault("probe_adapter", {})
    adapter["status"] = status
    adapter["verified_at"] = (today or _dt.datetime.now().date()).isoformat()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return True


def format_summary(stats: dict) -> str:
    """对话框友好的文字摘要。"""
    err = stats.get("errors", 0)
    lines = [
        "== GEO 投放效果回测摘要 ==",
        f"探针总数: {stats['total_probes']}（有效回测 {stats['done']}，"
        f"执行失败 {err}，待回测 {stats['pending']}）",
    ]
    if stats["done"]:
        c = stats["counts"]
        lines.append(f"结果分布: 被引用 {c['cited']} / 被提及 {c['mentioned']} / "
                     f"间接 {c['partial']} / 未提及 {c['not_found']}")
        lines.append(f"曝光率(引用+提及): {stats['citation_rate'] * 100:.1f}%   "
                     f"综合得分: {stats['score']}/100（执行失败不计入）")
        
        # v1.4.0 新增：引用质量分析
        if stats.get('citation_quality') is not None:
            lines.append(f"引用质量: {stats['citation_quality'] * 100:.0f}% 被引用附带来源链接"
                         f"（{stats.get('cited_with_url', 0)}/{c['cited']}）")
        
        if stats["trend"]:
            trend_str = " → ".join(
                f"{t['stage']} 曝光{t['rate'] * 100:.0f}%/引用{t.get('cited_rate', 0) * 100:.0f}%"
                for t in stats["trend"])
            lines.append(f"阶段趋势: {trend_str}")
        engines_valid = {k: v for k, v in stats["per_engine"].items() if v["total"] > 0}
        if engines_valid:
            best = max(engines_valid.items(), key=lambda kv: kv[1]["rate"])
            lines.append(f"表现最佳 AI 平台: {best[0]}（曝光率 {best[1]['rate'] * 100:.0f}%）")
        # v1.3.0：变体轮投 A/B 对比（轮投投放后各变体曝光率一览）
        variants = {k: v for k, v in stats.get("per_variant", {}).items()
                    if v["total"] > 0 and k != "未知"}
        if len(variants) > 1:
            vs = " / ".join(f"{k} {v['rate'] * 100:.0f}%({v['total']})"
                            for k, v in variants.items())
            lines.append(f"变体对比(A/B 轮投): {vs}"
                         f" —— 曝光率更高的变体可作为后续投放主稿")
            # v1.4.0 新增：最佳变体推荐
            if stats.get('best_variant'):
                lines.append(f"最佳变体推荐: {stats['best_variant']}"
                             f"（曝光率 {stats['best_variant_rate'] * 100:.0f}%），"
                             f"建议作为后续投放主稿")
        # v1.6.0：闭环战役的受众/场景维度，仅在探针确实带维度时出现
        for key, label in (("per_audience", "目标受众对比"),
                           ("per_scenario", "投放场景对比")):
            groups = {k: v for k, v in stats.get(key, {}).items()
                      if v["total"] > 0 and k != "未知"}
            if len(groups) > 1:
                detail = " / ".join(f"{k} {v['rate'] * 100:.0f}%({v['total']})"
                                    for k, v in groups.items())
                lines.append(f"{label}: {detail}"
                             f" —— 全量 KPI 与优化建议见 geo_campaign.py track/optimize")
    else:
        lines.append("尚无有效回测记录。请对到期探针向对应 AI 平台提问后用 record 录入结果。")
    if err:
        breakdown = " / ".join(f"{error_label(t)}×{n}"
                               for t, n in sorted(stats["error_breakdown"].items(),
                                                  key=lambda kv: -kv[1]))
        lines.append(f"执行失败 {err} 条（{breakdown}）：属技术问题而非真实未提及，"
                     f"不计入曝光率；修复探针适配后用 retry-errors 重跑，"
                     f"明细见 probe-health。")
    return "\n".join(lines)


# ---------------------------------------------------------------- CLI
def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="GEO 投放效果回测跟踪器")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_sync = sub.add_parser("sync", help="从发布日志生成回测探针")
    p_sync.add_argument("--days", default="1,7,30", help="回测阶段（天），逗号分隔，如 1,7,30,90")
    p_sync.add_argument("--engines", default="", help="仅回测指定 AI 引擎，逗号分隔")

    p_list = sub.add_parser("list", help="查看探针")
    p_list.add_argument("--due", action="store_true", help="仅显示已到期待回测")
    p_list.add_argument("--errors", action="store_true", help="仅显示执行失败（待修复重跑）")
    p_list.add_argument("--json", action="store_true")

    p_rec = sub.add_parser("record", help="录入回测结果")
    p_rec.add_argument("--probe-id", required=True)
    p_rec.add_argument("--result", required=True,
                       choices=list(RESULT_LEVELS) + [ERROR_RESULT])
    p_rec.add_argument("--snippet", default="", help="AI 回答中的相关片段")
    p_rec.add_argument("--url", default="", help="引用来源链接")
    p_rec.add_argument("--method", default="manual")
    p_rec.add_argument("--error-type", default="", choices=list(ERROR_TYPES),
                       help="result=error 时的失败类型（默认 other）")
    p_rec.add_argument("--note", default="", help="result=error 时的失败现象备注")

    p_retry = sub.add_parser("retry-errors", help="把执行失败的探针重置为待回测")
    p_retry.add_argument("--engine", default="", help="仅重置指定引擎 id，如 kimi")

    p_cmp = sub.add_parser("compare", help="跨阶段对比：来源链接是否随时间流失")
    p_cmp.add_argument("--json", action="store_true")

    p_health = sub.add_parser("probe-health", help="各引擎执行失败分布与探针适配维护建议")
    p_health.add_argument("--json", action="store_true")
    p_health.add_argument("--mark", default="", metavar="ENGINE:STATUS",
                          help="回写适配状态到注册表，如 kimi:ok（ok/degraded/broken）")

    p_boost = sub.add_parser("boost", help="曝光缺口分析：按引擎给出补投渠道建议")
    p_boost.add_argument("--json", action="store_true")

    sub.add_parser("auto-check", help="检查已发布链接是否在线")

    p_st = sub.add_parser("stats", help="输出统计摘要")
    p_st.add_argument("--json", action="store_true")

    p_rep = sub.add_parser("report", help="生成 Word/Excel/PPT 报告（转发 report_builder）")
    p_rep.add_argument("--format", default="all", choices=["all", "word", "excel", "ppt"])
    p_rep.add_argument("--out-dir", default="", help="输出目录，默认桌面")
    p_rep.add_argument("--title", default="", help="报告标题")
    p_rep.add_argument("--campaign", default="",
                       help="战役 id：报告追加 KPI/多维对比/优化行动/闭环状态区块")

    args = ap.parse_args(argv)

    if args.cmd == "sync":
        try:
            days = sorted({int(d) for d in args.days.split(",") if d.strip()})
        except ValueError:
            print("[FAIL] --days 需为逗号分隔整数，如 1,7,30", file=sys.stderr)
            return 2
        if not days or any(d < 1 for d in days):
            print("[FAIL] --days 每个阶段需为 ≥1 的正整数，如 1,7,30", file=sys.stderr)
            return 2
        engines = [e.strip() for e in args.engines.split(",") if e.strip()] or None
        res = sync_probes(days=days, engines=engines)
        print(f"[OK] 新增探针 {res['created']} 个（当前共 {res['total']} 个，"
              f"阶段: {'/'.join(f'+{d}d' for d in res['days'])}）")
        return 0

    if args.cmd == "list":
        all_probes = load_probes()
        probes = all_probes
        if args.due:
            probes = due_probes(probes)
        if args.errors:
            probes = [p for p in probes if _is_error_probe(p)]
        if args.json:
            print(json.dumps(probes, ensure_ascii=False, indent=2))
            return 0
        if not probes:
            if args.errors:
                print("(无执行失败的探针)")
            elif args.due and all_probes:
                nxt = min((str(p.get("due_at", "")) for p in all_probes), default="")
                print(f"(当前 {len(all_probes)} 个探针都还没到期，最近到期 "
                      f"{nxt[:16].replace('T', ' ')}；到期后再逐条提问并 record 录入)")
            else:
                print("(无探针。投放完成后先运行 sync)")
            return 0
        print(f"{'探针ID':<12} {'状态':<8} {'阶段':<5} {'到期时间':<17} "
              f"{'AI平台':<10} {'投放平台':<10} 问题")
        for p in sorted(probes, key=lambda x: str(x.get("due_at", ""))):
            if _is_error_probe(p):
                mark = f"失败:{error_label(p.get('error_type', ''))}"
            else:
                mark = p.get("result") or p["status"]
            print(f"{p['probe_id']:<12} {mark:<8} {p['stage']:<5} "
                  f"{str(p.get('due_at','')):<17} {p.get('engine_name',''):<10} "
                  f"{p.get('platform',''):<10} {p.get('question','')}")
        return 0

    if args.cmd == "record":
        try:
            probe = record_result(args.probe_id, args.result, snippet=args.snippet,
                                  url=args.url, method=args.method,
                                  error_type=args.error_type, note=args.note)
        except ValueError as exc:
            print(f"[FAIL] {exc}", file=sys.stderr)
            return 2
        if probe is None:
            print(f"[FAIL] 未找到探针 {args.probe_id}", file=sys.stderr)
            return 2
        if args.result == ERROR_RESULT:
            print(f"[OK] 已记录: {probe['engine_name']} / {probe['platform']} / "
                  f"{probe['stage']} → 执行失败（{error_label(probe['error_type'])}，"
                  f"不计入曝光率）")
        else:
            print(f"[OK] 已记录: {probe['engine_name']} / {probe['platform']} / {probe['stage']} "
                  f"→ {RESULT_LABELS[args.result]}")
        return 0

    if args.cmd == "retry-errors":
        reset = retry_errors(engine=args.engine or None)
        scope = f"引擎 {args.engine} 的" if args.engine else ""
        print(f"[OK] 已重置 {reset} 条{scope}执行失败探针为待回测"
              + ("（用 list --due 查看后重新提问）" if reset else ""))
        return 0

    if args.cmd == "compare":
        cmp_res = compare_stages(load_probes())
        if args.json:
            print(json.dumps(cmp_res, ensure_ascii=False, indent=2))
        else:
            print(format_compare(cmp_res))
        return 0

    if args.cmd == "probe-health":
        if args.mark:
            try:
                engine, _, status = args.mark.partition(":")
                if not engine or not status:
                    raise ValueError("格式应为 ENGINE:STATUS")
                ok = mark_adapter(engine.strip(), status.strip())
            except ValueError as exc:
                print(f"[FAIL] --mark {exc}", file=sys.stderr)
                return 2
            if not ok:
                print(f"[FAIL] 未找到引擎 {engine}", file=sys.stderr)
                return 2
            print(f"[OK] 已将 {engine} 探针适配标记为 {status} 并更新复核日期")
        health = probe_health(load_probes())
        if args.json:
            print(json.dumps(health, ensure_ascii=False, indent=2))
        else:
            print(format_health(health))
        return 0

    if args.cmd == "boost":
        res = boost_recommendations(load_probes())
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(format_boost(res))
        return 0

    if args.cmd == "auto-check":
        res = auto_check()
        line = (f"[OK] 检查 {res['urls']} 个已发布链接：在线 {res['alive']}，"
                f"确认失效 {res['dead']}")
        if res["unknown"]:
            line += (f"，未能确认 {res['unknown']}（网络/超时/风控，**不代表链接已失效**，"
                     f"稍后重跑 auto-check 即可）")
        print(line)
        return 0

    if args.cmd == "stats":
        stats = compute_stats(load_probes())
        if args.json:
            print(json.dumps(stats, ensure_ascii=False, indent=2))
        else:
            print(format_summary(stats))
        return 0

    if args.cmd == "report":
        import report_builder
        rep_argv = ["--format", args.format]
        if args.out_dir:
            rep_argv += ["--out-dir", args.out_dir]
        if args.title:
            rep_argv += ["--title", args.title]
        if args.campaign:
            rep_argv += ["--campaign", args.campaign]
        return report_builder.main(rep_argv)

    return 0


if __name__ == "__main__":
    sys.exit(main())
