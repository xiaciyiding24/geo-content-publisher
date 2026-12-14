# -*- coding: utf-8 -*-
"""交付守卫：断言包内没有字节码缓存、二进制产物和运行期数据。

上传平台会拒绝二进制文件，而且 data/ 里的运行数据是用户的历史与登录态：
探针结果、发布日志、定时队列、浏览器 profile（含 Cookie）一旦落进包里，
下一次上传就把用户隐私和过期数据一起发出去了。
"""
from pathlib import Path

import effect_tracker as et
import geo_campaign as gc
import publisher as pub
import runtime_paths as rp
import scheduler as sch

ROOT = Path(__file__).resolve().parent.parent

BINARY_EXTS = {".pyc", ".pyo", ".png", ".jpg", ".jpeg", ".gif", ".db",
               ".sqlite", ".sqlite3", ".docx", ".xlsx", ".pptx", ".pdf",
               ".zip", ".7z", ".rar", ".exe", ".dll", ".so", ".dylib"}

# 非二进制但同样不该进包的运行残留
SCRUB_EXTS = {".log", ".tmp", ".bak", ".jsonl", ".old", ".new"}

# 用户历史与运行产物：包内出现即为交付事故
RUNTIME_FILES = (et.PROBES_FILE, et.PUBLISH_LOG, sch.QUEUE_FILE,
                 pub.PUBLISH_LOG, gc.CAMPAIGNS_FILE, gc.ACTIONS_FILE,
                 gc.KPI_HISTORY_FILE)
RUNTIME_DIRS = (pub.DEFAULT_OUTPUT, pub.PROFILE_DIR, pub.SHOTS_DIR)


def test_no_pycache_dirs():
    leftovers = [p for p in ROOT.rglob("__pycache__")
                 if p.is_dir() and any(p.iterdir())]
    assert not leftovers, f"存在非空字节码缓存目录: {leftovers}"


def test_no_pytest_cache():
    """pytest.ini 已配 -p no:cacheprovider，.pytest_cache 不应被生成。"""
    assert not (ROOT / ".pytest_cache").exists(), \
        "存在 .pytest_cache（检查 pytest.ini 的 -p no:cacheprovider 是否丢失）"


def test_no_binary_artifacts():
    leftovers = [p for p in ROOT.rglob("*")
                 if p.is_file() and p.suffix.lower() in BINARY_EXTS
                 and p.relative_to(ROOT).as_posix() != "assets/cover.png"]
    assert not leftovers, f"存在二进制产物（禁止上传）: {leftovers}"


def test_no_scrub_extension_files():
    leftovers = [p for p in ROOT.rglob("*")
                 if p.is_file() and (p.suffix.lower() in SCRUB_EXTS
                                     or ".corrupt-" in p.name)]
    assert not leftovers, f"存在日志/临时/备份/损坏备份文件（禁止上传）: {leftovers}"


def test_no_runtime_data_inside_package():
    """运行数据必须写在包外：包内出现任何一个，说明路径重定位失效了。"""
    inside = [p for p in RUNTIME_FILES if ROOT in p.resolve().parents]
    leaked = [p for p in inside if p.exists()]
    assert not leaked, f"用户运行数据落在包内: {leaked}"


def test_no_runtime_dirs_inside_package():
    inside = [p for p in RUNTIME_DIRS if ROOT in p.resolve().parents]
    leaked = [p for p in inside if p.exists()]
    assert not leaked, (f"包内出现运行产物目录（浏览器 profile 含登录 Cookie，"
                        f"绝不能上传）: {leaked}")


def test_runtime_paths_are_relocated_by_conftest():
    """conftest 的 GCP_* 重定位必须真的生效，否则上面两条守卫是空跑。"""
    assert rp.data_dir() != ROOT / "data", "GCP_DATA_DIR 未生效，测试正在写真实包目录"
    assert ROOT not in rp.data_dir().resolve().parents


def test_registries_stay_inside_package():
    """只读注册表跟着包走：GCP_DATA_DIR 不该把 platforms.json 一起搬走。"""
    assert rp.registry("platforms.json") == ROOT / "data" / "platforms.json"
    assert rp.registry("ai_engines.json") == ROOT / "data" / "ai_engines.json"
    reg = pub.load_platforms()
    assert reg.get("cn") and reg.get("global"), \
        f"注册表应按 cn/global 两个分组提供平台，实际键: {list(reg)}"
    assert pub.lookup_platform("zhihu", reg), "已注册平台查询失败"


def test_data_dir_holds_only_registries():
    """包内 data/ 只允许有两份注册表，多出文件就是运行数据混进来了。"""
    allowed = {"platforms.json", "ai_engines.json"}
    extra = [p.name for p in (ROOT / "data").iterdir()
             if p.is_file() and p.name not in allowed]
    dirs = [p.name for p in (ROOT / "data").iterdir() if p.is_dir()]
    assert not extra and not dirs, f"data/ 出现非注册表内容: {extra + dirs}"
