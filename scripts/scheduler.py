#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GEO 定时投放调度器。

维护 data/queue.json 任务队列，支持一次性/每日/每周重复投放；
`run` 子命令执行到期任务并写回状态，可由系统计划任务周期性调用。

v1.3.0 黄金时段投放：`add --at best` 按各平台注册表 peak_hours（读者活跃
时段）自动排期——为每个平台生成独立任务、时间错峰 stagger 小时（默认 2h），
兼顾黄金时段曝光与"同内容不同平台间隔投放"的防搬运策略。

用法:
    python scheduler.py add --package pkg.json --platforms zhihu,csdn \
        --at "2026-08-26 09:00" --repeat daily
    python scheduler.py add --package pkg.json --platforms zhihu,csdn --at best
    python scheduler.py best-time --platforms zhihu,toutiao
    python scheduler.py list
    python scheduler.py run            # 执行所有到期任务
    python scheduler.py remove --task-id T_xxx
    python scheduler.py log-publish --package pkg.json --platform zhihu --url https://...
    python scheduler.py install-cron   # 打印系统计划任务安装命令
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
sys.dont_write_bytecode = True  # 交付包禁止生成 .pyc 字节码缓存
import uuid
from pathlib import Path
from typing import Callable, Optional

try:
    import runtime_paths as rp
except ImportError:  # 以脚本方式直接执行时 scripts/ 不在 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import runtime_paths as rp

SKILL_ROOT = rp.SKILL_ROOT
QUEUE_FILE = rp.queue_file()
MAX_ATTEMPTS = 3

_REPEAT_DELTA_HOURS = {"once": 0, "daily": 24, "weekly": 168}
_BEST_SCAN_DAYS = 8  # 黄金时段查找窗口：未来 8 天内必然命中任意时段


# ---------------------------------------------------------------- 队列读写
def load_queue(queue_path: Optional[Path] = None) -> list[dict]:
    path = queue_path or QUEUE_FILE
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        # 坏队列必须挪走而不是当空队列用：run()/add() 紧接着 save_queue，
        # 空列表会把用户排好的定时投放任务全部抹掉。
        bad = rp.backup_corrupt(path)
        if bad:
            print(f"[WARN] 队列文件损坏，已备份为 {bad.name} 并重建空队列", file=sys.stderr)
        else:
            print(f"[WARN] 队列文件损坏且无法备份（{path}），本次以空队列运行", file=sys.stderr)
        return []
    if not isinstance(data, list):
        # 结构不对（老版本或手工改过）同样不能直接覆盖，先留底。
        bad = rp.backup_corrupt(path)
        print(f"[WARN] 队列文件不是列表结构，已{'备份为 ' + bad.name if bad else '跳过备份'}"
              f"并重建空队列", file=sys.stderr)
        return []
    return [t for t in data if isinstance(t, dict)]


def save_queue(tasks: list[dict], queue_path: Optional[Path] = None) -> None:
    path = queue_path or QUEUE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)  # 原子写入，避免中途失败损坏队列


def _parse_due(text: str) -> _dt.datetime:
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return _dt.datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"无法解析时间: {text}（支持格式: YYYY-MM-DD HH:MM）")


# ---------------------------------------------------------------- 任务操作
def add_task(package: str, platforms: list[str], due_at: str, repeat: str = "once",
             mode: str = "auto", article_id: Optional[str] = None,
             queue_path: Optional[Path] = None) -> dict:
    if repeat not in _REPEAT_DELTA_HOURS:
        raise ValueError(f"repeat 仅支持 {list(_REPEAT_DELTA_HOURS)}")
    task = {
        "task_id": f"T_{uuid.uuid4().hex[:8]}",
        "package": package,
        "platforms": platforms,
        "mode": mode,
        "article_id": article_id,
        "due_at": _parse_due(due_at).isoformat(timespec="minutes"),
        "repeat": repeat,
        "status": "pending",
        "attempts": 0,
        "last_error": "",
        "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
    }
    tasks = load_queue(queue_path)
    tasks.append(task)
    save_queue(tasks, queue_path)
    return task


def remove_task(task_id: str, queue_path: Optional[Path] = None) -> bool:
    tasks = load_queue(queue_path)
    kept = [t for t in tasks if t.get("task_id") != task_id]
    if len(kept) == len(tasks):
        return False
    save_queue(kept, queue_path)
    return True


# ---------------------------------------------------------------- 黄金时段（v1.3.0）
def _platform_cfg(pid: str) -> Optional[dict]:
    import publisher  # 注册表读取复用 publisher 的加载逻辑
    return publisher.lookup_platform(pid)


def next_best_time(platform_id: str, now: Optional[_dt.datetime] = None,
                   cfg: Optional[dict] = None) -> _dt.datetime:
    """平台下一个黄金时段。无 peak_hours 配置的平台兜底为下一个整点。

    逐小时向后扫描（最多 8 天）：任一小时落在任一 [起,止) 区间即命中。
    """
    now = now or _dt.datetime.now()
    cfg = cfg if cfg is not None else (_platform_cfg(platform_id) or {})
    windows = cfg.get("peak_hours") or []
    start = (now + _dt.timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    for offset in range(_BEST_SCAN_DAYS * 24):
        cand = start + _dt.timedelta(hours=offset)
        if any(b <= cand.hour < e for b, e in windows):
            return cand
    return start  # 无配置/未命中兜底：下一个整点


def add_best_tasks(package: str, platforms: list[str], repeat: str = "once",
                   mode: str = "auto", article_id: Optional[str] = None,
                   queue_path: Optional[Path] = None,
                   now: Optional[_dt.datetime] = None,
                   stagger_hours: int = 2) -> list[dict]:
    """黄金时段批量建任务：每平台一个独立任务，时间取各自下一个黄金时段，
    并强制相邻任务间隔 ≥ stagger_hours（错峰防搬运）。返回按时间升序的任务列表。
    """
    if repeat not in _REPEAT_DELTA_HOURS:
        raise ValueError(f"repeat 仅支持 {list(_REPEAT_DELTA_HOURS)}")
    now = now or _dt.datetime.now()
    slots = sorted(
        (next_best_time(pid, now=now), pid) for pid in dict.fromkeys(platforms))
    tasks: list[dict] = []
    prev_due: Optional[_dt.datetime] = None
    for due, pid in slots:
        if prev_due is not None and (due - prev_due).total_seconds() < stagger_hours * 3600:
            due = prev_due + _dt.timedelta(hours=stagger_hours)
        tasks.append(add_task(package, [pid], due.isoformat(timespec="minutes"),
                              repeat=repeat, mode=mode, article_id=article_id,
                              queue_path=queue_path))
        prev_due = due
    return tasks


def format_best_times(platforms: list[str],
                      now: Optional[_dt.datetime] = None) -> str:
    now = now or _dt.datetime.now()
    lines = [f"== 各平台下一黄金时段（基准 {now.strftime('%Y-%m-%d %H:%M')}）=="]
    for pid in platforms:
        cfg = _platform_cfg(pid)
        if cfg is None:
            lines.append(f"{pid:<16}（不在注册表）")
            continue
        due = next_best_time(pid, now=now, cfg=cfg)
        windows = " / ".join(f"{b:02d}:00-{e:02d}:00" for b, e in cfg.get("peak_hours") or [])
        hint = windows or "无配置（兜底下一整点）"
        lines.append(f"{cfg.get('name', pid):<16}{due.strftime('%Y-%m-%d %H:%M'):<20}活跃时段 {hint}")
    lines.append("提示: add --at best 按上述时段自动建任务并错峰 2 小时")
    return "\n".join(lines)


def due_tasks(tasks: list[dict], now: Optional[_dt.datetime] = None) -> list[dict]:
    now = now or _dt.datetime.now()
    out = []
    for t in tasks:
        if t.get("status") != "pending":
            continue
        try:
            due = _dt.datetime.fromisoformat(str(t.get("due_at", "")))
        except ValueError:
            continue
        if due <= now:
            out.append(t)
    return out


def run_queue(queue_path: Optional[Path] = None,
              runner: Optional[Callable[[str, list[str], str, Optional[str]], list[dict]]] = None,
              now: Optional[_dt.datetime] = None) -> list[dict]:
    """执行到期任务。runner 可注入以便测试，签名: (package, platforms, mode, article_id)。"""
    if runner is None:
        import publisher  # 延迟导入，测试可注入

        def runner(package, platforms, mode, article_id):  # type: ignore
            return publisher.run(Path(package), platforms, mode=mode, article_id=article_id)

    tasks = load_queue(queue_path)
    reports = []
    for task in due_tasks(tasks, now):
        pkg_path = task.get("package", "")
        if not Path(pkg_path).exists():
            task["status"] = "failed"
            task["last_error"] = f"内容包不存在: {pkg_path}"
            reports.append({"task_id": task["task_id"], "status": "failed",
                            "error": task["last_error"]})
            continue
        try:
            results = runner(pkg_path, task.get("platforms", []),
                             task.get("mode", "auto"), task.get("article_id"))
            # 降级（自动化失败、只出了手动稿）与占位符拦截同样算没完成：不重试的话，
            # 密钥过期/页面改版/没填完的模板会被静默记成"任务已执行"。
            failed = [r for r in results
                      if r.get("status") in ("failed", "unknown_platform",
                                             "placeholder_blocked")
                      or r.get("degraded_from")]
            if failed:
                task["attempts"] = int(task.get("attempts", 0)) + 1
                task["last_error"] = "; ".join(
                    f"{r.get('platform')}: {r.get('error') or r.get('status')}" for r in failed)
                if task["attempts"] >= MAX_ATTEMPTS:
                    task["status"] = "failed"
                reports.append({"task_id": task["task_id"], "status": "retry"
                                if task["status"] == "pending" else "failed",
                                "error": task["last_error"], "results": results})
            else:
                reports.append({"task_id": task["task_id"], "status": "done",
                                "results": results})
                if task.get("repeat", "once") == "once":
                    task["status"] = "done"
        except Exception as exc:  # noqa: BLE001
            task["attempts"] = int(task.get("attempts", 0)) + 1
            task["last_error"] = f"{type(exc).__name__}: {exc}"
            if task["attempts"] >= MAX_ATTEMPTS:
                task["status"] = "failed"
            reports.append({"task_id": task["task_id"], "status": "error",
                            "error": task["last_error"]})
            continue

        # 重复任务重排下次执行时间
        if task.get("status") == "pending" and task.get("repeat", "once") != "once":
            delta = _REPEAT_DELTA_HOURS[task["repeat"]]
            try:
                next_dt = _dt.datetime.fromisoformat(task["due_at"]) + _dt.timedelta(hours=delta)
                # 若已落后于当前时间，直接排到下一个周期点，避免连环补跑
                base = now or _dt.datetime.now()
                while next_dt <= base:
                    next_dt += _dt.timedelta(hours=delta)
                task["due_at"] = next_dt.isoformat(timespec="minutes")
            except ValueError:
                pass
    save_queue(tasks, queue_path)
    return reports


def log_manual_publish(package: str, platform: str, url: str,
                       log_path: Optional[Path] = None) -> dict:
    """手动发布后回填记录，使节奏控制与去重对手动投放同样生效。"""
    import publisher
    pkg = json.loads(Path(package).read_text(encoding="utf-8"))
    article = publisher.select_article(pkg, None)
    record = {
        "ts": _dt.datetime.now().isoformat(timespec="seconds"),
        "package_id": pkg.get("package_id", ""),
        # v1.1.1 修复：回填记录须带 package_path，否则回测 sync 无法读取真实产品名，
        # 探针问题会退化为 package_id（提问质量下降）
        "package_path": package,
        "platform": platform,
        "article_id": article.get("id", ""),
        "content_hash": publisher.content_hash(article.get("body", "")),
        "mode": "manual",
        "status": "success",
        "url": url,
        "error": "",
        "note": "手动发布回填",
    }
    publisher.append_log(record, Path(log_path) if log_path else None)
    return record


# ---------------------------------------------------------------- CLI
def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="GEO 定时投放调度器")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add", help="添加投放任务")
    p_add.add_argument("--package", required=True)
    p_add.add_argument("--platforms", required=True, help="逗号分隔平台 id")
    p_add.add_argument("--at", required=True,
                       help="首次执行时间，如 '2026-08-26 09:00'；传 best 按各平台黄金时段自动排期")
    p_add.add_argument("--repeat", default="once", choices=list(_REPEAT_DELTA_HOURS))
    p_add.add_argument("--mode", default="auto", choices=["auto", "manual", "api"])
    p_add.add_argument("--article", default=None)
    p_add.add_argument("--stagger-hours", type=int, default=2,
                       help="--at best 时相邻平台任务的错峰间隔小时数（默认 2）")

    p_best = sub.add_parser("best-time", help="查看各平台下一黄金时段")
    p_best.add_argument("--platforms", required=True, help="逗号分隔平台 id")

    sub.add_parser("list", help="查看队列")

    p_rm = sub.add_parser("remove", help="删除任务")
    p_rm.add_argument("--task-id", required=True)

    p_run = sub.add_parser("run", help="执行到期任务")
    p_run.add_argument("--dry-run", action="store_true", help="只列出到期任务不执行")

    p_lp = sub.add_parser("log-publish", help="回填手动发布记录")
    p_lp.add_argument("--package", required=True)
    p_lp.add_argument("--platform", required=True)
    p_lp.add_argument("--url", required=True)

    sub.add_parser("install-cron", help="打印系统计划任务安装命令")

    args = ap.parse_args(argv)

    if args.cmd == "add":
        platform_list = [p.strip() for p in args.platforms.split(",") if p.strip()]
        if args.at.strip().lower() == "best":
            tasks = add_best_tasks(args.package, platform_list, repeat=args.repeat,
                                   mode=args.mode, article_id=args.article,
                                   stagger_hours=max(0, args.stagger_hours))
            print(f"[OK] 已按黄金时段创建 {len(tasks)} 个任务（错峰 {args.stagger_hours} 小时）：")
            for t in tasks:
                print(f"  {t['task_id']}  {t['due_at']}  {','.join(t['platforms'])}")
            return 0
        task = add_task(args.package, platform_list,
                        args.at, repeat=args.repeat, mode=args.mode, article_id=args.article)
        print(f"[OK] 已添加任务 {task['task_id']}，首次执行: {task['due_at']}，重复: {task['repeat']}")
        return 0

    if args.cmd == "best-time":
        platforms = [p.strip() for p in args.platforms.split(",") if p.strip()]
        print(format_best_times(platforms))
        return 0

    if args.cmd == "list":
        tasks = load_queue()
        if not tasks:
            print("(队列为空)")
            return 0
        print(json.dumps(tasks, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "remove":
        if remove_task(args.task_id):
            print(f"[OK] 已删除任务 {args.task_id}")
            return 0
        print(f"[FAIL] 未找到任务 {args.task_id}", file=sys.stderr)
        return 2

    if args.cmd == "run":
        if args.dry_run:
            todo = due_tasks(load_queue())
            print(json.dumps([{"task_id": t["task_id"], "due_at": t["due_at"],
                               "platforms": t["platforms"]} for t in todo],
                             ensure_ascii=False, indent=2))
            return 0
        reports = run_queue()
        print(json.dumps(reports, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "log-publish":
        record = log_manual_publish(args.package, args.platform, args.url)
        print(f"[OK] 已回填发布记录: {record['platform']} {record['url']}")
        return 0

    if args.cmd == "install-cron":
        py = sys.executable
        sched = Path(__file__).resolve()
        print("# Windows（管理员 PowerShell 执行，每小时检查一次到期任务）:")
        print(f'schtasks /Create /SC HOURLY /TN "GEOContentPublisher" '
              f'/TR "\\"{py}\\" \\"{sched}\\" run" /F')
        print()
        print("# Linux/macOS crontab:")
        print(f'0 * * * * "{py}" "{sched}" run >> /tmp/geo_scheduler.log 2>&1')
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
