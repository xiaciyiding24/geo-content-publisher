# -*- coding: utf-8 -*-
"""发布闸自身的测试：delivery_check.py 必须"该过的过、该拦的拦"。

闸如果只会在干净包上返回 OK，就等于没有闸。所以除了整包通过之外，
每一项检查都在包副本上人为破坏一次，确认它真的会报阻塞。
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import delivery_check as dc

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def pkg_copy(tmp_path: Path) -> Path:
    """每个用例一份独立包副本：破坏它不会污染开发目录，也不互相影响。"""
    dst = tmp_path / "geo-content-publisher"
    shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    return dst


def _skill_md(root: Path) -> str:
    return (root / "SKILL.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- 正向
def test_whole_package_passes_the_gate():
    bad, stats = dc.run_all(ROOT)
    assert not bad, "交付闸未通过：\n" + "\n".join(f"  - {b}" for b in bad)
    assert stats["cn"] == 15 and stats["global"] == 10
    assert stats["engines"] == 13
    assert stats["score_max"] == 100


def test_skill_md_within_line_limit():
    n = len(_skill_md(ROOT).splitlines())
    assert n <= dc.SKILL_MD_LIMIT, f"SKILL.md {n} 行，超 {dc.SKILL_MD_LIMIT} 上限"


def test_copied_package_also_passes(pkg_copy):
    """闸必须能在解压副本上独立跑通——上传平台看到的就是这份，不是开发目录。"""
    bad, _ = dc.run_all(pkg_copy)
    assert not bad, "包副本未过闸：\n" + "\n".join(f"  - {b}" for b in bad)


def test_gate_runs_standalone_from_command_line(pkg_copy):
    proc = subprocess.run([sys.executable, "-B", "scripts/delivery_check.py", "--json"],
                          cwd=pkg_copy, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["ok"] is True


# ---------------------------------------------------------------- 拦截能力
def test_flags_unknown_flag():
    bad = dc.check_command_claims(
        "python scripts/publisher.py --package p.json --desktop\n", ROOT / "scripts")
    assert bad and "--desktop" in bad[0]


def test_flags_unknown_subcommand():
    bad = dc.check_command_claims("python scripts/effect_tracker.py purge-all\n",
                                  ROOT / "scripts")
    assert bad and "purge-all" in bad[0]


def test_flags_missing_script():
    bad = dc.check_command_claims("python scripts/time_travel.py --now\n", ROOT / "scripts")
    assert bad and "time_travel" in bad[0]


def test_bundle_listing_lines_are_not_mistaken_for_commands():
    """清单行 "scripts/x.py 说明（new / show）" 不是命令，不能误报。"""
    line = "scripts/content_generator.py     内容包生成器（new / from-article / show）\n"
    assert dc.check_command_claims(line, ROOT / "scripts") == []


@pytest.mark.parametrize("text,needle", [
    ("覆盖国内12+海外10 共25个内容平台\n", "国内"),
    ("AI 引擎注册表（8 引擎→25 平台渠道映射）\n", "8 引擎"),
    ("共 26 个内容平台\n", "26"),
    ("doubao,deepseek → 7 个渠道: toutiao/zhihu\n", "个渠道"),
])
def test_number_gate_rejects_stale_claims(pkg_copy, text, needle):
    md = _skill_md(pkg_copy)
    (pkg_copy / "SKILL.md").write_text(md.split("## Changelog")[0] + text + "\n## Changelog\n",
                                       encoding="utf-8")
    bad = dc.check_number_claims(pkg_copy)
    assert bad and needle in "".join(bad), f"数字 {needle} 的错误说法没被拦住"


def test_version_gate_rejects_broken_chain(pkg_copy):
    import re
    md = _skill_md(pkg_copy)
    current = dc.frontmatter_version(md)
    md = md.replace(f"version: {current}", "version: 9.9.9", 1)
    bad_version = f"{int(current.split('.')[0])}.{int(current.split('.')[1]) - 1}.0"
    md = re.sub(r"skill v\d+\.\d+\.\d+。", f"skill v{bad_version}。", md, count=1)
    (pkg_copy / "SKILL.md").write_text(md, encoding="utf-8")
    bad = dc.check_version_chain(pkg_copy)
    assert any("description_zh" in b for b in bad), bad
    assert any("platforms.json" in b for b in bad), bad


def test_cleanliness_gate_flags_runtime_leaks(pkg_copy):
    (pkg_copy / "scripts" / "publisher.cpython-314.pyc").write_bytes(b"\x00\x01")
    (pkg_copy / "run.log").write_text("x", encoding="utf-8")
    (pkg_copy / "data" / "effect_probes.json").write_text("[]", encoding="utf-8")
    (pkg_copy / "data" / "browser-profiles" / "zhihu").mkdir(parents=True)
    bad = dc.scan_cleanliness(pkg_copy)
    joined = "\n".join(bad)
    assert ".pyc" in joined and "run.log" in joined
    assert "effect_probes.json" in joined and "browser-profiles" in joined


def test_clean_removes_only_regenerable_caches(pkg_copy):
    cache = pkg_copy / "scripts" / "__pycache__"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "publisher.cpython-314.pyc").write_bytes(b"\x00")
    keep = pkg_copy / "data" / "effect_probes.json"
    keep.write_text("[]", encoding="utf-8")
    removed = dc.clean_caches(pkg_copy)
    assert removed and not cache.exists()
    assert keep.exists(), "--clean 绝不允许删用户历史"


def test_bundle_gate_flags_unlisted_script(pkg_copy):
    (pkg_copy / "scripts" / "ghost.py").write_text("# -*- coding: utf-8 -*-\n", encoding="utf-8")
    bad = dc.check_bundle_listing(pkg_copy)
    assert bad and "ghost.py" in bad[0]


def test_engine_id_list_must_match_registry(pkg_copy):
    """文档少写一个引擎 id 就会被拦——这正是 v1.4.0 遗留的 8/13 口径 bug。"""
    md = _skill_md(pkg_copy).replace(" / `zhipu` 智谱AI。", "。", 1)
    assert md != _skill_md(pkg_copy), "测试前提：文档里应有 zhipu"
    (pkg_copy / "SKILL.md").write_text(md, encoding="utf-8")
    bad = dc.check_number_claims(pkg_copy)
    assert any("zhipu" in b for b in bad), bad
