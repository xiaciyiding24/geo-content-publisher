#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交付前自检：包必须干净可上传，而且文档里的每个数字、每条命令都得是真的。

pytest 只有在装好依赖的开发机上才跑得动，上传平台不看测试。所以发布关必须是一个
独立脚本：从包外也能跑，只读扫描，任何一项不过就退出码 1。

检查项:
    1 结构完整    必备文件在位，SKILL.md 不超行数上限
    2 交付清洁    无二进制/字节码/日志/备份，运行数据与登录档不在包内
    3 版本链      SKILL.md frontmatter、代码 VERSION、两份注册表 version 完全一致
    4 文档对账    文档写出的每条 `scripts/x.py 子命令 --开关` 在代码里真的存在
    5 数字对账    平台数、引擎数、引擎 id 清单、打分项与满分权重取自代码
    6 清单对账    Bundled Files 与实际文件双向一致；体积在上传上限内

用法:
    python scripts/delivery_check.py            # 只报问题
    python scripts/delivery_check.py --json     # 结构化输出
    python scripts/delivery_check.py --clean    # 清可再生的缓存（绝不动用户数据）
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # 自检脚本自己不许留 .pyc（交付红线）

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_ROOT / "scripts"
DATA_DIR = SKILL_ROOT / "data"

# 与 tests/test_structure.py 保持同一套口径
BINARY_EXTS = {".pyc", ".pyo", ".png", ".jpg", ".jpeg", ".gif", ".db",
               ".sqlite", ".sqlite3", ".docx", ".xlsx", ".pptx", ".pdf",
               ".zip", ".7z", ".rar", ".exe", ".dll", ".so", ".dylib"}
SCRUB_EXTS = {".log", ".tmp", ".bak", ".jsonl", ".old", ".new"}
CACHE_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
REGISTRY_NAMES = ("platforms.json", "ai_engines.json")
SKIP_PARTS = {".git", ".venv", "venv", "node_modules", ".idea"}
DOC_ASSET = "assets/cover.png"  # README 功能配图：唯一豁免的文档资产
SKILL_MD_LIMIT = 450
UPLOAD_BYTES_LIMIT = 3 * 1024 * 1024   # 技能上传路径上限
SECRET_KEY_RE = re.compile(r"(api_key|apikey|token|password|secret|cookie)", re.I)


def _walk(root: Path):
    for p in sorted(root.rglob("*")):
        if SKIP_PARTS & set(p.relative_to(root).parts):
            continue
        yield p


# ---------------------------------------------------------------- 1 结构
def check_structure(root: Path) -> list[str]:
    bad = []
    for rel in ("SKILL.md", "scripts", "data", "references", "tests"):
        if not (root / rel).exists():
            bad.append(f"缺少必备文件/目录: {rel}")
    md = root / "SKILL.md"
    if md.exists():
        n = len(md.read_text(encoding="utf-8").splitlines())
        if n > SKILL_MD_LIMIT:
            bad.append(f"SKILL.md {n} 行，超上限 {SKILL_MD_LIMIT}")
    return bad


# ---------------------------------------------------------------- 2 清洁
def scan_cleanliness(root: Path) -> list[str]:
    bad = []
    for p in _walk(root):
        if not p.exists():
            continue
        rel = p.relative_to(root)
        if p.is_file() and rel.as_posix() == DOC_ASSET:
            continue
        if p.is_dir():
            if p.name in CACHE_DIRS and any(p.iterdir()):
                bad.append(f"缓存目录（用 --clean 清除）: {rel}")
            if p.name == "browser-profiles":
                bad.append(f"浏览器登录档在包内（含 Cookie，严禁上传）: {rel}")
            continue
        if p.suffix.lower() in BINARY_EXTS:
            bad.append(f"二进制产物（平台会拒收）: {rel}")
        elif p.suffix.lower() in SCRUB_EXTS or ".corrupt-" in p.name:
            bad.append(f"日志/临时/备份残留: {rel}")
        elif p.name in {".env", "credentials.json", "cookies.json"}:
            bad.append(f"凭据文件不得入包: {rel}")
    # 包内 data/ 只允许两份只读注册表
    data = root / "data"
    if data.is_dir():
        extra = [p.name for p in sorted(data.iterdir())
                 if p.name not in REGISTRY_NAMES]
        if extra:
            bad.append(f"data/ 混入运行数据（用户历史，不得随包上传）: {extra}")
    return bad


def clean_caches(root: Path) -> list[str]:
    """只删可再生的缓存；用户历史、日志、队列、登录档一律不碰。"""
    removed = []
    for p in _walk(root):
        if p.is_dir() and p.name in CACHE_DIRS:
            for f in sorted(p.rglob("*")):
                if f.is_file():
                    removed.append(str(f.relative_to(root)))
                    f.unlink(missing_ok=True)
            p.rmdir()
    return removed


# ---------------------------------------------------------------- 3 版本链
def frontmatter_version(md_text: str) -> str:
    m = re.search(r"^version:\s*([\d.]+)\s*$", md_text, re.M)
    return m.group(1) if m else ""


def check_version_chain(root: Path) -> list[str]:
    md = (root / "SKILL.md").read_text(encoding="utf-8")
    want = frontmatter_version(md)
    if not want:
        return ["SKILL.md frontmatter 缺 version"]
    bad = []
    sys.path.insert(0, str(root / "scripts"))
    try:
        import content_generator as cg  # noqa: E402
        if cg.VERSION != want:
            bad.append(f"content_generator.VERSION={cg.VERSION} ≠ SKILL.md {want}")
    except Exception as exc:  # pragma: no cover - 依赖缺失时才走到
        bad.append(f"无法导入 content_generator 校版本: {exc}")
    for name in REGISTRY_NAMES:
        ver = _load_json(root / "data" / name).get("version", "")
        if ver != want:
            bad.append(f"data/{name} version={ver} ≠ SKILL.md {want}")
    for label, pat in (("description_zh", r"skill v(\d+\.\d+\.\d+)"),
                       ("description_en", r"skill v(\d+\.\d+\.\d+)")):
        for m in re.finditer(pat, md):
            if m.group(1) != want:
                bad.append(f"{label} 里写的是 v{m.group(1)}，应为 v{want}")
    return bad


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------- 4 文档命令
_SUB_RE = re.compile(r"add_parser\(\s*[\"']([\w-]+)[\"']")
_FLAG_RE = re.compile(r"add_argument\(\s*[\"'](--[\w-]+)[\"']")
_CMD_RE = re.compile(r"(?:^|[\s\"'`(])(?:\S*/)?scripts/([a-z_]+)\.py\b")


def script_cli(py_file: Path) -> tuple[set[str], set[str]]:
    text = py_file.read_text(encoding="utf-8")
    return set(_SUB_RE.findall(text)), set(_FLAG_RE.findall(text))


def _logical_lines(md_text: str) -> list[str]:
    """把反斜杠续行合并成一行，命令与它的开关不能拆开看。"""
    out, buf = [], ""
    for raw in md_text.splitlines():
        line = raw.rstrip()
        if buf:
            buf = buf + " " + line.strip()
        else:
            buf = line
        if buf.endswith("\\"):
            buf = buf[:-1]
            continue
        out.append(buf)
        buf = ""
    if buf:
        out.append(buf)
    return out


def check_command_claims(md_text: Path | str, scripts_dir: Path) -> list[str]:
    """文档里写出来的子命令/开关必须在脚本的 argparse 里真的存在。"""
    text = Path(md_text).read_text(encoding="utf-8") if isinstance(md_text, Path) else md_text
    clis = {p.stem: script_cli(p) for p in scripts_dir.glob("*.py")}
    bad = []
    for line in _logical_lines(text):
        m = _CMD_RE.search(line)
        if not m:
            continue
        # 只认"真的在调用"的行：路径前出现过 python/python3/py。
        # Bundled Files 那种 "scripts/x.py  说明（子命令A/子命令B）" 是清单不是命令。
        if not re.search(r"\bpython3?\b|(^|[\s\"'])py(\s|\")", line[:m.start()]):
            continue
        stem = m.group(1)
        if stem not in clis:
            bad.append(f"文档调用了不存在的脚本: scripts/{stem}.py")
            continue
        subs, flags = clis[stem]
        rest = line[m.end():]
        tokens = [t.strip("`\"'[](),;") for t in re.split(r"\s+", rest)]
        tokens = [t for t in tokens if t and not t.startswith(("/", ">", "#"))]
        if subs:
            first = next((t for t in tokens if not t.startswith("--")), "")
            if first and first not in subs:
                bad.append(f"scripts/{stem}.py 没有子命令 {first}（可选: {sorted(subs)}）")
        for t in tokens:
            if t.startswith("--") and t not in flags and t != "--help":
                bad.append(f"scripts/{stem}.py 不认得开关 {t}（文档写错了）")
    return bad


def check_docs_match_code(root: Path) -> list[str]:
    bad = []
    docs = [root / "SKILL.md"] + sorted((root / "references").glob("*.md"))
    for doc in docs:
        if doc.is_file():
            bad += check_command_claims(doc, root / "scripts")
    return sorted(set(bad))


# ---------------------------------------------------------------- 5 数字对账
def authoritative_counts(root: Path) -> dict:
    sys.path.insert(0, str(root / "scripts"))
    reg = _load_json(root / "data" / "platforms.json")
    eng = _load_json(root / "data" / "ai_engines.json").get("engines", {})
    counts = {
        "cn": len(reg.get("cn", {})),
        "global": len(reg.get("global", {})),
        "engines": len(eng),
        "engine_ids": sorted(eng),
    }
    counts["platforms"] = counts["cn"] + counts["global"]
    try:
        import content_generator as cg
        score = cg.geo_score({"product": {"name": "x"}, "keywords": ["x"],
                              "faq": [], "articles": [{"title": "t", "body": "b"}]})
        counts["score_items"] = [c["name"] for c in score["checks"]]
        counts["score_max"] = sum(c["max"] for c in score["checks"])
    except Exception:  # pragma: no cover
        counts["score_items"], counts["score_max"] = [], 0
    return counts


def check_number_claims(root: Path) -> list[str]:
    """文档里"活着"的数字必须由代码反查，历史 changelog 除外。"""
    md = (root / "SKILL.md").read_text(encoding="utf-8")
    live = md.split("## Changelog")[0]
    c = authoritative_counts(root)
    bad = []
    for m in re.finditer(r"国内\s*(\d+)\s*[+＋]\s*海外\s*(\d+)", live):
        if (int(m.group(1)), int(m.group(2))) != (c["cn"], c["global"]):
            bad.append(f"文档写 {m.group(0)}，注册表实为 国内{c['cn']}+海外{c['global']}")
    for m in re.finditer(r"=\s*(\d+)\s*个?\s*(?:内容)?平台", live):
        if int(m.group(1)) != c["platforms"]:
            bad.append(f"文档写 {m.group(0).strip()}，注册表实为 {c['platforms']} 平台")
    for m in re.finditer(r"共\s*(\d+)\s*个?\s*内容平台", live):
        if int(m.group(1)) != c["platforms"]:
            bad.append(f"文档写 {m.group(0)}，注册表实为 {c['platforms']} 平台")
    for m in re.finditer(r"(\d+)\s*[-+]\s*AI(?:平台| platforms)", live):
        if int(m.group(1)) != c["engines"]:
            bad.append(f"文档写 {m.group(0)}，AI 引擎注册表实为 {c['engines']} 家")
    for m in re.finditer(r"(\d+)\s*引擎", live):
        if int(m.group(1)) != c["engines"]:
            bad.append(f"文档写 {m.group(0)}，AI 引擎实为 {c['engines']} 家")
    line_m = re.search(r"^.*引擎\s*id.*$", live, re.M)
    if line_m:
        listed = set(re.findall(r"`([a-z0-9_]+)`", line_m.group(0)))
        known = set(c["engine_ids"])
        if listed and listed != known:
            bad.append(f"文档列的引擎 id 与注册表不一致：多写 {sorted(listed - known)}，"
                       f"漏写 {sorted(known - listed)}")
    if c["score_max"] != 100:
        bad.append(f"评分权重合计 {c['score_max']}，不是 100")
    missing = [n for n in c["score_items"] if n not in live]
    if missing:
        bad.append(f"SKILL.md 未逐项说明打分维度（代码共 {len(c['score_items'])} 项）: {missing}")
    for m in re.finditer(r"(\d+)\s*维(?:打分|度)", live):
        if int(m.group(1)) != len(c["score_items"]):
            bad.append(f"文档写 {m.group(0)}，代码实为 {len(c['score_items'])} 项打分")
    bad += check_channel_claims(live, root)
    return bad


def check_channel_claims(live: str, root: Path) -> list[str]:
    """文档写"a,b → N 个渠道: x/y/z"这类映射承诺时，必须与注册表解析结果一致。"""
    bad = []
    try:
        sys.path.insert(0, str(root / "scripts"))
        import publisher as pub
    except Exception:  # pragma: no cover - 依赖缺失时跳过该项
        return bad
    for m in re.finditer(r"([a-z0-9,]+)\s*→\s*(\d+)\s*个渠道[:：]?\s*([\w/]*)", live):
        ids = [e for e in m.group(1).split(",") if e]
        got, unknown = pub.resolve_engine_platforms(ids)
        if unknown:
            bad.append(f"文档用的引擎 id 不在注册表: {unknown}")
            continue
        if int(m.group(2)) != len(got):
            bad.append(f"文档写 {m.group(1)} → {m.group(2)} 个渠道，代码解析为 {len(got)} 个")
        doced = [p for p in m.group(3).split("/") if p]
        if doced and doced != got:
            bad.append(f"文档列的渠道与代码不一致（{m.group(1)}）："
                       f"多写 {sorted(set(doced) - set(got))}，"
                       f"漏写 {sorted(set(got) - set(doced))}")
    return bad


# ---------------------------------------------------------------- 6 清单
def check_bundle_listing(root: Path) -> list[str]:
    md = (root / "SKILL.md").read_text(encoding="utf-8")
    parts = md.split("## Bundled Files", 1)
    if len(parts) < 2:
        return ["SKILL.md 缺 Bundled Files 清单"]
    block = parts[1].split("```", 2)[1] if "```" in parts[1] else parts[1]
    bad, listed = [], set()
    runtime_marker = re.compile(r"运行时生成|严禁打包上传|不随包上传")
    for ln in block.splitlines():
        rel = ln.strip().split()[0] if ln.strip() else ""
        if "/" not in rel or rel.startswith("#"):
            continue
        listed.add(rel)
        exists = (root / rel).exists()
        if runtime_marker.search(ln):
            if exists:
                bad.append(f"清单标注为运行数据、却出现在包里（用户历史泄漏）: {rel}")
        elif not exists:
            bad.append(f"Bundled Files 列出的文件不存在: {rel}")
    actual = ({f"data/{p.name}" for p in (root / "data").glob("*.json")}
              | {f"scripts/{p.name}" for p in (root / "scripts").glob("*.py")}
              | {f"references/{p.name}" for p in (root / "references").glob("*.md")})
    missing = sorted(actual - listed)
    if missing:
        bad.append(f"Bundled Files 漏列: {missing}")
    return bad


def check_size(root: Path) -> list[str]:
    total = sum(p.stat().st_size for p in _walk(root) if p.is_file())
    if total > UPLOAD_BYTES_LIMIT:
        return [f"包体 {total/1048576:.2f} MB 超上传上限 "
                f"{UPLOAD_BYTES_LIMIT//1048576} MB（检查是否混入数据或产物）"]
    return []


# ---------------------------------------------------------------- 汇总
def run_all(root: Path = SKILL_ROOT) -> tuple[list[str], dict]:
    checks = [check_structure(root), scan_cleanliness(root),
              check_version_chain(root), check_docs_match_code(root),
              check_number_claims(root), check_bundle_listing(root),
              check_size(root)]
    bad = [msg for group in checks for msg in group]
    stats = authoritative_counts(root)
    files = [p for p in _walk(root) if p.is_file()]
    stats["files"] = len(files)
    stats["bytes"] = sum(p.stat().st_size for p in files)
    return bad, stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="GEO 投放 skill 交付前自检")
    ap.add_argument("--root", default=str(SKILL_ROOT), help="包根目录（默认脚本上级）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--clean", action="store_true",
                    help="仅清除可再生缓存；用户历史与登录档绝不动")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()

    if args.clean:
        removed = clean_caches(root)
        print(f"[CLEAN] 删除 {len(removed)} 个缓存文件"
              if removed else "[CLEAN] 无可清理的缓存")
        if args.json:
            print(json.dumps({"removed": removed}, ensure_ascii=False))

    bad, stats = run_all(root)
    if args.json:
        print(json.dumps({"ok": not bad, "blockers": bad, "stats": stats},
                         ensure_ascii=False, indent=2))
    else:
        print(f"[自检] {root.name}：文件 {stats['files']} 个 / "
              f"{stats['bytes']/1024:.0f} KB；平台 {stats['cn']}+{stats['global']}、"
              f"引擎 {stats['engines']}、打分项 {len(stats['score_items'])} 项")
        if bad:
            print(f"[FAIL] {len(bad)} 项交付阻塞：")
            for b in bad:
                print(f"  - {b}")
        else:
            print("[OK] 交付清洁、版本链一致、文档数字与命令均对账通过")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
