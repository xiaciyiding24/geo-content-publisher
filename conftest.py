# -*- coding: utf-8 -*-
"""pytest 全局配置：导入路径、禁用字节码缓存，并把运行时写入整体搬到包外。

GCP_* 环境变量在导入被测模块之前设置：scripts/runtime_paths.py 在模块导入时
读一次环境变量，之后 publisher/scheduler/effect_tracker 的默认路径就全部指向
包外临时目录。这样测试永远不会把探针、发布日志、任务队列、登录态写进源码包——
那几个文件是用户的历史数据，一旦落进包里，下一次打包上传就把用户隐私带出去了。
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parent

sys.path.insert(0, str(_ROOT / "scripts"))
sys.dont_write_bytecode = True  # 阻止运行时生成 .pyc（上传平台拒绝二进制文件）

# 清理历史残留的 __pycache__（含直接运行脚本时生成的）
for _p in _ROOT.rglob("__pycache__"):
    if _p.is_dir():
        shutil.rmtree(_p, ignore_errors=True)

# 运行数据全部重定位到包外，且每次会话开始先清空，避免上一轮的残留影响本轮
_RUN_DIR = Path(tempfile.gettempdir()) / "geo-content-publisher-test-run"
shutil.rmtree(_RUN_DIR, ignore_errors=True)
_RUN_DIR.mkdir(parents=True, exist_ok=True)
for _var in ("GCP_DATA_DIR", "GCP_OUTPUT_DIR", "GCP_SHOTS_DIR",
             "GCP_BROWSER_PROFILE_DIR", "GCP_REPORT_DIR"):
    os.environ[_var] = str(_RUN_DIR / _var.lower().removeprefix("gcp_"))
