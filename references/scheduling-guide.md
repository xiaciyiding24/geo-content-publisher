# 定时投放与计划任务配置

## 1. 队列机制

任务存于 `data/queue.json`（原子写入，损坏行自动隔离）：

```json
{
  "task_id": "T_a1b2c3d4",
  "package": "data/pkg_yunque.json",
  "platforms": ["zhihu"],
  "mode": "auto",
  "due_at": "2026-08-26T09:00",
  "repeat": "daily",
  "status": "pending",
  "attempts": 0
}
```

- `repeat`: `once`（执行完标记 done）/ `daily`（+24h 重排）/ `weekly`（+168h 重排）。
- 重排时若已落后于当前时间，会连续加周期直到未来，避免停机后的连环补跑。
- 失败重试：每次 `run` 执行失败 `attempts+1`，达到 3 次标记 `failed` 不再执行。

## 2. 系统计划任务安装

调度器本身只是"执行到期任务"，周期性唤醒交给操作系统。

**Windows（管理员 PowerShell）**：
```powershell
schtasks /Create /SC HOURLY /TN "GEOContentPublisher" /TR "\"C:\path\python.exe\" \"D:\claude 开发\skill of me\geo-content-publisher\scripts\scheduler.py\" run" /F
```
（可直接运行 `python scripts/scheduler.py install-cron` 打印当前环境的命令）

**Linux/macOS crontab**：
```cron
0 * * * * "python3" ".../scripts/scheduler.py" run >> /tmp/geo_scheduler.log 2>&1
```

不想装计划任务时，也可在每天使用电脑时手动跑一次 `run`——
到期任务会被补执行，重复任务自动顺延，不会重复轰炸。

## 3. 节奏与去重

投放前检查 `data/publish_log.jsonl`：

| 检查项 | 规则 | 绕过方式 |
|---|---|---|
| 每日上限 | 平台注册表 `daily_limit`（百家号/头条 1 篇，知乎 2 篇等） | `--force` |
| 最小间隔 | 平台注册表 `min_interval_hours` | `--force` |
| 内容去重 | 同包+同平台+正文 sha256 指纹已成功发布 | `--force` |

**手动发布也要回填**（`scheduler.py log-publish`），否则自动任务会再投一遍相同内容。

## 4. 黄金时段投放（v1.3.0）

每个平台在注册表中配置了读者活跃黄金时段 `peak_hours`（24 制 [起,止)，
按**运行脚本那台机器的本地时钟**解释；表内数值是面向中国读者/英语读者的常见时段，
跨时区投放需自己换算），如知乎 [10,12) 与 [20,23)、
头条号 [7,9)/[12,13)/[18,20)、小红书 [12,14) 与 [20,23)。

```bash
# 只查不建：各平台下一个黄金时段
python scripts/scheduler.py best-time --platforms zhihu,toutiao,xiaohongshu

# 按黄金时段自动排期：每平台一个独立任务，相邻错峰 2 小时（--stagger-hours 可调）
python scripts/scheduler.py add --package pkg.json \
    --platforms zhihu,toutiao,baijiahao --at best
```

算法：从下一整点起逐小时扫描未来 8 天，命中任一活跃区间即为该平台黄金档；
无 `peak_hours` 配置的平台（如 github_pages）兜底为下一个整点。错峰间隔
同时满足"同内容不同平台间隔投放"的防搬运要求。

## 5. 推荐的定时排期模板

同一内容包多平台投放，建议错峰：

```
Day1 09:00  zhihu      （问答流量早高峰）
Day2 09:00  csdn/juejin（技术平台上午收录快）
Day3 09:00  medium     （海外平台国内上午=海外凌晨，竞争小）
Day5 09:00  baijiahao  （间隔 48h 满足风控）
```

每周重复的内容营销任务用 `--repeat weekly` + 每周更新内容包版本，
避免同文重复发布被平台判搬运。
