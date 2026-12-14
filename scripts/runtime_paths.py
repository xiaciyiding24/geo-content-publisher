#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""运行时路径解析：把"包内只读配置"和"包外可写数据"分开。

只读注册表（platforms.json / ai_engines.json）永远跟着包走，GCP_DATA_DIR 不该
也不能移动它们——否则用户改不了平台配置，测试也会读到空注册表。

可写数据（探针、发布日志、队列、截图、浏览器 profile、报告输出）默认落在包内
data/，但每一项都能用环境变量整体搬走。这对交付很重要：
  - 测试与 CI 设一个 GCP_DATA_DIR 就不会写进真实包目录，避免把用户的投放历史
    和登录 Cookie 顺手打进上传包；
  - 浏览器 profile 目录里是真实登录态，误上传等于交出账号。

用法:
    GCP_DATA_DIR=/tmp/geo-run python effect_tracker.py list
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Optional

SKILL_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DATA = SKILL_ROOT / "data"


def _env_dir_opt(var: str) -> Optional[Path]:
    raw = os.environ.get(var, "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.is_absolute() else SKILL_ROOT / path


def _env_dir(var: str, default: Path) -> Path:
    return _env_dir_opt(var) or default


def data_dir() -> Path:
    """所有可写运行数据的根目录（GCP_DATA_DIR）。"""
    return _env_dir("GCP_DATA_DIR", PACKAGE_DATA)


def registry_dir() -> Path:
    """只读注册表目录：固定跟随包，不随 GCP_DATA_DIR 移动。"""
    return PACKAGE_DATA


def registry(name: str) -> Path:
    return registry_dir() / name


def probes_file() -> Path:
    return data_dir() / "effect_probes.json"


def publish_log() -> Path:
    return data_dir() / "publish_log.jsonl"


def queue_file() -> Path:
    return data_dir() / "queue.json"


def campaigns_file() -> Path:
    """闭环战役配置（受众 / 场景 / KPI），属用户数据。"""
    return data_dir() / "geo_campaigns.json"


def actions_file() -> Path:
    """优化建议行动台账（状态可回写），属用户数据。"""
    return data_dir() / "geo_actions.json"


def kpi_history_file() -> Path:
    """KPI 快照历史（基线 / 趋势），属用户数据。"""
    return data_dir() / "geo_kpi_history.jsonl"


def shots_dir() -> Path:
    return _env_dir("GCP_SHOTS_DIR", data_dir() / "shots")


def profile_dir() -> Path:
    """Playwright 持久化登录目录（含 Cookie，绝不进上传包）。"""
    return _env_dir("GCP_BROWSER_PROFILE_DIR", data_dir() / "browser-profiles")


def draft_dir() -> Path:
    """手动/半自动投放时导出的待发正文文件。"""
    return _env_dir("GCP_OUTPUT_DIR", data_dir() / "output")


def report_dir() -> Optional[Path]:
    """报告输出目录：GCP_REPORT_DIR 已设置时用它，否则 None（report_builder 回落到桌面）。

    桌面是给人看的默认位置，测试/CI 必须用这个变量把它指到包外，
    否则生成报告会往用户主目录里写 docx/xlsx/pptx。
    """
    return _env_dir_opt("GCP_REPORT_DIR")


def backup_corrupt(path: Path) -> Optional[Path]:
    """把解析不了的 JSON 挪成 <名称>.corrupt-<时间戳>.json，返回备份路径（挪不动返回 None）。

    读坏的存储只能这样处理：调用方接下来多半会 save()，如果 load 直接返回空列表，
    一次读取失败就把用户的投放历史/回测记录/任务队列整个覆盖没了。
    """
    bad = path.with_name(f"{path.stem}.corrupt-{datetime.now():%Y%m%d_%H%M%S}.json")
    try:
        path.replace(bad)
        return bad
    except OSError:
        return None
