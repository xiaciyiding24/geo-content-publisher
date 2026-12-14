# -*- coding: utf-8 -*-
"""scheduler.py 回归测试（全离线：fake runner 注入 + 临时队列）。"""
import datetime as dt
import json

import pytest

import scheduler as sc

NOW = dt.datetime(2026, 8, 25, 12, 0, 0)


@pytest.fixture
def queue(tmp_path):
    return tmp_path / "queue.json"


@pytest.fixture
def package(tmp_path):
    pkg = {
        "package_id": "pkg_sched_001",
        "articles": [{"id": "a_qa", "title": "T", "body": "正文" * 30}],
        "faq": [], "keywords": [],
    }
    path = tmp_path / "pkg.json"
    path.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    return path


# ---------------------------------------------------------------- 时间解析
def test_parse_due_formats():
    assert sc._parse_due("2026-08-26 09:00") == dt.datetime(2026, 8, 26, 9, 0)
    assert sc._parse_due("2026-08-26") == dt.datetime(2026, 8, 26)
    assert sc._parse_due("2026-08-26T09:00") == dt.datetime(2026, 8, 26, 9, 0)


def test_parse_due_invalid():
    with pytest.raises(ValueError):
        sc._parse_due("明天早上")


# ---------------------------------------------------------------- 队列增删
def test_load_queue_missing(queue):
    assert sc.load_queue(queue) == []


def test_load_queue_corrupt(queue):
    queue.write_text("{损坏", encoding="utf-8")
    assert sc.load_queue(queue) == []


def test_add_and_list(queue, package):
    task = sc.add_task(str(package), ["zhihu", "csdn"], "2026-08-26 09:00",
                       repeat="daily", queue_path=queue)
    assert task["task_id"].startswith("T_")
    assert task["due_at"] == "2026-08-26T09:00"
    tasks = sc.load_queue(queue)
    assert len(tasks) == 1 and tasks[0]["repeat"] == "daily"


def test_add_task_invalid_repeat(queue, package):
    with pytest.raises(ValueError):
        sc.add_task(str(package), ["zhihu"], "2026-08-26 09:00", repeat="hourly",
                    queue_path=queue)


def test_remove_task(queue, package):
    task = sc.add_task(str(package), ["zhihu"], "2026-08-26 09:00", queue_path=queue)
    assert sc.remove_task(task["task_id"], queue_path=queue) is True
    assert sc.load_queue(queue) == []
    assert sc.remove_task("T_missing", queue_path=queue) is False


def test_save_queue_atomic(tmp_path, package):
    q = tmp_path / "queue.json"
    sc.add_task(str(package), ["zhihu"], "2026-08-26 09:00", queue_path=q)
    assert q.exists()
    assert not q.with_suffix(".tmp").exists()  # 临时文件已替换


# ---------------------------------------------------------------- 到期判定
def test_due_tasks_filters(queue, package):
    sc.add_task(str(package), ["a"], "2026-08-25 09:00", queue_path=queue)   # 到期
    sc.add_task(str(package), ["b"], "2026-08-26 09:00", queue_path=queue)   # 未到期
    tasks = sc.load_queue(queue)
    tasks[1]["status"] = "done"
    sc.save_queue(tasks, queue)
    due = sc.due_tasks(sc.load_queue(queue), now=NOW)
    assert len(due) == 1 and due[0]["platforms"] == ["a"]


def test_due_tasks_bad_due_at_skipped(queue):
    queue.write_text(json.dumps([{"task_id": "T1", "status": "pending",
                                  "due_at": "乱写的"}]), encoding="utf-8")
    assert sc.due_tasks(sc.load_queue(queue), now=NOW) == []


# ---------------------------------------------------------------- 执行
def ok_runner(package, platforms, mode, article_id):
    return [{"platform": p, "status": "draft_ready"} for p in platforms]


def fail_runner(package, platforms, mode, article_id):
    return [{"platform": platforms[0], "status": "failed", "error": "模拟失败"}]


def boom_runner(package, platforms, mode, article_id):
    raise RuntimeError("运行时爆炸")


def test_run_queue_once_success(queue, package):
    sc.add_task(str(package), ["zhihu"], "2026-08-25 09:00", repeat="once",
                queue_path=queue)
    reports = sc.run_queue(queue_path=queue, runner=ok_runner, now=NOW)
    assert reports[0]["status"] == "done"
    assert sc.load_queue(queue)[0]["status"] == "done"


def test_run_queue_daily_reschedules(queue, package):
    sc.add_task(str(package), ["zhihu"], "2026-08-25 09:00", repeat="daily",
                queue_path=queue)
    sc.run_queue(queue_path=queue, runner=ok_runner, now=NOW)
    task = sc.load_queue(queue)[0]
    assert task["status"] == "pending"
    next_due = dt.datetime.fromisoformat(task["due_at"])
    assert next_due > NOW
    assert next_due == dt.datetime(2026, 8, 26, 9, 0)


def test_run_queue_overdue_repeat_catches_up_to_future(queue, package):
    # 落后 100 小时的每日任务：不应连环补跑，直接排到未来
    sc.add_task(str(package), ["zhihu"], "2026-08-21 08:00", repeat="daily",
                queue_path=queue)
    sc.run_queue(queue_path=queue, runner=ok_runner, now=NOW)
    task = sc.load_queue(queue)[0]
    next_due = dt.datetime.fromisoformat(task["due_at"])
    assert next_due > NOW
    assert (next_due - NOW).total_seconds() <= 24 * 3600


def test_run_queue_failure_retries_then_fails(queue, package):
    sc.add_task(str(package), ["zhihu"], "2026-08-25 09:00", repeat="once",
                queue_path=queue)
    for i in range(1, 3):
        reports = sc.run_queue(queue_path=queue, runner=fail_runner, now=NOW)
        assert reports[0]["status"] == "retry"
        assert sc.load_queue(queue)[0]["attempts"] == i
        assert "模拟失败" in sc.load_queue(queue)[0]["last_error"]
    reports = sc.run_queue(queue_path=queue, runner=fail_runner, now=NOW)
    assert reports[0]["status"] == "failed"
    assert sc.load_queue(queue)[0]["status"] == "failed"


def test_run_queue_exception_counts_as_attempt(queue, package):
    sc.add_task(str(package), ["zhihu"], "2026-08-25 09:00", queue_path=queue)
    reports = sc.run_queue(queue_path=queue, runner=boom_runner, now=NOW)
    assert reports[0]["status"] == "error"
    assert sc.load_queue(queue)[0]["attempts"] == 1


def test_run_queue_missing_package(queue, tmp_path):
    sc.add_task(str(tmp_path / "gone.json"), ["zhihu"], "2026-08-25 09:00",
                queue_path=queue)
    reports = sc.run_queue(queue_path=queue, runner=ok_runner, now=NOW)
    assert reports[0]["status"] == "failed"
    assert sc.load_queue(queue)[0]["status"] == "failed"


def test_run_queue_not_yet_due_noop(queue, package):
    sc.add_task(str(package), ["zhihu"], "2026-09-01 09:00", queue_path=queue)
    reports = sc.run_queue(queue_path=queue, runner=ok_runner, now=NOW)
    assert reports == []


# ---------------------------------------------------------------- 手动回填
def test_log_manual_publish(queue, package, tmp_path):
    log = tmp_path / "log.jsonl"
    record = sc.log_manual_publish(str(package), "zhihu",
                                   "https://zhuanlan.zhihu.com/p/1",
                                   log_path=str(log))
    assert record["status"] == "success" and record["mode"] == "manual"
    # v1.1.1：回填记录必须携带 package_path（回测 sync 靠它读真实产品名）
    assert record["package_path"] == str(package)
    lines = log.read_text(encoding="utf-8").strip().splitlines()
    assert json.loads(lines[-1])["url"].endswith("/p/1")
    assert json.loads(lines[-1])["package_path"] == str(package)


def test_log_publish_feeds_effect_sync(tmp_path):
    """v1.1.1：手动回填链路端到端——回填后回测 sync 能用真实产品名生成探针问题。"""
    import effect_tracker as et
    pkg = {"package_id": "pkg_mp", "product": {"name": "云雀CRM"},
           "keywords": ["云雀CRM", "客户管理"],
           "articles": [{"id": "a_qa", "title": "T", "body": "正文" * 30}]}
    pkg_path = tmp_path / "pkg.json"
    pkg_path.write_text(json.dumps(pkg, ensure_ascii=False), encoding="utf-8")
    log = tmp_path / "log.jsonl"
    sc.log_manual_publish(str(pkg_path), "zhihu", "https://zhuanlan.zhihu.com/p/9",
                          log_path=str(log))
    probes_path = tmp_path / "probes.json"
    res = et.sync_probes(days=[1], engines=["doubao"], log_path=log,
                         probes_path=probes_path, now=NOW)
    assert res["created"] == 1
    probe = et.load_probes(probes_path)[0]
    assert "云雀CRM" in probe["question"]  # 而非退化为 package_id 提问


# ---------------------------------------------------------------- CLI
def test_cli_add_list_remove(queue, package, monkeypatch, capsys):
    monkeypatch.setattr(sc, "QUEUE_FILE", queue)
    assert sc.main(["add", "--package", str(package), "--platforms", "zhihu",
                    "--at", "2026-08-26 09:00"]) == 0
    assert "已添加任务" in capsys.readouterr().out

    assert sc.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "zhihu" in out and "T_" in out

    task_id = json.loads(out)[0]["task_id"]
    assert sc.main(["remove", "--task-id", task_id]) == 0
    assert sc.load_queue(queue) == []


def test_cli_remove_missing(queue, monkeypatch):
    monkeypatch.setattr(sc, "QUEUE_FILE", queue)
    assert sc.main(["remove", "--task-id", "T_missing"]) == 2


def test_cli_install_cron_prints_commands(monkeypatch, capsys):
    assert sc.main(["install-cron"]) == 0
    out = capsys.readouterr().out
    assert "schtasks" in out and "crontab" in out
