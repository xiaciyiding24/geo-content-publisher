#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GEO 内容投放执行器。

投放链路（按平台注册表 automation 字段路由）：
  api        -> 官方 API 直发（dev.to / Medium / Hashnode / WordPress，需配置密钥）
  playwright -> 驱动已登录的真实浏览器填写标题正文，默认停在发布按钮前等人工确认
  manual     -> 生成按平台排版好的成品稿 + 操作步骤，由用户复制粘贴

性能与投放能力（v1.3.0）：
  - --workers N 并行投放：API/手动渠道并行执行，浏览器渠道默认串行
    （人工确认与登录态互斥），--parallel-browsers 后才并入并行池
  - 发布日志单遍索引，多平台预检由 O(平台数×日志量) 降为 O(日志量)
  - --rotate-variants 变体轮投：多文章变体按平台轮换分配，配合回测
    per_variant 统计形成 A/B 测试闭环
  - --utm 为正文中的产品链接追加 utm_source/medium/campaign 追踪参数

安全设计：
  - 默认 --dry-run 只打印计划不落盘不联网
  - 内容指纹去重：同一内容包+平台已成功发布过的相同内容默认拒绝重发
  - 节奏控制：遵守注册表 min_interval_hours / daily_limit，防风控
  - 任何自动化失败均降级为 manual 成品稿，不丢稿

用法:
    python publisher.py --package pkg.json --platforms zhihu,csdn --dry-run
    python publisher.py --package pkg.json --platforms zhihu --mode auto
    python publisher.py --package pkg.json --platforms csdn,devto --workers 4
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import datetime as _dt
import hashlib
import json
import os
import sys
sys.dont_write_bytecode = True  # 交付包禁止生成 .pyc 字节码缓存（防上传被拒）
import urllib.request
from html import escape
from urllib.parse import urlencode
from pathlib import Path
from typing import Callable, Optional

try:
    import runtime_paths as rp
    from content_generator import has_placeholder
except ImportError:  # 以脚本方式直接执行时 scripts/ 不在 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import runtime_paths as rp
    from content_generator import has_placeholder

SKILL_ROOT = rp.SKILL_ROOT
PLATFORMS_JSON = rp.registry("platforms.json")
AI_ENGINES_JSON = rp.registry("ai_engines.json")
PUBLISH_LOG = rp.publish_log()
DEFAULT_OUTPUT = rp.draft_dir()
PROFILE_DIR = rp.profile_dir()
SHOTS_DIR = rp.shots_dir()


# ---------------------------------------------------------------- 注册表
def load_platforms(path: Optional[Path] = None) -> dict:
    with open(path or PLATFORMS_JSON, encoding="utf-8") as f:
        return json.load(f)


def lookup_platform(pid: str, registry: Optional[dict] = None) -> Optional[dict]:
    registry = registry or load_platforms()
    for region in ("cn", "global"):
        cfg = registry.get(region, {}).get(pid)
        if cfg:
            cfg = dict(cfg)
            cfg["id"] = pid
            cfg["region"] = region
            return cfg
    return None


def load_engines(path: Optional[Path] = None) -> dict:
    with open(path or AI_ENGINES_JSON, encoding="utf-8") as f:
        return json.load(f).get("engines", {})


def resolve_engine_platforms(engine_ids: list[str]) -> tuple[list[str], list[str]]:
    """把 AI 平台（豆包/DeepSeek/GPT/千问…）解析为实际投放渠道。
    返回 (平台 id 去重保序列表, 未知引擎列表)。"""
    engines = load_engines()
    platforms: list[str] = []
    unknown: list[str] = []
    for eid in engine_ids:
        cfg = engines.get(eid)
        if cfg is None:
            unknown.append(eid)
            continue
        for ch in cfg.get("channels", []):
            if ch not in platforms:
                platforms.append(ch)
    return platforms, unknown


# ---------------------------------------------------------------- 工具
def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# 明确"这一批没发出去"的状态：退出码与调度重试都按未完成处理
BLOCKED_STATUSES = ("failed", "unknown_platform", "placeholder_blocked")


def placeholder_blockers(package: dict, articles: list[dict]) -> list[str]:
    """投放前的占位符闸门（三条铁律之一：模板没填完不许发）。

    发出去的 `[请填写]` 不是"占位"，而是一条没有答案的问题：AI 引擎抓到这种
    段落只会判定稿件没有信息量，用户看到的却是"已经投出去了"。
    """
    out: list[str] = []
    for a in articles:
        for field in ("title", "body"):
            if has_placeholder(str(a.get(field, ""))):
                out.append(f"文章 {a.get('id') or a.get('title', '?')[:16]} 的{field}")
    for f in package.get("faq") or []:
        if has_placeholder(str(f.get("answer", ""))):
            out.append(f"FAQ「{str(f.get('question', ''))[:16]}」的答案")
    for t in package.get("title_variants") or []:
        if has_placeholder(str(t)):
            out.append("标题变体")
            break
    return out


def read_log(log_path: Optional[Path] = None) -> list[dict]:
    path = log_path or PUBLISH_LOG
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # 损坏行隔离，不影响整体
    return records


def append_log(record: dict, log_path: Optional[Path] = None) -> None:
    path = log_path or PUBLISH_LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def build_log_index(records: list[dict]) -> dict[str, list[dict]]:
    """单遍构建 平台->成功记录 索引（v1.3.0 性能：多平台预检免于逐平台全表扫描）。"""
    index: dict[str, list[dict]] = {}
    for r in records:
        if r.get("status") == "success":
            index.setdefault(str(r.get("platform", "")), []).append(r)
    return index


def check_rate_limit(pid: str, cfg: dict, records: Optional[list[dict]] = None,
                     index: Optional[dict[str, list[dict]]] = None,
                     now: Optional[_dt.datetime] = None) -> Optional[str]:
    """返回拒绝原因；None 表示放行。传 index 走单遍索引，传 records 走旧全扫（兼容）。"""
    now = now or _dt.datetime.now()
    plat_ok = (index or {}).get(pid)
    if plat_ok is None:
        plat_ok = [r for r in (records or [])
                   if r.get("platform") == pid and r.get("status") == "success"]
    today = now.strftime("%Y-%m-%d")
    today_count = sum(1 for r in plat_ok if str(r.get("ts", "")).startswith(today))
    if today_count >= cfg.get("daily_limit", 3):
        return f"{pid} 已达今日上限 {cfg.get('daily_limit')} 篇"
    if plat_ok:
        last_ts = max(str(r.get("ts", "")) for r in plat_ok)
        try:
            last_dt = _dt.datetime.fromisoformat(last_ts)
        except ValueError:
            return None
        interval = cfg.get("min_interval_hours", 24)
        if (now - last_dt).total_seconds() < interval * 3600:
            return f"{pid} 距上次发布不足 {interval} 小时（防风控节奏）"
    return None


def apply_utm(body: str, product_url: str, platform: str, package_id: str) -> tuple[str, str]:
    """把正文中的产品官网链接替换为带 UTM 追踪参数的版本（广告投放效果归因）。

    返回 (新正文, 追踪链接)；product_url 为空、正文未出现、或链接本身已带
    utm_source 时原样返回、追踪链接为空。
    """
    if not product_url or product_url not in body or "utm_source=" in product_url:
        return body, ""
    sep = "&" if "?" in product_url else "?"
    # 参数值走 urlencode：平台 id / package_id 里出现空格、&、= 时，
    # 直接拼串会让链接在第一个特殊字符处断掉，归因数据静默丢失。
    query = urlencode({"utm_source": platform, "utm_medium": "geo",
                       "utm_campaign": package_id[:24]})
    tagged = f"{product_url}{sep}{query}"
    return body.replace(product_url, tagged), tagged


def select_article(package: dict, article_id: Optional[str]) -> dict:
    articles = package.get("articles", [])
    if not articles:
        raise ValueError("内容包中没有文章")
    if article_id:
        for a in articles:
            if a.get("id") == article_id:
                return a
        raise ValueError(f"未找到文章 id: {article_id}")
    return articles[0]


# ---------------------------------------------------------------- 手动兜底
def _html_block(tag: str, text: str) -> str:
    return f"<{tag}>{escape(text, quote=False)}</{tag}>"


def _md_to_simple_html(md: str) -> str:
    """极简 Markdown->HTML（标题/列表/加粗/段落），供富文本注入与 WordPress 正文。

    每段文本必须转义：正文可能来自 from-article 抓取的陌生网页或 AI 生成内容，
    一句 <img src=x onerror=...> 经 innerHTML 落进平台编辑器、或经 WordPress API
    存进用户自己的站点，就是现成的存储型 XSS。转义不改变正常稿件的显示效果——
    正文里的裸 < 以前也只是把编辑器搞坏。
    """
    out = []
    for line in md.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("### "):
            out.append(_html_block("h3", s[4:]))
        elif s.startswith("## "):
            out.append(_html_block("h2", s[3:]))
        elif s.startswith("# "):
            out.append(_html_block("h1", s[2:]))
        elif s.startswith("- "):
            out.append(_html_block("li", s[2:]))
        else:
            out.append(_html_block("p", s.replace("**", "")))
    return "\n".join(out)


def publish_manual(package: dict, article: dict, cfg: dict, out_dir: Path) -> dict:
    """生成按平台排版的成品稿 + 操作步骤。"""
    pid = cfg["id"]
    plat_dir = Path(out_dir) / "manual" / pid / package["package_id"]
    plat_dir.mkdir(parents=True, exist_ok=True)
    title = (package.get("title_variants") or [article["title"]])[0]

    md_file = plat_dir / "article.md"
    md_file.write_text(f"# {title}\n\n{article['body']}\n", encoding="utf-8")

    steps = [
        f"平台: {cfg.get('name', pid)} ({cfg.get('region', '')})",
        f"发布页: {cfg.get('publish_url') or '(见操作指引)'}",
        "",
        "操作步骤:",
        "1. 在浏览器登录该平台账号",
        "2. 打开发布页，粘贴 article.md 中的标题与正文",
    ]
    if cfg.get("editor") == "rich_text":
        steps.append("3. 该平台为富文本编辑器：建议保留小标题层级，表格可转为段落")
    else:
        steps.append("3. 该平台支持 Markdown，可直接粘贴")
    steps += [
        "4. 发布前检查：无极限词、链接可访问、配图完整",
        "5. 发布后将文章链接回填给 scheduler（log_publish 记录）",
        "",
        f"GEO 提示: {cfg.get('geo_note', '')}",
    ]
    (plat_dir / "instructions.txt").write_text("\n".join(steps), encoding="utf-8")
    if package.get("faq"):
        faq_txt = "\n\n".join(f"Q: {f['question']}\nA: {f['answer']}" for f in package["faq"])
        (plat_dir / "faq.txt").write_text(faq_txt, encoding="utf-8")

    return {"mode": "manual", "status": "draft_ready",
            "artifacts": [str(md_file)], "url": "",
            "note": f"成品稿已生成于 {plat_dir}，请手动发布"}


def _http_get_json(url: str, headers: dict, timeout: int = 30) -> dict:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


# ---------------------------------------------------------------- API 投放
def _http_post_json(url: str, headers: dict, payload: dict, timeout: int = 30) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="replace")
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return {"raw": body}


def publish_api(package: dict, article: dict, cfg: dict,
                post_json: Callable = _http_post_json,
                get_json: Callable = _http_get_json,
                env: Optional[dict] = None) -> dict:
    """官方 API 直发。密钥从环境变量读取，缺失时降级为失败（由上层转手动）。"""
    env = env if env is not None else dict(os.environ)
    pid = cfg["id"]
    title = (package.get("title_variants") or [article["title"]])[0]
    body_md = article["body"]

    if pid == "devto":
        key = env.get("DEVTO_API_KEY", "")
        if not key:
            return {"mode": "api", "status": "skipped", "url": "",
                    "error": "缺少 DEVTO_API_KEY 环境变量"}
        resp = post_json(
            "https://dev.to/api/articles",
            {"api-key": key, "Content-Type": "application/json"},
            {"article": {"title": title, "body_markdown": body_md,
                         "published": True,
                         "tags": package.get("keywords", [])[:4]}})
        url = resp.get("url", "")
        if url:
            return {"mode": "api", "status": "success", "url": url, "error": ""}
        return {"mode": "api", "status": "failed", "url": "",
                "error": json.dumps(resp, ensure_ascii=False)[:300]}

    if pid == "medium":
        token = env.get("MEDIUM_TOKEN", "")
        if not token:
            return {"mode": "api", "status": "skipped", "url": "",
                    "error": "缺少 MEDIUM_TOKEN 环境变量"}
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        me = get_json("https://api.medium.com/v1/me", headers)
        uid = (me.get("data") or {}).get("id", "")
        if not uid:
            return {"mode": "api", "status": "failed", "url": "",
                    "error": "无法获取 Medium 用户 id，请检查 MEDIUM_TOKEN"}
        resp = post_json(
            f"https://api.medium.com/v1/users/{uid}/posts", headers,
            {"title": title, "contentFormat": "markdown", "content": f"# {title}\n\n{body_md}",
             "publishStatus": "public"})
        url = (resp.get("data") or {}).get("url", "")
        if url:
            return {"mode": "api", "status": "success", "url": url, "error": ""}
        return {"mode": "api", "status": "failed", "url": "",
                "error": json.dumps(resp, ensure_ascii=False)[:300]}

    if pid == "hashnode":
        token, pub_id = env.get("HASHNODE_TOKEN", ""), env.get("HASHNODE_PUB_ID", "")
        if not token or not pub_id:
            return {"mode": "api", "status": "skipped", "url": "",
                    "error": "缺少 HASHNODE_TOKEN / HASHNODE_PUB_ID 环境变量"}
        query = """mutation($input: PublishPostInput!) {
          publishPost(input: $input) { post { id url } } }"""
        resp = post_json(
            "https://gql.hashnode.com/",
            {"Authorization": token, "Content-Type": "application/json"},
            {"query": query,
             "variables": {"input": {"publicationId": pub_id, "title": title,
                                     "contentMarkdown": body_md}}})
        post = ((resp.get("data") or {}).get("publishPost") or {}).get("post") or {}
        if post.get("url"):
            return {"mode": "api", "status": "success", "url": post["url"], "error": ""}
        return {"mode": "api", "status": "failed", "url": "",
                "error": json.dumps(resp, ensure_ascii=False)[:300]}

    if pid == "wordpress":
        # v1.3.0：自有 WordPress 站直发（REST API + 应用密码），
        # 自有域名内容是 GEO 的可控基本盘
        site = env.get("WORDPRESS_SITE", "").rstrip("/")
        user, app_pw = env.get("WORDPRESS_USER", ""), env.get("WORDPRESS_APP_PASSWORD", "")
        if not site or not user or not app_pw:
            return {"mode": "api", "status": "skipped", "url": "",
                    "error": "缺少 WORDPRESS_SITE / WORDPRESS_USER / WORDPRESS_APP_PASSWORD 环境变量"}
        basic = base64.b64encode(f"{user}:{app_pw}".encode()).decode()
        resp = post_json(
            f"{site}/wp-json/wp/v2/posts",
            {"Authorization": f"Basic {basic}", "Content-Type": "application/json"},
            {"title": title, "content": _md_to_simple_html(body_md),
             "status": "publish", "format": "standard"})
        url = resp.get("link", "")
        if url:
            return {"mode": "api", "status": "success", "url": url, "error": ""}
        return {"mode": "api", "status": "failed", "url": "",
                "error": json.dumps(resp, ensure_ascii=False)[:300]}

    return {"mode": "api", "status": "skipped", "url": "",
            "error": f"平台 {pid} 无 API 实现"}


# ---------------------------------------------------------------- Playwright 投放
def publish_playwright(package: dict, article: dict, cfg: dict,
                       auto_submit: bool = False, headless: bool = False,
                       profile_root: Optional[Path] = None,
                       shots_dir: Optional[Path] = None) -> dict:
    """驱动持久化浏览器配置（已登录态）填写内容。默认停在发布按钮前。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"mode": "playwright", "status": "skipped", "url": "",
                "error": "未安装 playwright（pip install playwright && playwright install chromium）"}

    pid = cfg["id"]
    selectors = cfg.get("selectors") or {}
    title = (package.get("title_variants") or [article["title"]])[0]
    profile_root = profile_root or PROFILE_DIR
    shots_dir = Path(shots_dir or SHOTS_DIR)
    shot = shots_dir / f"{pid}_{package['package_id']}_error.png"
    page = None

    try:
        user_dir = Path(profile_root) / pid
        user_dir.mkdir(parents=True, exist_ok=True)
        shots_dir.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(str(user_dir), headless=headless)
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(cfg["publish_url"], wait_until="domcontentloaded", timeout=60000)
                # 标题
                title_sel = selectors.get("title")
                if title_sel:
                    page.wait_for_selector(title_sel, timeout=30000)
                    page.fill(title_sel, title)
                # 正文
                body_sel = selectors.get("body")
                if body_sel and cfg.get("editor") == "rich_text":
                    page.click(body_sel)
                    page.evaluate(
                        "([sel, html]) => { const el = document.querySelector(sel); "
                        "if (el) el.innerHTML = html; }",
                        [body_sel, _md_to_simple_html(article["body"])])
                elif body_sel:
                    page.fill(body_sel, article["body"])
                shot = shots_dir / f"{pid}_{package['package_id']}_preview.png"
                page.screenshot(path=str(shot), full_page=False)
                if auto_submit and selectors.get("publish_button"):
                    page.click(selectors["publish_button"])
                    page.wait_for_timeout(3000)
                    confirm = selectors.get("confirm_button")
                    if confirm and page.locator(confirm).count():
                        page.click(confirm)
                        page.wait_for_timeout(3000)
                    return {"mode": "playwright", "status": "success",
                            "url": page.url, "error": "",
                            "note": f"已自动提交，截图: {shot}"}
                result = {"mode": "playwright", "status": "needs_confirm",
                          "url": page.url, "error": "",
                          "note": f"标题正文已填写，浏览器停在发布按钮前，请人工确认后点击发布。截图: {shot}"}
                if not headless:
                    try:
                        input(">> 请在浏览器中检查并点击发布，完成后按 Enter 关闭浏览器...")
                    except (EOFError, KeyboardInterrupt):
                        pass
                return result
            finally:
                ctx.close()
    except Exception as exc:  # noqa: BLE001
        # 打不开页面/选择器超时/浏览器没装好，都必须是"这一条失败"，
        # 不能让整个批量投放中断——其余平台的发布机会比一张错误截图值钱。
        if page is not None:
            try:
                page.screenshot(path=str(shot))
                note = f"截图: {shot}"
            except Exception:  # noqa: BLE001
                note = ""
        else:
            note = ""
        return {"mode": "playwright", "status": "failed", "url": "",
                "error": f"{type(exc).__name__}: {exc}", "note": note}


# ---------------------------------------------------------------- 调度入口
def _attempt(mode: str, fn: Callable, *args, **kwargs) -> dict:
    """执行一次自动化投放，未捕获异常一律收敛成 failed 结果。

    API 抛 HTTPError（401/429）、浏览器启动失败，都该走降级出成品稿这条路，
    而不是把异常抛到调用方——抛出去的话这一条既没发布也没稿子。
    """
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return {"mode": mode, "status": "failed", "url": "",
                "error": f"{type(exc).__name__}: {exc}"}


def publish_one(package: dict, article: dict, cfg: dict, mode: str,
                out_dir: Path, auto_submit: bool, headless: bool,
                post_json: Callable = _http_post_json,
                get_json: Callable = _http_get_json,
                env: Optional[dict] = None) -> dict:
    """单平台投放：按注册表路由，自动化失败自动降级为手动成品稿。

    降级时必须把失败原因留在 error/degraded_from 里：成品稿只是"没白跑"，
    不等于投放成功。丢掉原因的话批量任务会把它记成一次正常完成，
    调度器不再重试，用户也永远不知道某个平台的密钥其实失效了。
    """
    automation = cfg.get("automation", "manual")

    if mode in ("auto", "api") and automation == "api":
        result = _attempt("api", publish_api, package, article, cfg,
                          post_json=post_json, get_json=get_json, env=env)
        if result.get("status") != "success":
            return _degrade(result, "api", publish_manual(package, article, cfg, out_dir))
    if mode == "auto" and automation == "playwright":
        result = _attempt("playwright", publish_playwright, package, article, cfg,
                          auto_submit=auto_submit, headless=headless)
        if result.get("status") in ("failed", "skipped"):
            return _degrade(result, "playwright",
                            publish_manual(package, article, cfg, out_dir))
    return publish_manual(package, article, cfg, out_dir)


def _degrade(original: dict, from_mode: str, draft: dict) -> dict:
    """自动化失败 -> 手动成品稿，同时保留失败原因供上层判定与重试。"""
    reason = original.get("error") or f"{from_mode} 状态 {original.get('status', '')}"
    draft["error"] = str(reason)[:300]
    draft["degraded_from"] = from_mode
    draft["auto_status"] = original.get("status", "")
    draft["note"] = f"自动化未成功（{reason}），已降级为手动成品稿"
    return draft


def run(package_path: Path, platform_ids: list[str], mode: str = "auto",
        article_id: Optional[str] = None, out_dir: Optional[Path] = None,
        auto_submit: bool = False, headless: bool = False,
        dry_run: bool = False, force: bool = False,
        workers: int = 1, rotate_variants: bool = False, utm: bool = False,
        parallel_browsers: bool = False,
        log_path: Optional[Path] = None,
        post_json: Optional[Callable] = None,
        get_json: Optional[Callable] = None) -> list[dict]:
    """批量投放：预检（去重/节奏，单遍索引）-> 执行（可并行）-> 按输入顺序落盘。

    v1.3.0 并行策略：API 与手动渠道在 workers>1 时进线程池并行；浏览器渠道
    （automation=playwright）默认串行执行——持久化登录态与人工发布确认不
    适合并发，显式传 parallel_browsers=True 才并入并行池。日志写入只在主
    线程按平台输入顺序进行，保证 jsonl 顺序可复现。
    rotate_variants：未指定 article 时把多文章变体按平台轮换分配（A/B 轮投），
    投放记录带 variant 字段，回测探针继承，形成变体×曝光率对比。
    utm：把正文中出现的产品官网链接替换为带 utm_source=平台 的追踪链接。
    """
    package = json.loads(Path(package_path).read_text(encoding="utf-8"))
    articles = package.get("articles", [])
    if not articles:
        raise ValueError("内容包中没有文章")
    out_dir = Path(out_dir or DEFAULT_OUTPUT)
    records = read_log(log_path)
    index = build_log_index(records)
    product_url = (package.get("product") or {}).get("url", "")
    results = []
    # v1.1.1 修复：平台 id 去重（保序），防止重复投放与日志重复记录
    platform_ids = list(dict.fromkeys(platform_ids))

    # ---- 占位符闸门：模板稿没补全就整批拒绝（--force 才放行） ----
    blockers = placeholder_blockers(package, articles)
    if blockers and not force:
        return [{"platform": pid, "status": "placeholder_blocked",
                 "error": f"内容包还有未补全的占位符：{'；'.join(blockers[:3])}"
                          f"{' 等' if len(blockers) > 3 else ''}。"
                          "补全真实信息后再投（确认无碍可 --force）"}
                for pid in platform_ids]

    # ---- 阶段 1：预检（串行，纯内存操作，多平台共享单遍索引） ----
    plans: list[dict] = []  # {platform, cfg, article, c_hash}
    for seq, pid in enumerate(platform_ids):
        cfg = lookup_platform(pid)
        if cfg is None:
            results.append({"platform": pid, "status": "unknown_platform",
                            "error": "平台不在注册表中，请检查 data/platforms.json"})
            continue
        # 变体轮投：未指定文章且开启轮投时，按平台序号取模分配变体
        if article_id:
            article = select_article(package, article_id)
        elif rotate_variants and len(articles) > 1:
            article = articles[seq % len(articles)]
        else:
            article = articles[0]
        tagged = ""
        if utm:
            article = dict(article)  # 不改内容包里的原稿
            article["body"], tagged = apply_utm(
                article["body"], product_url, pid, package["package_id"])
        # 指纹按"真正交付出去的那份正文"计算：UTM 改写后再算，重跑才能识别为同一篇
        c_hash = content_hash(article["body"])
        dup = [r for r in index.get(pid, [])
               if r.get("package_id") == package["package_id"]
               and r.get("content_hash") == c_hash]
        if dup and not force:
            results.append({"platform": pid, "status": "duplicate_skipped",
                            "error": "该内容已在此平台成功发布（--force 可强制重发）"})
            continue
        rate_err = check_rate_limit(pid, cfg, index=index)
        if rate_err and not force:
            results.append({"platform": pid, "status": "rate_limited", "error": rate_err})
            continue
        if dry_run:
            results.append({"platform": pid, "status": "dry_run",
                            "plan": f"mode={mode} automation={cfg.get('automation')} "
                                    f"article={article['id']} title={article['title'][:40]}"})
            continue
        plans.append({"platform": pid, "cfg": cfg, "article": article,
                      "c_hash": c_hash, "utm_url": tagged})

    if not plans:
        return results

    # ---- 阶段 2：执行（浏览器渠道串行，其余可并行） ----
    def _exec(plan: dict) -> dict:
        """单平台执行：任何异常都收敛成 failed，一个平台不能拖垮整批。"""
        try:
            res = publish_one(package, plan["article"], plan["cfg"], mode=mode,
                              out_dir=out_dir, auto_submit=auto_submit,
                              headless=headless,
                              **({"post_json": post_json} if post_json else {}),
                              **({"get_json": get_json} if get_json else {}))
        except Exception as exc:  # noqa: BLE001
            res = {"mode": "manual", "status": "failed", "url": "",
                   "error": f"{type(exc).__name__}: {exc}"}
        res["_tagged_url"] = plan.get("utm_url", "")
        return res

    is_browser = lambda cfg: cfg.get("automation") == "playwright"  # noqa: E731
    pool_jobs = [p for p in plans if not is_browser(p["cfg"]) or parallel_browsers]
    serial_jobs = [p for p in plans if is_browser(p["cfg"]) and not parallel_browsers]

    outcomes: dict[str, dict] = {}
    if workers > 1 and len(pool_jobs) > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {pool.submit(_exec, p): p["platform"] for p in pool_jobs}
            for fut in concurrent.futures.as_completed(future_map):
                pid = future_map[fut]
                try:
                    outcomes[pid] = fut.result()
                except Exception as exc:  # noqa: BLE001 单平台异常不阻断批次
                    outcomes[pid] = {"mode": "manual", "status": "failed",
                                     "url": "", "error": f"{type(exc).__name__}: {exc}"}
    else:
        for p in pool_jobs:
            outcomes[p["platform"]] = _exec(p)
    for p in serial_jobs:
        outcomes[p["platform"]] = _exec(p)

    # ---- 阶段 3：主线程按输入顺序写日志（顺序稳定，无需加锁） ----
    for p in plans:
        pid, article, c_hash = p["platform"], p["article"], p["c_hash"]
        res = outcomes[pid]
        tagged = res.pop("_tagged_url", "")
        record = {
            "ts": _dt.datetime.now().isoformat(timespec="seconds"),
            "package_id": package["package_id"],
            "package_path": str(package_path),
            "platform": pid,
            "article_id": article["id"],
            "variant": article.get("variant", ""),
            "content_hash": c_hash,
            "mode": res.get("mode"),
            "status": res.get("status"),
            "url": res.get("url", ""),
            "error": res.get("error", ""),
            "note": res.get("note", ""),
        }
        # 受众/场景是闭环多维分析的维度源头：随内容包一路带到回测探针。
        # 老内容包没有 targeting 时这些字段干脆不写，保持日志向后兼容。
        targeting = package.get("targeting") or {}
        audiences = targeting.get("audiences") or []
        scenarios = targeting.get("scenarios") or []
        if audiences:
            record["audience"] = ",".join(
                (a.get("name") or a.get("id") or "") if isinstance(a, dict) else str(a)
                for a in audiences)
        if scenarios:
            record["scenario"] = ",".join(
                (s.get("name") or s.get("id") or "") if isinstance(s, dict) else str(s)
                for s in scenarios)
            queries = [q for s in scenarios if isinstance(s, dict)
                       for q in (s.get("queries") or [])]
            if queries:
                record["queries"] = queries[:8]
        if targeting.get("campaign_id"):
            record["campaign_id"] = targeting["campaign_id"]
        if res.get("degraded_from"):
            # 降级标记必须落盘：调度器与退出码靠它判断"这一条其实没发出去"，
            # 只留在内存里的话，定时任务会把降级记成一次正常完成。
            record["degraded_from"] = res["degraded_from"]
            record["auto_status"] = res.get("auto_status", "")
        if tagged:
            record["utm"] = True
            record["utm_url"] = tagged
        append_log(record, log_path)
        records.append(record)
        if record["status"] == "success":
            index.setdefault(pid, []).append(record)
        results.append({"platform": pid, **record})
    return results


# ---------------------------------------------------------------- CLI
def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="GEO 内容投放执行器")
    ap.add_argument("--package", required=True, help="内容包 JSON 路径")
    ap.add_argument("--platforms", default="", help="逗号分隔平台 id，如 zhihu,csdn,medium")
    ap.add_argument("--engines", default="",
                    help="按 AI 平台解析渠道，逗号分隔：doubao,deepseek,chatgpt,qianwen,kimi,wenxin,yuanbao,perplexity")
    ap.add_argument("--mode", default="auto", choices=["auto", "manual", "api"],
                    help="auto=按注册表路由；manual=只出成品稿；api=仅 API 渠道")
    ap.add_argument("--article", default=None, help="内容包中的文章 id（默认第一篇）")
    ap.add_argument("--out-dir", default=None, help="手动成品稿输出目录")
    ap.add_argument("--auto-submit", action="store_true",
                    help="浏览器自动化时自动点击发布按钮（默认停在发布前等人工确认）")
    ap.add_argument("--headless", action="store_true", help="无头模式运行浏览器")
    ap.add_argument("--dry-run", action="store_true", help="只打印投放计划")
    ap.add_argument("--force", action="store_true", help="忽略去重与节奏限制")
    ap.add_argument("--workers", type=int, default=1,
                    help="并行投放线程数（v1.3.0）。API/手动渠道并行执行，浏览器渠道默认串行；推荐 4")
    ap.add_argument("--rotate-variants", action="store_true",
                    help="多文章变体按平台轮换分配（A/B 轮投，回测按变体对比曝光率）")
    ap.add_argument("--utm", action="store_true",
                    help="为正文中的产品链接追加 utm_source/medium/campaign 追踪参数")
    ap.add_argument("--parallel-browsers", action="store_true",
                    help="允许浏览器自动化渠道也并行执行（各平台独立登录档，确认无误再用）")
    args = ap.parse_args(argv)

    if not Path(args.package).exists():
        print(f"[FAIL] 内容包不存在: {args.package}", file=sys.stderr)
        return 2
    platforms = [p.strip() for p in args.platforms.split(",") if p.strip()]
    if args.engines:
        engine_ids = [e.strip() for e in args.engines.split(",") if e.strip()]
        resolved, unknown = resolve_engine_platforms(engine_ids)
        if unknown:
            print(f"[WARN] 未知 AI 引擎: {', '.join(unknown)}（可用: "
                  f"{', '.join(load_engines())}）", file=sys.stderr)
        for ch in resolved:
            if ch not in platforms:
                platforms.append(ch)
    if not platforms:
        print("[FAIL] 未解析出任何投放平台，请检查 --platforms/--engines", file=sys.stderr)
        return 2
    results = run(Path(args.package), platforms, mode=args.mode, article_id=args.article,
                  out_dir=Path(args.out_dir) if args.out_dir else None,
                  auto_submit=args.auto_submit, headless=args.headless,
                  dry_run=args.dry_run, force=args.force,
                  workers=max(1, args.workers), rotate_variants=args.rotate_variants,
                  utm=args.utm, parallel_browsers=args.parallel_browsers)
    print(json.dumps(results, ensure_ascii=False, indent=2))
    hard = [r for r in results if r.get("status") in BLOCKED_STATUSES]
    degraded = [r for r in results if r.get("degraded_from")]
    for r in hard:
        tag = "[BLOCKED]" if r["status"] == "placeholder_blocked" else "[FAIL]"
        print(f"{tag} {r.get('platform')}: {r.get('error', '')}", file=sys.stderr)
    for r in degraded:
        print(f"[DEGRADED] {r['platform']}: {r.get('error', '')} —— 只出了手动成品稿，"
              f"文章没有真的发布", file=sys.stderr)
    return 1 if (hard or degraded) else 0


if __name__ == "__main__":
    sys.exit(main())
