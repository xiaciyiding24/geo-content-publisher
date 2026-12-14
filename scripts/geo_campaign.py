#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GEO 投放闭环：目标受众 × 投放场景 × 可衡量 KPI → 计划 → 追踪 → 对比 → 优化。

和 effect_tracker.py 的分工：
  effect_tracker 负责"探针与四级回测口径"，本模块负责"战役层"——把受众、场景、
  指标目标显式化，产出可排序的投放计划，盯住 KPI 达成率，做多维对比，把分析
  结论落成可回写状态的行动台账，最终用 loop 一张图看清闭环停在哪一步。

设计原则：
  - 不伪造回测结果：所有指标都从 effect_tracker 的真实探针算出来；
  - 向后兼容：老探针没有 audience/scenario 字段时归为"未指定"，不影响旧统计；
  - 可扩展：受众/场景/KPI 都是 JSON 配置，字段以 .get 读取，新增维度不改存储格式；
  - 数据落点：全部走 runtime_paths，可被 GCP_DATA_DIR 整体搬到包外。

用法:
    python scripts/geo_campaign.py sample --out campaign_template.json
    python scripts/geo_campaign.py init --id crm --product "云雀CRM" --config campaign_template.json
    python scripts/geo_campaign.py plan --id crm --top 8
    python scripts/geo_campaign.py sync --id crm --package pkg.json
    python scripts/geo_campaign.py track --id crm --snapshot
    python scripts/geo_campaign.py compare --id crm --dims audience,scenario,engine,stage
    python scripts/geo_campaign.py optimize --id crm
    python scripts/geo_campaign.py actions --id crm
    python scripts/geo_campaign.py actions --action-id AC_xxx --status done
    python scripts/geo_campaign.py loop --id crm
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import sys
import uuid
from pathlib import Path
from typing import Optional

sys.dont_write_bytecode = True

try:
    import runtime_paths as rp
    import effect_tracker as et
    import content_generator as cg
except ImportError:  # 直接运行脚本时 scripts/ 不在 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import runtime_paths as rp
    import effect_tracker as et
    import content_generator as cg

CAMPAIGNS_FILE = rp.campaigns_file()
ACTIONS_FILE = rp.actions_file()
KPI_HISTORY_FILE = rp.kpi_history_file()

# 支持的 KPI 指标。新增指标只需在这里加 key + 在 metric_values() 里给算法，
# 存储层与 CLI 无需改动。
SUPPORTED_METRICS = {
    "exposure_rate": "曝光率（被引用+被提及 / 有效样本）",
    "citation_rate": "被引用率（带来源链接 / 有效样本）",
    "score": "综合得分（0-100）",
    "citation_quality": "引用质量（带来源 / 被引用）",
    "evidence_rate": "证据留存率（带来源 / 有效样本）",
    "error_rate": "执行失败率（失败 / 有效+失败）",
    "done_count": "有效回测样本数",
    "coverage_rate": "投放覆盖完成率（实际平台 / 计划平台）",
}
DEFAULT_MIN_SAMPLES = 3
ACTION_STATUSES = ("open", "doing", "done", "dismissed")
PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}

DEFAULT_AUDIENCES = [
    {"id": "general", "name": "通用目标受众", "keywords": [], "priority": "medium",
     "note": "默认占位受众，建议在配置里细化为真实人群（岗位/规模/痛点）"},
]
DEFAULT_SCENARIOS = [
    {"id": "discovery", "name": "信息发现", "intent": "informational",
     "queries": ["{product}怎么样？", "有什么好用的{kw}推荐吗？"], "platforms": []},
    {"id": "selection", "name": "选型对比", "intent": "comparison",
     "queries": ["{kw}怎么选比较好？", "{product}适合谁用？"], "platforms": []},
]
DEFAULT_KPIS = [
    {"id": "exposure", "name": "曝光率", "metric": "exposure_rate", "target": 0.5,
     "op": ">=", "min_samples": DEFAULT_MIN_SAMPLES, "weight": 3},
    {"id": "citation", "name": "被引用率", "metric": "citation_rate", "target": 0.2,
     "op": ">=", "min_samples": DEFAULT_MIN_SAMPLES, "weight": 2},
    {"id": "quality", "name": "引用质量", "metric": "citation_quality", "target": 0.6,
     "op": ">=", "min_samples": DEFAULT_MIN_SAMPLES, "weight": 2},
    {"id": "coverage", "name": "覆盖完成率", "metric": "coverage_rate", "target": 0.8,
     "op": ">=", "min_samples": 0, "weight": 2},
    {"id": "health", "name": "执行失败率", "metric": "error_rate", "target": 0.2,
     "op": "<=", "min_samples": DEFAULT_MIN_SAMPLES, "weight": 1},
]

# 意图 → 平台类型亲和（用于 plan 的精准度打分）
INTENT_TAGS = {
    "informational": ("tech", "news", "community"),
    "comparison": ("community", "consumer", "tech"),
    "how_to": ("tech", "community"),
    "review": ("consumer", "community"),
    "purchase": ("consumer", "news"),
}


# ---------------------------------------------------------------- 存储
def _load_json(path: Path, default: dict) -> dict:
    if not path.exists():
        return dict(default)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else dict(default)
    except (json.JSONDecodeError, UnicodeDecodeError):
        bad = rp.backup_corrupt(path)
        print(f"[WARN] {path.name} 损坏，已备份为 {bad.name if bad else '（备份失败）'}，重建空数据",
              file=sys.stderr)
        return dict(default)


def _save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_campaigns(path: Optional[Path] = None) -> dict:
    data = _load_json(path or CAMPAIGNS_FILE, {"campaigns": []})
    if not isinstance(data.get("campaigns"), list):
        data["campaigns"] = []
    return data


def save_campaign(campaign: dict, path: Optional[Path] = None) -> None:
    store = load_campaigns(path)
    cid = campaign.get("campaign_id")
    for i, existing in enumerate(store["campaigns"]):
        if existing.get("campaign_id") == cid:
            store["campaigns"][i] = campaign
            break
    else:
        store["campaigns"].append(campaign)
    _save_json(path or CAMPAIGNS_FILE, store)


def find_campaign(campaign_id: str, path: Optional[Path] = None) -> Optional[dict]:
    return next((c for c in load_campaigns(path)["campaigns"]
                 if c.get("campaign_id") == campaign_id), None)


def load_actions(path: Optional[Path] = None) -> dict:
    data = _load_json(path or ACTIONS_FILE, {"actions": []})
    if not isinstance(data.get("actions"), list):
        data["actions"] = []
    return data


def save_actions(store: dict, path: Optional[Path] = None) -> None:
    _save_json(path or ACTIONS_FILE, store)


def load_history(path: Optional[Path] = None) -> list[dict]:
    p = path or KPI_HISTORY_FILE
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
        except json.JSONDecodeError:
            continue
    return rows


def append_history(entry: dict, path: Optional[Path] = None) -> None:
    p = path or KPI_HISTORY_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- 配置解析
def _as_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [p.strip() for p in str(value).split(",") if p.strip()]


def _parse_items(raw, kind: str, fallback: list[dict]) -> list[dict]:
    """受众/场景：接受 JSON 数组，或逗号分隔的人话名称。"""
    if raw in (None, "", [], {}):
        return [dict(x) for x in fallback]
    if isinstance(raw, (list, tuple)):
        items = list(raw)
    elif isinstance(raw, dict):
        items = [raw]
    else:
        text = str(raw).strip()
        if text.startswith(("[", "{")):
            try:
                parsed = json.loads(text)
                items = parsed if isinstance(parsed, list) else [parsed]
            except json.JSONDecodeError as exc:
                raise ValueError(f"--{kind} 不是合法 JSON: {exc}") from exc
        else:
            items = _as_list(text)
    out = []
    for i, item in enumerate(items):
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            raise ValueError(f"{kind} 第 {i+1} 项必须是对象或字符串")
        row = dict(item)
        name = str(row.get("name") or row.get("id") or "").strip()
        if not name:
            raise ValueError(f"{kind} 第 {i+1} 项缺少 name")
        row["name"] = name
        row.setdefault("id", f"{kind[:3]}_{i+1}")
        if kind == "audiences":
            row["keywords"] = _as_list(row.get("keywords"))
            row.setdefault("priority", "medium")
            row["platforms"] = _as_list(row.get("platforms"))
        else:
            row["queries"] = _as_list(row.get("queries"))
            row["platforms"] = _as_list(row.get("platforms"))
            row.setdefault("intent", "informational")
        out.append(row)
    return out


def _parse_kpis(raw) -> list[dict]:
    if raw in (None, "", [], {}):
        return [dict(x) for x in DEFAULT_KPIS]
    if isinstance(raw, dict):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        text = str(raw).strip()
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"--kpis 必须是 JSON 数组: {exc}") from exc
        items = parsed if isinstance(parsed, list) else [parsed]
    out = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"kpis 第 {i+1} 项必须是对象")
        row = dict(item)
        metric = str(row.get("metric", "")).strip()
        if metric not in SUPPORTED_METRICS:
            raise ValueError(f"未知 KPI 指标 {metric}（可选: {', '.join(SUPPORTED_METRICS)}）")
        try:
            target = float(row["target"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"KPI {metric} 缺少合法 target") from exc
        op = str(row.get("op", ">=")).strip()
        if op not in (">=", "<="):
            raise ValueError(f"KPI {metric} 的 op 只能是 >= 或 <=")
        row.update({"metric": metric, "target": target, "op": op,
                    "id": str(row.get("id") or metric),
                    "name": str(row.get("name") or SUPPORTED_METRICS[metric]),
                    "weight": float(row.get("weight", 1) or 1),
                    "min_samples": int(row.get("min_samples", DEFAULT_MIN_SAMPLES))})
        out.append(row)
    return out


def campaign_config_template() -> dict:
    """sample 命令输出的可编辑模板：字段齐全，改完直接给 init --config。"""
    return {
        "product": "云雀CRM",
        "url": "https://yunque.example.com",
        "desc": "面向中小企业的轻量客户管理系统",
        "engines": ["doubao", "deepseek", "qianwen"],
        "platforms": ["zhihu", "csdn", "baijiahao"],
        "min_samples": DEFAULT_MIN_SAMPLES,
        "audiences": [
            {"id": "smb_owner", "name": "中小企业主", "priority": "high",
             "keywords": ["中小企业", "客户管理"], "pain_points": ["获客成本高", "销售跟进乱"],
             "platforms": ["zhihu", "baijiahao"]},
            {"id": "ops_lead", "name": "运营负责人", "priority": "medium",
             "keywords": ["销售协同", "CRM 选型"], "platforms": ["csdn", "zhihu"]},
        ],
        "scenarios": [
            {"id": "selection", "name": "选型对比", "intent": "comparison",
             "queries": ["{kw}怎么选比较好？", "{product}适合什么样的团队？"],
             "platforms": ["zhihu", "csdn"]},
            {"id": "howto", "name": "上手实践", "intent": "how_to",
             "queries": ["{product}怎么快速上手？"], "platforms": ["csdn"]},
        ],
        "kpis": DEFAULT_KPIS,
    }


# ---------------------------------------------------------------- init / plan
def init_campaign(campaign_id: str, product: str, url: str = "", desc: str = "",
                  config_path: Optional[str] = None, audiences_raw="", scenarios_raw="",
                  kpis_raw="", engines_raw="", platforms_raw="", replace: bool = False,
                  path: Optional[Path] = None) -> dict:
    cfg: dict = {}
    if config_path:
        p = Path(config_path)
        if not p.exists():
            raise ValueError(f"配置文件不存在: {p}")
        cfg = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            raise ValueError("配置文件顶层必须是 JSON 对象")
    product = product or str(cfg.get("product") or "").strip()
    if not product:
        raise ValueError("必须提供 --product（或配置里的 product）")
    cid = campaign_id or str(cfg.get("campaign_id") or
                             f"cmp_{uuid.uuid4().hex[:8]}")
    audiences = _parse_items(audiences_raw or cfg.get("audiences"), "audiences", DEFAULT_AUDIENCES)
    scenarios = _parse_items(scenarios_raw or cfg.get("scenarios"), "scenarios", DEFAULT_SCENARIOS)
    kpis = _parse_kpis(kpis_raw or cfg.get("kpis"))
    campaign = {
        "campaign_id": cid,
        "product": product,
        "url": url or str(cfg.get("url") or ""),
        "desc": desc or str(cfg.get("desc") or ""),
        "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "engines": _as_list(engines_raw or cfg.get("engines")),
        "platforms": _as_list(platforms_raw or cfg.get("platforms")),
        "min_samples": int(cfg.get("min_samples", DEFAULT_MIN_SAMPLES)),
        "audiences": audiences,
        "scenarios": scenarios,
        "kpis": kpis,
        "last_plan": None,
    }
    store = load_campaigns(path)
    found = False
    for i, existing in enumerate(store["campaigns"]):
        if existing.get("campaign_id") == cid:
            if not replace:
                raise ValueError(f"战役 {cid} 已存在；加 --replace 覆盖")
            store["campaigns"][i] = campaign
            found = True
            break
    if not found:
        store["campaigns"].append(campaign)
    _save_json(path or CAMPAIGNS_FILE, store)
    return campaign


def render_query(template: str, product: str, audience: dict, scenario: dict, kw: str = "") -> str:
    values = {
        "product": product,
        "kw": kw or (audience.get("keywords") or [product])[0],
        "keyword": kw or product,
        "audience": audience.get("name", ""),
        "scenario": scenario.get("name", ""),
    }
    text = str(template)
    for key, val in values.items():
        text = text.replace("{" + key + "}", str(val))
    return text


def build_plan(campaign: dict, top: int = 8, registry: Optional[dict] = None,
               engine_reg: Optional[dict] = None) -> dict:
    """精准度 × 覆盖率双轴排序，并生成受众×场景提问矩阵。

    精准度 = 原选台分×0.5 + 受众/场景/意图亲和（最高 50）；
    覆盖率 = 命中目标引擎渠道的比例×100；
    综合分 = 精准度×0.6 + 覆盖率×0.4。原 recommend 的引擎覆盖/类型/风险口径不丢。
    """
    if registry is None:
        registry = json.loads(rp.registry("platforms.json").read_text(encoding="utf-8"))
    if engine_reg is None:
        engine_reg = json.loads(rp.registry("ai_engines.json").read_text(
            encoding="utf-8")).get("engines", {})
    engines = _as_list(campaign.get("engines")) or list(engine_reg)
    product = campaign.get("product", "")
    kw_hints: list[str] = []
    for a in campaign.get("audiences", []):
        kw_hints += _as_list(a.get("keywords"))
    base_rows = cg.recommend_platforms(
        desc=campaign.get("desc", ""), keywords=kw_hints, engines=engines,
        top=0, product=product, registry=registry, engine_reg=engine_reg)
    audience_platforms = {pid for a in campaign.get("audiences", [])
                           for pid in _as_list(a.get("platforms"))}
    scenario_platforms = {pid for s in campaign.get("scenarios", [])
                          for pid in _as_list(s.get("platforms"))}
    intents = {s.get("intent", "informational") for s in campaign.get("scenarios", [])}
    want_tags = {tag for intent in intents for tag in INTENT_TAGS.get(intent, ())}
    plat_cfg = {pid: cfg for region in ("cn", "global")
                for pid, cfg in registry.get(region, {}).items()}

    rows = []
    for base in base_rows:
        pid = base["platform"]
        aud_hit = 25 if pid in audience_platforms else 0
        sc_hit = 25 if pid in scenario_platforms else 0
        tags = set(plat_cfg.get(pid, {}).get("tags", []))
        intent_hit = round(10 * len(tags & want_tags) / len(want_tags), 1) if want_tags else 0.0
        affinity = min(50.0, aud_hit + sc_hit + intent_hit)
        precision = round(base["score"] * 0.5 + affinity, 1)
        covered, total = (base.get("engine_coverage") or "0/0").split("/")
        coverage = round(int(covered) / int(total) * 100, 1) if int(total or 0) else 0.0
        reasons = list(base.get("reasons", []))
        if aud_hit:
            reasons.append("命中目标受众偏好平台")
        if sc_hit:
            reasons.append("命中投放场景指定平台")
        if intent_hit:
            reasons.append(f"内容形态匹配场景意图（{'+'.join(sorted(tags & want_tags))}）")
        rows.append({
            "platform": pid, "name": base["name"], "region": base["region"],
            "precision": precision, "coverage": coverage,
            "combined": round(precision * 0.6 + coverage * 0.4, 1),
            "affinity": affinity, "engine_coverage": base["engine_coverage"],
            "risk_level": base.get("risk_level", "medium"),
            "automation": base.get("automation", "manual"), "reasons": reasons,
        })
    rows.sort(key=lambda r: (-r["combined"], r["platform"]))

    matrix = []
    for a in campaign.get("audiences", []):
        for s in campaign.get("scenarios", []):
            kw = (_as_list(a.get("keywords")) or [product])[0]
            queries = [render_query(q, product, a, s, kw) for q in _as_list(s.get("queries"))]
            if not queries:
                queries = [render_query("{product}适合{audience}的{scenario}吗？",
                                        product, a, s, kw)]
            matrix.append({"audience": a["id"], "audience_name": a["name"],
                           "scenario": s["id"], "scenario_name": s["name"],
                           "intent": s.get("intent", "informational"),
                           "priority": a.get("priority", "medium"),
                           "queries": queries})
    plan = {
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "top": max(1, top), "platforms": rows[:max(1, top)],
        "all_platforms": rows, "queries": matrix,
        "audience_count": len({m["audience"] for m in matrix}),
        "scenario_count": len({m["scenario"] for m in matrix}),
        "engine_count": len(engines),
    }
    return plan


def save_plan(campaign_id: str, plan: dict, path: Optional[Path] = None) -> None:
    campaign = find_campaign(campaign_id, path)
    if campaign is None:
        raise ValueError(f"战役不存在: {campaign_id}")
    campaign["last_plan"] = plan
    save_campaign(campaign, path)


def format_plan(plan: dict) -> str:
    lines = ["== 投放计划（精准度×覆盖率）==",
             f"受众 {plan['audience_count']} / 场景 {plan['scenario_count']} / "
             f"目标引擎 {plan['engine_count']} / 提问 {sum(len(m['queries']) for m in plan['queries'])} 条"]
    for i, r in enumerate(plan["platforms"], 1):
        lines.append(f"{i}. {r['name']}（{r['platform']}）综合 {r['combined']} = "
                     f"精准 {r['precision']} ×0.6 + 覆盖 {r['coverage']} ×0.4；"
                     f"引擎 {r['engine_coverage']}")
        lines.append(f"   {'；'.join(r['reasons'])}")
    if plan["platforms"]:
        ids = ",".join(r["platform"] for r in plan["platforms"])
        lines.append(f"推荐组合: --platforms {ids}")
    lines.append("场景提问示例:")
    for m in plan["queries"][:4]:
        lines.append(f"  [{m['audience_name']} × {m['scenario_name']}] {m['queries'][0]}")
    return "\n".join(lines)


# ---------------------------------------------------------------- sync
def sync_campaign(campaign_id: str, package_path: Optional[str] = None,
                  days: Optional[list[int]] = None, engines: Optional[list[str]] = None,
                  dry_run: bool = False, probes_path: Optional[Path] = None,
                  log_path: Optional[Path] = None) -> dict:
    """把真实发布记录生成的探针打上战役的受众/场景/提问维度（不伪造发布）。"""
    campaign = find_campaign(campaign_id)
    if campaign is None:
        raise ValueError(f"战役不存在: {campaign_id}")
    plan = campaign.get("last_plan")
    if not plan:
        plan = build_plan(campaign, top=max(1, len(campaign.get("platforms")) or 8))
        save_plan(campaign_id, plan)  # 让 KPI 覆盖完成率与后续计划用同一组平台
    matrix = plan.get("queries") or []
    pkg = {}
    if package_path:
        pp = Path(package_path)
        if not pp.exists():
            raise ValueError(f"内容包不存在: {package_path}")
        pkg = json.loads(pp.read_text(encoding="utf-8"))
    pairs = []
    for m in matrix:
        for q in m["queries"]:
            pairs.append({
                "audience": m["audience"], "audience_name": m["audience_name"],
                "scenario": m["scenario"], "scenario_name": m["scenario_name"],
                "query": q,
            })
    if not pairs:
        pairs = [{"audience": "", "audience_name": "", "scenario": "",
                  "scenario_name": "", "query": ""}]
    if dry_run:
        return {"campaign_id": campaign_id, "package_id": pkg.get("package_id", ""),
                "dimensions": len(pairs), "dry_run": True,
                "sample": [p["query"] for p in pairs[:5]]}
    package_id = str(pkg.get("package_id") or "")
    # 维度对直接在生成探针时传入，去重键用战役自己的 id，多次 sync 稳定不重复。
    synced = et.sync_probes(days=days, engines=engines, log_path=log_path,
                            probes_path=probes_path, target_pairs=pairs,
                            campaign_id=campaign_id,
                            package_ids={package_id} if package_id else None)
    probes = et.load_probes(probes_path)
    tagged = [p for p in probes if p.get("campaign_id") == campaign_id
              and (not package_id or p.get("package_id") == package_id)]
    return {"campaign_id": campaign_id, "package_id": package_id,
            "created": synced["created"], "enriched": len(tagged),
            "dimensions": len(pairs)}


# ---------------------------------------------------------------- 指标追踪
def metric_values(probes: list[dict], campaign: dict) -> dict:
    stats = et.compute_stats(probes)
    valid = [p for p in probes if et._is_valid_probe(p)]
    failed = [p for p in probes if et._is_error_probe(p) and not et._is_valid_probe(p)]
    cited = stats["counts"]["cited"]
    with_url = stats["cited_with_url"]
    planned = len((campaign.get("last_plan") or {}).get("platforms") or
                  campaign.get("platforms") or [])
    covered = len({p.get("platform") for p in probes if p.get("platform")})
    attempts = len(valid) + len(failed)
    return {
        "exposure_rate": stats["citation_rate"],
        "citation_rate": round(cited / len(valid), 4) if valid else 0.0,
        "score": stats["score"],
        "citation_quality": stats["citation_quality"],
        "evidence_rate": round(with_url / len(valid), 4) if valid else 0.0,
        "error_rate": round(len(failed) / attempts, 4) if attempts else 0.0,
        "done_count": len(valid),
        "coverage_rate": round(covered / planned, 4) if planned else 0.0,
    }


def _kpi_status(actual: float, kpi: dict, samples: int) -> str:
    minimum = int(kpi.get("min_samples", DEFAULT_MIN_SAMPLES))
    if samples < minimum:
        return "insufficient"
    target = float(kpi["target"])
    op = kpi.get("op", ">=")
    good = actual >= target if op == ">=" else actual <= target
    if good:
        return "met"
    tolerance = max(abs(target) * 0.1, 0.05)
    return "at_risk" if abs(actual - target) <= tolerance else "missed"


def evaluate_kpis(campaign: dict, probes: list[dict]) -> dict:
    values = metric_values(probes, campaign)
    valid_total = et.compute_stats(probes)["done"]
    rows = []
    for kpi in campaign.get("kpis", []):
        metric = kpi.get("metric")
        actual = values.get(metric, 0.0)
        samples = actual if metric == "done_count" else valid_total
        status = _kpi_status(float(actual), kpi, int(samples))
        rows.append({
            "id": kpi.get("id", metric), "name": kpi.get("name", metric),
            "metric": metric, "target": kpi.get("target"), "op": kpi.get("op", ">="),
            "actual": actual, "samples": int(samples),
            "min_samples": kpi.get("min_samples", DEFAULT_MIN_SAMPLES),
            "weight": float(kpi.get("weight", 1) or 1), "status": status,
            "gap": round(float(actual) - float(kpi["target"]), 4),
        })
    graded = [r for r in rows if r["status"] != "insufficient"]
    total_weight = sum(r["weight"] for r in graded)
    earned = sum(r["weight"] * (1 if r["status"] == "met" else
                                0.5 if r["status"] == "at_risk" else 0)
                 for r in graded)
    attainment = round(earned / total_weight * 100, 1) if total_weight else 0.0
    return {"campaign_id": campaign.get("campaign_id"), "attainment": attainment,
            "graded_weight": total_weight, "values": values, "kpis": rows,
            "sample_total": valid_total,
            "note": "" if graded else "尚无有效回测样本，先投放并运行 sync + 录入结果"}


def format_kpi_track(track: dict, delta: Optional[float] = None) -> str:
    lines = [f"== KPI 监控（达成率 {track['attainment']}%）=="]
    if delta is not None:
        lines.append(f"较上次快照：{delta:+.1f}pp")
    for r in track["kpis"]:
        op = r["op"]
        lines.append(f"[{r['status']:<12}] {r['name']}：{r['actual']} {op} "
                     f"{r['target']}（样本 {r['samples']}，权重 {r['weight']}）")
    if track["note"]:
        lines.append(track["note"])
    return "\n".join(lines)


def snapshot_track(campaign_id: str, track: dict, path: Optional[Path] = None) -> dict:
    history = load_history(path)
    previous = next((h for h in reversed(history) if h.get("campaign_id") == campaign_id), None)
    entry = {
        "ts": _dt.datetime.now().isoformat(timespec="seconds"),
        "campaign_id": campaign_id, "attainment": track["attainment"],
        "kpis": [{"id": r["id"], "actual": r["actual"], "status": r["status"]}
                 for r in track["kpis"]],
    }
    append_history(entry, path)
    delta = None
    if previous is not None:
        delta = round(entry["attainment"] - float(previous.get("attainment", 0)), 1)
    return {"entry": entry, "previous": previous, "delta": delta}


# ---------------------------------------------------------------- 多维对比
DIM_FIELDS = {
    "audience": ("audience_name", "audience"),
    "scenario": ("scenario_name", "scenario"),
    "engine": ("engine_name", "engine"),
    "platform": ("platform",), "variant": ("variant",), "stage": ("stage",),
}


def _dim_value(probe: dict, dim: str) -> str:
    for field in DIM_FIELDS.get(dim, (dim,)):
        val = probe.get(field)
        if val:
            return str(val)
    return "未指定"


def compare_dimensions(campaign: dict, probes: list[dict],
                       dims: Optional[list[str]] = None,
                       min_samples: Optional[int] = None) -> dict:
    dims = dims or ["audience", "scenario", "engine", "stage"]
    minimum = int(min_samples if min_samples is not None
                  else campaign.get("min_samples", DEFAULT_MIN_SAMPLES))
    out: dict[str, list[dict]] = {}
    for dim in dims:
        if dim not in DIM_FIELDS:
            raise ValueError(f"不支持的对比维度 {dim}（可选: {', '.join(DIM_FIELDS)}）")
        groups: dict[str, list[dict]] = {}
        for p in probes:
            groups.setdefault(_dim_value(p, dim), []).append(p)
        rows = []
        for key, items in groups.items():
            st = et.compute_stats(items)
            valid = st["done"]
            cited = st["counts"]["cited"]
            rows.append({
                "key": key, "total": len(items), "valid": valid,
                "exposed": cited + st["counts"]["mentioned"], "errors": st["errors"],
                "exposure_rate": st["citation_rate"],
                "citation_rate": round(cited / valid, 4) if valid else 0.0,
                "score": st["score"],
                "evidence_rate": round(st["cited_with_url"] / valid, 4) if valid else 0.0,
                "sufficient": valid >= minimum,
            })
        rows.sort(key=lambda r: (-r["exposure_rate"], r["key"]))
        out[dim] = rows

    cross: dict[str, dict[str, dict]] = {}
    if "audience" in dims and "scenario" in dims:
        for p in probes:
            if not et._is_valid_probe(p):
                continue
            a = _dim_value(p, "audience")
            s = _dim_value(p, "scenario")
            cell = cross.setdefault(a, {}).setdefault(
                s, {"valid": 0, "exposed": 0, "cited": 0})
            cell["valid"] += 1
            cell["exposed"] += int(p["result"] in ("cited", "mentioned"))
            cell["cited"] += int(p["result"] == "cited")
        for a in cross.values():
            for cell in a.values():
                cell["exposure_rate"] = round(cell["exposed"] / cell["valid"], 4) \
                    if cell["valid"] else 0.0

    highlights = {}
    for dim, rows in out.items():
        usable = [r for r in rows if r["sufficient"] and r["valid"] > 0]
        if len(usable) >= 2:
            highlights[dim] = {"best": usable[0], "worst": usable[-1],
                               "gap": round(usable[0]["exposure_rate"] -
                                            usable[-1]["exposure_rate"], 4)}
    return {"dimensions": out, "cross": cross, "highlights": highlights,
            "min_samples": minimum}


def format_compare(cmp: dict) -> str:
    lines = ["== 多维对比 =="]
    for dim, rows in cmp["dimensions"].items():
        lines.append(f"-- {dim} --")
        for r in rows:
            flag = "" if r["sufficient"] else " [样本不足]"
            lines.append(f"  {r['key']}: 曝光 {r['exposure_rate'] * 100:.0f}% "
                         f"引用 {r['citation_rate'] * 100:.0f}% 得分 {r['score']} "
                         f"(有效 {r['valid']}/{r['total']}){flag}")
    for dim, h in cmp["highlights"].items():
        lines.append(f"结论[{dim}]：最佳 {h['best']['key']}，最弱 {h['worst']['key']}，"
                     f"曝光率差 {h['gap'] * 100:.0f}pp")
    if not cmp["highlights"]:
        lines.append("结论：各维度有效样本还不足以做优劣对比（每组至少 "
                     f"{cmp['min_samples']} 条）")
    return "\n".join(lines)


# ---------------------------------------------------------------- 优化建议闭环
def _action_id(prefix: str, *parts) -> str:
    raw = "|".join(str(p) for p in parts)
    return f"{prefix}_{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:8].upper()}"


def build_recommendations(campaign: dict, probes: list[dict]) -> list[dict]:
    track = evaluate_kpis(campaign, probes)
    cmp = compare_dimensions(campaign, probes)
    boost = et.boost_recommendations(probes)
    health = et.probe_health(probes)
    verdict = et.compare_stages(probes)["verdict"]
    cid = campaign.get("campaign_id")
    actions: list[dict] = []

    def add(kind: str, priority: str, finding: str, action: str,
            target: str, gain: str, stage: str) -> None:
        actions.append({
            "action_id": _action_id("AC", cid, kind, target),
            "campaign_id": cid, "type": kind, "priority": priority,
            "finding": finding, "action": action, "target": target,
            "expected_gain": gain, "loop_stage": stage,
            "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "status": "open",
        })

    for k in track["kpis"]:
        if k["status"] not in ("missed", "at_risk"):
            continue
        priority = "high" if k["status"] == "missed" else "medium"
        op = "至少" if k["op"] == ">=" else "至多"
        advice = ("按下方渠道/内容建议补投并重跑 sync" if k["op"] == ">="
                  else "先修探针适配，执行失败不计入曝光率")
        add("kpi_gap", priority,
            f"{k['name']} 实际 {k['actual']}，目标 {op} {k['target']}（{k['status']}）",
            advice, k["metric"], f"补齐 {abs(k['gap'])} 的缺口", "分析→优化")

    for dim in ("audience", "scenario"):
        h = cmp["highlights"].get(dim)
        if not h or h["gap"] < 0.2:
            continue
        add("segment_focus", "medium",
            f"{dim} 维度差异 {h['gap'] * 100:.0f}pp：{h['best']['key']} "
            f"{h['best']['exposure_rate'] * 100:.0f}% vs {h['worst']['key']} "
            f"{h['worst']['exposure_rate'] * 100:.0f}%",
            f"对 {h['worst']['key']} 追加变体/提问词，复用 {h['best']['key']} 的内容结构",
            f"{dim}:{h['worst']['key']}", "缩小最弱细分与最佳细分差距", "优化")

    for row in boost["engines"]:
        if row["priority"] not in ("high", "medium"):
            continue
        channels = row["missing_channels"][:3]
        add("channel_boost", row["priority"],
            f"{row['name']} 曝光率 {row['rate'] * 100:.0f}%（{row['valid']} 条有效样本）",
            f"补投 {'、'.join(channels) if channels else '补 Q&A/来源链接后重投'}，"
            f"再 sync 生成新探针",
            f"engine:{row['engine']}", f"缩小 {round((1 - row['rate']) * 100)}% 曝光缺口", "投放")

    for row in health["engines"]:
        if row["flag"] in ("需维护", "关注"):
            add("adapter_fix", "high" if row["flag"] == "需维护" else "medium",
                f"{row['name']} 探针失败率 {row['error_rate'] * 100:.0f}%（{row['flag']}）",
                "复核 data/ai_engines.json 的 probe_adapter 后 retry-errors 重跑失败探针",
                f"adapter:{row['engine']}", "恢复被技术失败掩盖的真实样本", "分析")

    if "流失" in verdict:
        add("evidence_reinforce", "medium", "跨阶段对比发现被引用占比下降（来源链接流失迹象）",
            "对存量文章更新日期/FAQ/来源页互链，录入回测时务必附 --url",
            "stage:evidence", "稳住 d7/d30 的引用质量", "优化")

    if not actions:
        add("maintain", "low", f"全部 KPI 达标（达成率 {track['attainment']}%）",
            "维持现有渠道组合，继续按阶段回测并定期 track --snapshot 观察基线",
            "campaign", "保持当前曝光与引用水平", "监控")

    actions.sort(key=lambda a: (PRIORITY_ORDER.get(a["priority"], 9), a["type"], a["target"]))
    return actions


def store_actions(campaign_id: str, actions: list[dict], path: Optional[Path] = None) -> dict:
    store = load_actions(path)
    existing = {a.get("action_id") for a in store["actions"]}
    added = 0
    for action in actions:
        aid = action.get("action_id")
        if aid in existing:
            continue  # 同一缺口不重复开单；完成后再出现才算新的一轮
        store["actions"].append(action)
        existing.add(aid)
        added += 1
    save_actions(store, path)
    return {"total": len(store["actions"]), "added": added,
            "actions": [a for a in store["actions"] if a.get("campaign_id") == campaign_id]}


def format_actions(rows: list[dict], summary: str = "") -> str:
    lines = ["== 优化行动台账 =="]
    if summary:
        lines.append(summary)
    if not rows:
        lines.append("（暂无行动项）")
    for a in rows:
        lines.append(f"[{a['priority'].upper():<6}][{a['status']:<9}] {a['action_id']} "
                     f"{a['type']} → {a['target']}")
        lines.append(f"  发现：{a['finding']}")
        lines.append(f"  行动：{a['action']}（预期：{a['expected_gain']}）")
    return "\n".join(lines)


def update_action(action_id: str, status: str, path: Optional[Path] = None) -> Optional[dict]:
    if status not in ACTION_STATUSES:
        raise ValueError(f"status 仅支持 {', '.join(ACTION_STATUSES)}")
    store = load_actions(path)
    for action in store["actions"]:
        if action.get("action_id") == action_id:
            action["status"] = status
            action["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
            save_actions(store, path)
            return action
    return None


def loop_status(campaign_id: str, probes_path: Optional[Path] = None) -> dict:
    campaign = find_campaign(campaign_id)
    if campaign is None:
        raise ValueError(f"战役不存在: {campaign_id}")
    probes = [p for p in et.load_probes(probes_path)
              if p.get("campaign_id") == campaign_id]
    track = evaluate_kpis(campaign, probes)
    history = [h for h in load_history() if h.get("campaign_id") == campaign_id]
    actions = [a for a in load_actions()["actions"]
               if a.get("campaign_id") == campaign_id]
    opened = [a for a in actions if a["status"] in ("open", "doing")]
    done = [a for a in actions if a["status"] == "done"]
    completion = round(len(done) / len(actions) * 100, 1) if actions else 0.0
    pending = [p for p in probes if p.get("status") == "pending"]
    high_open = [a for a in opened if a["priority"] == "high"]

    if not probes:
        next_step = "先按 plan 的平台组合投放，再用 sync 生成带受众/场景维度的探针"
    elif pending and any(p.get("result") is None for p in pending):
        next_step = f"有 {len(pending)} 条待回测探针：运行 effect_tracker list --due 并逐条录入结果"
    elif high_open:
        next_step = f"先执行 {len(high_open)} 条高优先级行动，完成后用 actions --status done 回写"
    elif any(k["status"] == "missed" for k in track["kpis"]):
        next_step = "有 KPI 未达标：按 optimize 的建议补投/改稿，重新投放后 sync 验证"
    elif opened:
        next_step = f"还有 {len(opened)} 条行动在做，完成后回写状态并 track --snapshot 留基线"
    else:
        next_step = "闭环健康：维持当前组合，定期 track --snapshot 并关注跨阶段引用留存"

    return {
        "campaign_id": campaign_id, "product": campaign.get("product", ""),
        "audiences": len(campaign.get("audiences", [])),
        "scenarios": len(campaign.get("scenarios", [])),
        "kpis": len(campaign.get("kpis", [])),
        "planned_platforms": len((campaign.get("last_plan") or {}).get("platforms") or
                                 campaign.get("platforms") or []),
        "probes": len(probes), "pending": len(pending),
        "attainment": track["attainment"],
        "snapshots": len(history), "baseline": history[0]["attainment"] if history else None,
        "actions_total": len(actions), "actions_open": len(opened),
        "actions_done": len(done), "completion": completion,
        "next_step": next_step,
        "loop_health": ("healthy" if track["attainment"] >= 80 and not high_open
                        else "in_progress" if probes else "not_started"),
    }


def campaign_report_data(campaign_id: str) -> dict:
    """供 report_builder 取用的闭环快照：一次算出 KPI/对比/行动/闭环状态。

    战役不存在时返回 {}，报告生成器据此跳过闭环区块，老流程不受影响。
    """
    campaign = find_campaign(campaign_id)
    if campaign is None:
        return {}
    probes = [p for p in et.load_probes() if p.get("campaign_id") == campaign_id]
    return {
        "campaign": {
            "id": campaign_id, "product": campaign.get("product", ""),
            "audiences": [a.get("name", "") for a in campaign.get("audiences", [])],
            "scenarios": [s.get("name", "") for s in campaign.get("scenarios", [])],
        },
        "track": evaluate_kpis(campaign, probes),
        "compare": compare_dimensions(campaign, probes),
        "loop": loop_status(campaign_id),
        "actions": [a for a in load_actions()["actions"]
                    if a.get("campaign_id") == campaign_id],
    }


def format_loop(status: dict) -> str:
    lines = ["== GEO 投放闭环状态 ==",
             f"战役 {status['campaign_id']}（{status['product']}）："
             f"受众 {status['audiences']} × 场景 {status['scenarios']} × KPI {status['kpis']}，"
             f"计划平台 {status['planned_platforms']}"]
    lines.append(f"投放→追踪：探针 {status['probes']}（待回测 {status['pending']}），"
                 f"KPI 达成率 {status['attainment']}%，快照 {status['snapshots']} 次"
                 f"（基线 {status['baseline']}）")
    lines.append(f"分析→优化：行动 {status['actions_total']} 条（进行中 "
                 f"{status['actions_open']}，已完成 {status['actions_done']}，"
                 f"完成率 {status['completion']}%）；闭环状态 {status['loop_health']}")
    lines.append(f"下一步：{status['next_step']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- CLI
def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="GEO 投放闭环（受众/场景/KPI → 计划 → 追踪 → 对比 → 优化）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_sample = sub.add_parser("sample", help="输出可编辑的战役配置模板")
    p_sample.add_argument("--out", default="", help="模板输出路径；留空打印到 stdout")

    p_init = sub.add_parser("init", help="创建/更新战役（受众、场景、KPI）")
    p_init.add_argument("--id", default="", help="战役 id；留空自动生成")
    p_init.add_argument("--product", default="", help="产品名称")
    p_init.add_argument("--url", default="", help="产品官网")
    p_init.add_argument("--desc", default="", help="一句话产品描述")
    p_init.add_argument("--config", default="", help="JSON 配置文件路径（sample 生成的模板）")
    p_init.add_argument("--audiences", default="", help="受众：JSON 数组或逗号分隔名称")
    p_init.add_argument("--scenarios", default="", help="场景：JSON 数组或逗号分隔名称")
    p_init.add_argument("--kpis", default="", help="KPI：JSON 数组")
    p_init.add_argument("--engines", default="", help="目标 AI 引擎，逗号分隔")
    p_init.add_argument("--platforms", default="", help="目标内容平台，逗号分隔")
    p_init.add_argument("--replace", action="store_true", help="覆盖同 id 战役")
    p_init.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_list = sub.add_parser("list", help="列出全部战役")
    p_list.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_plan = sub.add_parser("plan", help="精准度×覆盖率选台 + 场景提问矩阵")
    p_plan.add_argument("--id", required=True, help="战役 id")
    p_plan.add_argument("--top", type=int, default=8, help="推荐平台数")
    p_plan.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_sync = sub.add_parser("sync", help="为真实发布记录生成带受众/场景维度的探针")
    p_sync.add_argument("--id", required=True, help="战役 id")
    p_sync.add_argument("--package", default="", help="内容包 JSON 路径（限定本次投放）")
    p_sync.add_argument("--days", default="1,7,30", help="回测阶段天数，逗号分隔")
    p_sync.add_argument("--engines", default="", help="限定 AI 引擎，逗号分隔")
    p_sync.add_argument("--dry-run", action="store_true", help="只预览维度分配，不写探针")
    p_sync.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_track = sub.add_parser("track", help="KPI 达成率监控")
    p_track.add_argument("--id", required=True, help="战役 id")
    p_track.add_argument("--snapshot", action="store_true", help="写入 KPI 历史快照，形成基线/趋势")
    p_track.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_cmp = sub.add_parser("compare", help="受众×场景×引擎×阶段多维对比")
    p_cmp.add_argument("--id", required=True, help="战役 id")
    p_cmp.add_argument("--dims", default="audience,scenario,engine,stage",
                       help="对比维度，逗号分隔")
    p_cmp.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_opt = sub.add_parser("optimize", help="生成可执行优化建议并写入行动台账")
    p_opt.add_argument("--id", required=True, help="战役 id")
    p_opt.add_argument("--dry-run", action="store_true", help="只打印建议，不写台账")
    p_opt.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_act = sub.add_parser("actions", help="查看/回写优化行动状态")
    p_act.add_argument("--id", default="", help="只看某战役")
    p_act.add_argument("--action-id", default="", help="要更新状态的行动 id")
    p_act.add_argument("--status", default="", choices=list(ACTION_STATUSES),
                       help="更新为指定状态")
    p_act.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_loop = sub.add_parser("loop", help="闭环总览与下一步建议")
    p_loop.add_argument("--id", required=True, help="战役 id")
    p_loop.add_argument("--json", action="store_true", help="以 JSON 输出")

    args = ap.parse_args(argv)

    try:
        if args.cmd == "sample":
            tpl = json.dumps(campaign_config_template(), ensure_ascii=False, indent=2)
            if args.out:
                out = Path(args.out)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(tpl, encoding="utf-8")
                print(f"[OK] 配置模板已写入 {out}（改完用 init --config 加载）")
            else:
                print(tpl)
            return 0

        if args.cmd == "init":
            campaign = init_campaign(
                campaign_id=args.id, product=args.product, url=args.url, desc=args.desc,
                config_path=args.config or None, audiences_raw=args.audiences,
                scenarios_raw=args.scenarios, kpis_raw=args.kpis,
                engines_raw=args.engines, platforms_raw=args.platforms,
                replace=args.replace)
            if args.json:
                print(json.dumps(campaign, ensure_ascii=False, indent=2))
            else:
                print(f"[OK] 战役 {campaign['campaign_id']} 已保存："
                      f"{campaign['product']}；受众 {len(campaign['audiences'])}，"
                      f"场景 {len(campaign['scenarios'])}，KPI {len(campaign['kpis'])}")
                print("下一步: geo_campaign.py plan --id " + campaign["campaign_id"])
            return 0

        if args.cmd == "list":
            rows = load_campaigns()["campaigns"]
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                for c in rows:
                    print(f"{c['campaign_id']}: {c.get('product', '')} — "
                          f"受众 {len(c.get('audiences', []))}/"
                          f"场景 {len(c.get('scenarios', []))}/"
                          f"KPI {len(c.get('kpis', []))}")
                if not rows:
                    print("（暂无战役，先运行 sample / init）")
            return 0

        if args.cmd == "plan":
            campaign = find_campaign(args.id)
            if campaign is None:
                print(f"[FAIL] 战役不存在: {args.id}", file=sys.stderr)
                return 2
            plan = build_plan(campaign, top=args.top)
            save_plan(args.id, plan)
            if args.json:
                print(json.dumps(plan, ensure_ascii=False, indent=2))
            else:
                print(format_plan(plan))
            return 0

        if args.cmd == "sync":
            days = [int(d) for d in args.days.split(",") if d.strip()]
            if not days or any(d <= 0 for d in days):
                print("[FAIL] --days 必须是正整数逗号分隔", file=sys.stderr)
                return 2
            engines = [e.strip() for e in args.engines.split(",") if e.strip()] or None
            result = sync_campaign(args.id, args.package or None, days=days,
                                   engines=engines, dry_run=args.dry_run)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"[OK] 战役 {args.id} 探针同步：新增 {result.get('created', 0)}，"
                      f"已标注受众/场景 {result.get('enriched', result.get('dimensions', 0))}，"
                      f"维度组合 {result['dimensions']}")
                for q in result.get("sample", []):
                    print(f"  {q}")
            return 0

        if args.cmd == "track":
            campaign = find_campaign(args.id)
            if campaign is None:
                print(f"[FAIL] 战役不存在: {args.id}", file=sys.stderr)
                return 2
            probes = [p for p in et.load_probes() if p.get("campaign_id") == args.id]
            track = evaluate_kpis(campaign, probes)
            snap = snapshot_track(args.id, track) if args.snapshot else None
            if args.json:
                print(json.dumps({"track": track, "snapshot": snap}, ensure_ascii=False, indent=2))
            else:
                print(format_kpi_track(track, snap["delta"] if snap else None))
            return 0

        if args.cmd == "compare":
            campaign = find_campaign(args.id)
            if campaign is None:
                print(f"[FAIL] 战役不存在: {args.id}", file=sys.stderr)
                return 2
            dims = [d.strip() for d in args.dims.split(",") if d.strip()]
            probes = [p for p in et.load_probes() if p.get("campaign_id") == args.id]
            result = compare_dimensions(campaign, probes, dims=dims)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(format_compare(result))
            return 0

        if args.cmd == "optimize":
            campaign = find_campaign(args.id)
            if campaign is None:
                print(f"[FAIL] 战役不存在: {args.id}", file=sys.stderr)
                return 2
            probes = [p for p in et.load_probes() if p.get("campaign_id") == args.id]
            actions = build_recommendations(campaign, probes)
            if args.dry_run:
                summary = "（预演，未写台账）"
                rows = actions
            else:
                stored = store_actions(args.id, actions)
                rows = stored["actions"]
                summary = f"新增 {stored['added']} 条，累计 {stored['total']} 条"
            if args.json:
                print(json.dumps({"actions": rows, "summary": summary}, ensure_ascii=False, indent=2))
            else:
                print(format_actions(rows, summary))
            return 0

        if args.cmd == "actions":
            if args.action_id:
                updated = update_action(args.action_id, args.status)
                if updated is None:
                    print(f"[FAIL] 行动不存在: {args.action_id}", file=sys.stderr)
                    return 2
                if args.json:
                    print(json.dumps(updated, ensure_ascii=False, indent=2))
                else:
                    print(f"[OK] {args.action_id} → {args.status}")
                return 0
            rows = [a for a in load_actions()["actions"]
                    if not args.id or a.get("campaign_id") == args.id]
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                done = sum(1 for a in rows if a["status"] == "done")
                summary = f"共 {len(rows)} 条，已完成 {done} 条" if rows else ""
                print(format_actions(rows, summary))
            return 0

        # loop
        status = loop_status(args.id)
        if args.json:
            print(json.dumps(status, ensure_ascii=False, indent=2))
        else:
            print(format_loop(status))
        return 0
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
