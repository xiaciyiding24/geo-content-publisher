#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GEO 投放效果报告生成器：Word / Excel / PPT 图文并茂，默认保存到桌面。

健壮性设计（确保不出现文字或图表报错）：
  - matplotlib 中文字体按候选列表探测（微软雅黑/黑体/等线），探测失败用默认字体，
    并关闭 unicode_minus 负号问题
  - 每张图表独立 try/except，单图失败不阻断报告，位置以文字说明替代
  - Excel 使用 openpyxl 原生图表（由 Excel 自行渲染字体），天然无字体问题
  - 所有文本写入前做 None/类型消毒；第三方库缺失时给出明确安装指引而非崩溃

用法:
    python report_builder.py                          # 三种格式，输出到桌面
    python report_builder.py --format word --out-dir D:\\reports --title "XX产品Q3回测"
    python report_builder.py --format all --campaign crm  # 追加战役 KPI/对比/行动/闭环区块
    GCP_REPORT_DIR=/tmp/geo-report python report_builder.py --format excel  # 重定向输出
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
sys.dont_write_bytecode = True  # 交付包禁止生成 .pyc 字节码缓存（防上传被拒）
import tempfile
from pathlib import Path
from typing import Optional

try:
    import runtime_paths as rp
except ImportError:  # 以脚本方式直接执行时 scripts/ 不在 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import runtime_paths as rp

import effect_tracker as et


# ---------------------------------------------------------------- 路径与字体
def resolve_desktop() -> Path:
    """报告输出目录：GCP_REPORT_DIR > 已存在的桌面 > ~/Desktop。

    本函数不建目录——它是"解析"，建目录是写文件那一侧（main 里 mkdir）的事。
    否则任何一次探测（包括单测）都会在用户主目录里留下一个 Desktop。
    """
    override = rp.report_dir()
    if override is not None:
        return override
    home = Path.home()
    candidates = [home / "OneDrive" / "桌面", home / "OneDrive" / "Desktop",
                  home / "Desktop", home / "桌面"]
    for c in candidates:
        if c.is_dir():
            return c
    return home / "Desktop"


_CJK_FONTS = ["Microsoft YaHei", "SimHei", "DengXian", "Noto Sans CJK SC"]


def setup_matplotlib_font() -> Optional[str]:
    """配置 matplotlib 中文字体，返回实际可用字体名；全部缺失返回 None（不报错）。"""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.font_manager as fm
        import matplotlib.pyplot as plt
        plt.rcParams["axes.unicode_minus"] = False
        installed = {f.name for f in fm.fontManager.ttflist}
        for name in _CJK_FONTS:
            if name in installed:
                plt.rcParams["font.sans-serif"] = [name]
                return name
        plt.rcParams["font.sans-serif"] = _CJK_FONTS  # 尽力而为
        return None
    except Exception:  # noqa: BLE001
        return None


# XML 1.0 不允许的控制字符（保留 \t \n \r）
_ILLEGAL_XL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _clean(text) -> str:
    """文本消毒：None/非标类型统一转字符串，并剥掉 XML 控制字符。

    控制字符必须在这里处理而不是在 Excel 那一侧：Word/Excel/PPT 三种格式最终都
    写成 XML，一条含 \\x00~\\x1f 的 AI 回答就能让整份报告生成失败（openpyxl 抛
    IllegalCharacterError，lxml 抛 ValueError）。失败的是用户等了 30 天的报告。
    """
    if text is None:
        return ""
    if not isinstance(text, str):
        try:
            text = str(text)
        except Exception:  # noqa: BLE001
            return ""
    return _ILLEGAL_XL.sub("", text)


def _put(ws, row: int, col: int, value):
    """写 Excel 单元格，阻止以 = 开头的内容被存成公式。

    探针问题和 AI 回答片段是不可信外部文本：openpyxl 看到 "=" 开头的字符串会把
    data_type 设为 f，用户打开报告时那条表达式就在他的 Excel 里跑起来了。
    控制字符已由 _clean 统一剥掉，这里只处理公式这一个面。
    """
    cell = ws.cell(row=row, column=col, value=value)
    if isinstance(value, str) and value.startswith("="):
        cell.data_type = "s"  # 强制按文本写入，=HYPERLINK(...) 只显示不执行
    return cell


# ---------------------------------------------------------------- 数据准备
def load_report_data() -> tuple[dict, list[dict]]:
    probes = et.load_probes()
    stats = et.compute_stats(probes)
    return stats, probes


def make_charts(stats: dict, tmp_dir: Path, warnings: list) -> dict:
    """生成三张图：结果分布 / 阶段趋势 / 各 AI 平台曝光率。失败 fail-open。"""
    charts: dict[str, str] = {}
    setup_matplotlib_font()
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        warnings.append("matplotlib 未安装，报告将仅含表格无图表（pip install matplotlib）")
        return charts

    # 1. 结果分布（有效样本四级 + 执行失败单列，失败不计入曝光率）
    try:
        keys = ["cited", "mentioned", "partial", "not_found"]
        labels = [et.RESULT_LABELS[k] for k in keys]
        values = [stats["counts"].get(k, 0) for k in keys]
        colors = ["#2e7d32", "#66bb6a", "#ffb74d", "#bdbdbd"]
        if stats.get("errors"):
            labels.append("执行失败")
            values.append(stats["errors"])
            colors.append("#9e9e9e")
        fig, ax = plt.subplots(figsize=(6, 3.6))
        bars = ax.bar(labels, values, color=colors)
        ax.bar_label(bars, padding=2)
        ax.set_title("回测结果分布（执行失败不计入曝光率）")
        ax.set_ylabel("探针数")
        fig.tight_layout()
        path = tmp_dir / "dist.png"
        fig.savefig(path, dpi=150)
        plt.close(fig)
        charts["dist"] = str(path)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"结果分布图生成失败（已跳过）: {type(exc).__name__}")

    # 2. 阶段趋势：曝光率 + 被引用（带来源）占比双线，后者用于观察来源链接流失
    try:
        if stats["trend"]:
            xs = [t["stage"] for t in stats["trend"]]
            ys = [round(t["rate"] * 100, 1) for t in stats["trend"]]
            ys_cited = [round(t.get("cited_rate", 0) * 100, 1) for t in stats["trend"]]
            fig, ax = plt.subplots(figsize=(6, 3.6))
            ax.plot(xs, ys, marker="o", color="#1565c0", label="曝光率（引用+提及）")
            ax.plot(xs, ys_cited, marker="s", color="#c62828", linestyle="--",
                    label="被引用（带来源）占比")
            for x, y in zip(xs, ys):
                ax.annotate(f"{y:.0f}%", (x, y), textcoords="offset points",
                            xytext=(0, 8), ha="center", fontsize=9)
            for x, y in zip(xs, ys_cited):
                ax.annotate(f"{y:.0f}%", (x, y), textcoords="offset points",
                            xytext=(0, -14), ha="center", fontsize=9, color="#c62828")
            ax.set_ylim(0, 100)
            ax.set_title("阶段趋势：曝光率 vs 被引用占比（执行失败已剔除）")
            ax.set_ylabel("%")
            ax.legend(loc="best", fontsize=8)
            fig.tight_layout()
            path = tmp_dir / "trend.png"
            fig.savefig(path, dpi=150)
            plt.close(fig)
            charts["trend"] = str(path)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"趋势图生成失败（已跳过）: {type(exc).__name__}")

    # 3. 各 AI 平台曝光率（仅有效样本>0 的平台；全部执行失败的平台不进图）
    try:
        engine_items = [(n, v) for n, v in stats["per_engine"].items() if v["total"] > 0]
        if engine_items:
            names = [n for n, _ in engine_items]
            rates = [round(v["rate"] * 100, 1) for _, v in engine_items]
            fig, ax = plt.subplots(figsize=(6.4, 3.6))
            bars = ax.barh(names[::-1], rates[::-1], color="#42a5f5")
            ax.bar_label(bars, padding=2, fmt="%.0f%%")
            ax.set_xlim(0, 100)
            ax.set_title("各 AI 平台曝光率（执行失败不计入）")
            ax.set_xlabel("%")
            fig.tight_layout()
            path = tmp_dir / "engines.png"
            fig.savefig(path, dpi=150)
            plt.close(fig)
            charts["engines"] = str(path)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"平台对比图生成失败（已跳过）: {type(exc).__name__}")

    return charts


def _summary_lines(stats: dict, probes: list[dict]) -> list[str]:
    errors = stats.get("errors", 0)
    lines = [f"探针总数：{stats['total_probes']}（有效回测 {stats['done']}，"
             f"执行失败 {errors}，待回测 {stats['pending']}）"]
    if stats["done"]:
        c = stats["counts"]
        lines.append(f"结果分布：被引用 {c['cited']} ｜ 被提及 {c['mentioned']} ｜ "
                     f"间接提及 {c['partial']} ｜ 未提及 {c['not_found']}")
        lines.append(f"曝光率（引用+提及）：{stats['citation_rate'] * 100:.1f}%"
                     f"（执行失败不计入分母）")
        lines.append(f"综合得分：{stats['score']} / 100（按 引用3分/提及2分/间接1分 加权）")
        if stats["trend"]:
            lines.append("阶段趋势：" + " → ".join(
                f"{t['stage']} 曝光 {t['rate'] * 100:.0f}% / 引用 {t.get('cited_rate', 0) * 100:.0f}%"
                for t in stats["trend"]))
        engines_valid = {k: v for k, v in stats["per_engine"].items() if v["total"] > 0}
        if engines_valid:
            best = max(engines_valid.items(), key=lambda kv: kv[1]["rate"])
            lines.append(f"表现最佳 AI 平台：{best[0]}（曝光率 {best[1]['rate'] * 100:.0f}%）")
        health = et.link_health(probes)
        if health["urls"]:
            line = (f"文章在线状态：{health['alive']}/{health['urls']} 个已发布链接仍可访问")
            if health["dead"]:
                line += f"，确认失效 {health['dead']}（404/410，需补投或改链）"
            if health["unknown"]:
                line += (f"，未能确认 {health['unknown']}"
                         f"（网络/风控拦截，不代表已失效）")
            if health["checked_at"]:
                line += f"（检查于 {health['checked_at'][:16].replace('T', ' ')}）"
            lines.append(line)
    else:
        lines.append("尚无有效回测记录，以下为探针计划视图。")
    if errors:
        breakdown = " / ".join(f"{et.error_label(t)}×{n}"
                               for t, n in sorted(stats.get("error_breakdown", {}).items(),
                                                  key=lambda kv: -kv[1]))
        lines.append(f"执行失败：{errors} 条（{breakdown}），属登录拦截/脚本异常等技术问题，"
                     f"不计入曝光率；修复探针适配后可重跑")
    return lines


def _compare_rows(compare: dict) -> list[list]:
    """跨阶段对比表行：阶段/有效/被引用/引用率/曝光率/执行失败/链接留存。"""
    rows = []
    for s in compare.get("stages", []):
        evi = f"{s['evidence_rate'] * 100:.0f}%" if s["cited"] else "-"
        rows.append([_clean(s["stage"]), s["valid"], s["cited"],
                     f"{s['cited_rate'] * 100:.0f}%", f"{s['exposure_rate'] * 100:.0f}%",
                     s["errors"], evi])
    return rows


def _detail_rows(probes: list[dict]) -> list[list]:
    rows = []
    for p in sorted(probes, key=lambda x: (str(x.get("package_id", "")), str(x.get("due_at", "")))):
        if (p.get("result") or "") == et.ERROR_RESULT:
            result_txt = f"执行失败（{et.error_label(p.get('error_type', ''))}）"
        else:
            result_txt = et.RESULT_LABELS.get(p.get("result") or "", "待回测")
        note = p.get("answer_snippet") or p.get("error_note") or ""
        rows.append([_clean(p.get("stage")), _clean(p.get("engine_name")),
                     _clean(p.get("platform")), _clean(p.get("question")),
                     result_txt, _clean(note)[:120]])
    return rows


# ---------------------------------------------------------------- 闭环区块（v1.6.0）
def load_campaign_report(campaign_id: str, warnings: list) -> dict:
    """按需加载战役闭环数据。任何异常都只告警、不阻断原有回测报告。"""
    if not campaign_id:
        return {}
    try:
        import geo_campaign as gc
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        try:
            import geo_campaign as gc
        except ImportError:
            warnings.append(f"闭环模块不可用，跳过战役 {campaign_id} 的报告区块")
            return {}
    try:
        data = gc.campaign_report_data(campaign_id)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"战役 {campaign_id} 闭环数据读取失败（已跳过）: "
                        f"{type(exc).__name__}: {exc}")
        return {}
    if not data:
        warnings.append(f"未找到战役 {campaign_id}，报告中不含闭环区块")
    return data


def campaign_sections(data: dict) -> dict:
    """把闭环数据转成报告用的文本行与三张表，供 Word/Excel/PPT 复用。"""
    if not data:
        return {}
    c, track, loop = data["campaign"], data["track"], data["loop"]
    cmp, actions = data["compare"], data["actions"]
    lines = [
        f"战役 {c['id']}（{c['product']}）：目标受众 {len(c['audiences'])} 类"
        f"（{'、'.join(c['audiences']) or '未指定'}），"
        f"投放场景 {len(c['scenarios'])} 类（{'、'.join(c['scenarios']) or '未指定'}）",
        f"KPI 加权达成率 {track['attainment']}%（有效回测 {track['sample_total']} 条）",
        f"闭环状态 {loop['loop_health']}：行动 {loop['actions_total']} 条，"
        f"完成 {loop['actions_done']} 条（{loop['completion']}%），"
        f"KPI 快照 {loop['snapshots']} 次（基线 {loop['baseline']}）",
    ]
    for dim, h in cmp["highlights"].items():
        lines.append(f"{dim} 维度：最佳 {h['best']['key']} "
                     f"{h['best']['exposure_rate'] * 100:.0f}%，"
                     f"最弱 {h['worst']['key']} {h['worst']['exposure_rate'] * 100:.0f}%"
                     f"（差 {h['gap'] * 100:.0f}pp）")
    lines.append(f"下一步：{loop['next_step']}")

    kpi_rows = [[_clean(r["name"]), _clean(r["metric"]),
                 _clean(f"{r['op']} {r['target']}"), _clean(r["actual"]),
                 _clean(r["status"]), r["samples"], r["weight"]]
                for r in track["kpis"]]
    dim_rows = []
    for dim, rows in cmp["dimensions"].items():
        for r in rows:
            dim_rows.append([_clean(dim), _clean(r["key"]), r["valid"],
                             _clean(f"{r['exposure_rate'] * 100:.0f}%"),
                             _clean(f"{r['citation_rate'] * 100:.0f}%"),
                             r["score"], r["errors"],
                             "是" if r["sufficient"] else "样本不足"])
    action_rows = [[_clean(a["priority"]), _clean(a["status"]),
                    _clean(a["type"]), _clean(a["finding"]),
                    _clean(a["action"]), _clean(a["expected_gain"])]
                   for a in actions[:12]]
    action_lines = [f"[{a['priority'].upper()}/{a['status']}] "
                    f"{a['type']} → {a['target']}：{a['action']}"
                    for a in actions[:5]]
    return {"lines": lines, "kpi_rows": kpi_rows, "dim_rows": dim_rows,
            "action_rows": action_rows, "action_lines": action_lines,
            "title": f"投放闭环（战役 {c['id']}）"}


# ---------------------------------------------------------------- Word
def build_word(stats: dict, probes: list[dict], out_path: Path,
               charts: dict, title: str, warnings: list,
               campaign: str = "") -> bool:
    try:
        from docx import Document
        from docx.oxml.ns import qn
        from docx.shared import Inches, Pt
    except ImportError:
        warnings.append("python-docx 未安装，跳过 Word 报告（pip install python-docx）")
        return False
    try:
        doc = Document()
        # 全局中文字体，防止乱码
        try:
            style = doc.styles["Normal"]
            style.font.name = "Microsoft YaHei"
            style.font.size = Pt(10.5)
            rpr = style._element.get_or_add_rPr()
            rfonts = rpr.get_or_add_rFonts()
            rfonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        except Exception:  # noqa: BLE001
            warnings.append("Word 默认字体设置失败（不影响内容）")

        doc.add_heading(_clean(title), level=0)
        doc.add_paragraph(f"生成时间：{_dt.datetime.now().strftime('%Y-%m-%d %H:%M')}")
        doc.add_heading("一、总体结论", level=1)
        for line in _summary_lines(stats, probes):
            doc.add_paragraph(line, style="List Bullet")

        if charts.get("dist"):
            doc.add_heading("二、结果分布", level=1)
            try:
                doc.add_picture(charts["dist"], width=Inches(5.5))
            except Exception:  # noqa: BLE001
                warnings.append("Word 插入结果分布图失败（已跳过）")
        if charts.get("trend"):
            doc.add_heading("三、阶段趋势", level=1)
            try:
                doc.add_picture(charts["trend"], width=Inches(5.5))
            except Exception:  # noqa: BLE001
                warnings.append("Word 插入趋势图失败（已跳过）")
        if charts.get("engines"):
            doc.add_heading("四、各 AI 平台曝光率", level=1)
            try:
                doc.add_picture(charts["engines"], width=Inches(5.8))
            except Exception:  # noqa: BLE001
                warnings.append("Word 插入平台对比图失败（已跳过）")

        compare = et.compare_stages(probes)
        if compare["stages"]:
            doc.add_heading("五、跨阶段对比（来源链接留存）", level=1)
            cmp_headers = ["阶段", "有效样本", "被引用", "引用率", "曝光率",
                           "执行失败", "链接留存"]
            cmp_table = doc.add_table(rows=1, cols=len(cmp_headers))
            cmp_table.style = "Light Grid Accent 1"
            for i, h in enumerate(cmp_headers):
                cmp_table.rows[0].cells[i].text = h
            for row in _compare_rows(compare):
                cells = cmp_table.add_row().cells
                for i, val in enumerate(row):
                    cells[i].text = _clean(val)
            doc.add_paragraph(f"结论：{_clean(compare['verdict'])}")

        doc.add_heading("六、回测明细", level=1)
        rows = _detail_rows(probes)
        headers = ["阶段", "AI平台", "投放平台", "探针问题", "结果", "AI回答片段"]
        table = doc.add_table(rows=1, cols=len(headers))
        table.style = "Light Grid Accent 1"
        for i, h in enumerate(headers):
            table.rows[0].cells[i].text = h
        for row in rows[:200]:  # 上限保护，避免超大文档
            cells = table.add_row().cells
            for i, val in enumerate(row):
                cells[i].text = _clean(val)
        if not rows:
            doc.add_paragraph("（暂无探针记录）")

        sections = campaign_sections(load_campaign_report(campaign, warnings))
        if sections:
            doc.add_heading(f"七、{sections['title']}", level=1)
            for line in sections["lines"]:
                doc.add_paragraph(line, style="List Bullet")
            for heading, headers, table_rows in (
                    ("KPI 达成情况", ["指标", "metric", "目标", "实际", "判定", "样本", "权重"],
                     sections["kpi_rows"]),
                    ("多维对比", ["维度", "分组", "有效", "曝光率", "引用率", "得分", "失败", "可判读"],
                     sections["dim_rows"][:40]),
                    ("优化行动台账", ["优先级", "状态", "类型", "发现", "行动", "预期收益"],
                     sections["action_rows"])):
                if not table_rows:
                    continue
                doc.add_heading(heading, level=2)
                t = doc.add_table(rows=1, cols=len(headers))
                t.style = "Light Grid Accent 1"
                for i, h in enumerate(headers):
                    t.rows[0].cells[i].text = h
                for row in table_rows:
                    cells = t.add_row().cells
                    for i, val in enumerate(row):
                        cells[i].text = _clean(val)

        doc.save(out_path)
        return True
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"Word 报告生成失败: {type(exc).__name__}: {exc}")
        return False


# ---------------------------------------------------------------- Excel
def build_excel(stats: dict, probes: list[dict], out_path: Path,
                title: str, warnings: list, campaign: str = "") -> bool:
    try:
        from openpyxl import Workbook
        from openpyxl.chart import BarChart, LineChart, Reference
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        warnings.append("openpyxl 未安装，跳过 Excel 报告（pip install openpyxl）")
        return False
    try:
        wb = Workbook()
        bold = Font(bold=True)
        head_fill = PatternFill("solid", fgColor="DDEBF7")

        # 汇总页
        ws = wb.active
        ws.title = "汇总"
        _put(ws, 1, 1, _clean(title)).font = Font(bold=True, size=14)
        _put(ws, 2, 1, f"生成时间：{_dt.datetime.now().strftime('%Y-%m-%d %H:%M')}")
        row = 4
        for line in _summary_lines(stats, probes):
            _put(ws, row, 1, line)
            row += 1

        # 图表数据页（原生图表数据源）
        cd = wb.create_sheet("图表数据")
        cd["A1"], cd["B1"] = "AI平台", "曝光率%"
        r = 2
        for name, v in stats["per_engine"].items():
            _put(cd, r, 1, _clean(name))
            _put(cd, r, 2, round(v["rate"] * 100, 1))
            r += 1
        engine_rows = r - 2
        trend_start = r + 2
        cd.cell(row=trend_start - 1, column=1, value="阶段")
        cd.cell(row=trend_start - 1, column=2, value="曝光率%")
        r = trend_start
        for t in stats["trend"]:
            _put(cd, r, 1, _clean(t["stage"]))
            _put(cd, r, 2, round(t["rate"] * 100, 1))
            r += 1
        trend_rows = r - trend_start

        # 原生图表（Excel 自渲染字体，无乱码风险）
        if engine_rows > 0:
            try:
                bar = BarChart()
                bar.title = "各 AI 平台曝光率"
                bar.add_data(Reference(cd, min_col=2, min_row=1, max_row=1 + engine_rows),
                             titles_from_data=True)
                bar.set_categories(Reference(cd, min_col=1, min_row=2, max_row=1 + engine_rows))
                bar.height, bar.width = 8, 16
                ws.add_chart(bar, f"D{4}")
            except Exception:  # noqa: BLE001
                warnings.append("Excel 平台对比图插入失败（已跳过）")
        if trend_rows > 0:
            try:
                line = LineChart()
                line.title = "阶段趋势"
                line.add_data(Reference(cd, min_col=2, min_row=trend_start - 1,
                                        max_row=trend_start - 1 + trend_rows),
                              titles_from_data=True)
                line.set_categories(Reference(cd, min_col=1, min_row=trend_start,
                                              max_row=trend_start - 1 + trend_rows))
                line.height, line.width = 8, 16
                ws.add_chart(line, f"D{22}")
            except Exception:  # noqa: BLE001
                warnings.append("Excel 趋势图插入失败（已跳过）")

        # 跨阶段对比页（来源链接留存观察）
        compare = et.compare_stages(probes)
        cmp_ws = wb.create_sheet("跨阶段对比")
        cmp_headers = ["阶段", "有效样本", "被引用", "引用率", "曝光率", "执行失败", "链接留存"]
        for i, h in enumerate(cmp_headers, start=1):
            cell = cmp_ws.cell(row=1, column=i, value=h)
            cell.font = bold
            cell.fill = head_fill
            cell.alignment = Alignment(horizontal="center")
        for ridx, row in enumerate(_compare_rows(compare), start=2):
            for cidx, val in enumerate(row, start=1):
                _put(cmp_ws, ridx, cidx, _clean(val))
        verdict_row = len(_compare_rows(compare)) + 3
        _put(cmp_ws, verdict_row, 1, _clean(f"结论：{compare['verdict']}"))
        for i, width in enumerate([8, 10, 10, 10, 10, 10, 10], start=1):
            cmp_ws.column_dimensions[get_column_letter(i)].width = width

        # 明细页
        det = wb.create_sheet("明细")
        headers = ["阶段", "AI平台", "投放平台", "探针问题", "结果", "AI回答片段", "到期时间"]
        for i, h in enumerate(headers, start=1):
            cell = det.cell(row=1, column=i, value=h)
            cell.font = bold
            cell.fill = head_fill
            cell.alignment = Alignment(horizontal="center")
        for ridx, p in enumerate(sorted(
                probes, key=lambda x: str(x.get("due_at", ""))), start=2):
            _put(det, ridx, 1, _clean(p.get("stage")))
            _put(det, ridx, 2, _clean(p.get("engine_name")))
            _put(det, ridx, 3, _clean(p.get("platform")))
            _put(det, ridx, 4, _clean(p.get("question")))
            if (p.get("result") or "") == et.ERROR_RESULT:
                result_txt = f"执行失败（{et.error_label(p.get('error_type', ''))}）"
            else:
                result_txt = et.RESULT_LABELS.get(p.get("result") or "", "待回测")
            _put(det, ridx, 5, result_txt)
            _put(det, ridx, 6, _clean(p.get("answer_snippet")
                                      or p.get("error_note") or "")[:500])
            _put(det, ridx, 7, _clean(p.get("due_at")))
        for i, width in enumerate([8, 12, 12, 40, 12, 60, 18], start=1):
            det.column_dimensions[get_column_letter(i)].width = width

        sections = campaign_sections(load_campaign_report(campaign, warnings))
        if sections:
            cw = wb.create_sheet("投放闭环")
            r = 1
            _put(cw, r, 1, _clean(sections["title"])).font = Font(bold=True, size=13)
            r += 2
            for line in sections["lines"]:
                _put(cw, r, 1, _clean(line))
                r += 1
            for heading, headers, table_rows in (
                    ("KPI 达成情况", ["指标", "metric", "目标", "实际", "判定", "样本", "权重"],
                     sections["kpi_rows"]),
                    ("多维对比", ["维度", "分组", "有效", "曝光率", "引用率", "得分", "失败", "可判读"],
                     sections["dim_rows"][:40]),
                    ("优化行动台账", ["优先级", "状态", "类型", "发现", "行动", "预期收益"],
                     sections["action_rows"])):
                if not table_rows:
                    continue
                r += 1
                _put(cw, r, 1, _clean(heading)).font = bold
                r += 1
                for i, h in enumerate(headers, start=1):
                    cell = _put(cw, r, i, _clean(h))
                    cell.font = bold
                    cell.fill = head_fill
                r += 1
                for row in table_rows:
                    for i, val in enumerate(row, start=1):
                        _put(cw, r, i, _clean(val))
                    r += 1
            for i, width in enumerate([18, 18, 16, 14, 14, 14, 14, 14], start=1):
                cw.column_dimensions[get_column_letter(i)].width = width

        wb.save(out_path)
        return True
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"Excel 报告生成失败: {type(exc).__name__}: {exc}")
        return False


# ---------------------------------------------------------------- PPT
def build_ppt(stats: dict, probes: list[dict], out_path: Path,
              charts: dict, title: str, warnings: list,
              campaign: str = "") -> bool:
    try:
        from pptx import Presentation
        from pptx.util import Inches, Pt
    except ImportError:
        warnings.append("python-pptx 未安装，跳过 PPT 报告（pip install python-pptx）")
        return False
    try:
        prs = Presentation()

        def add_title_slide(t, sub):
            slide = prs.slides.add_slide(prs.slide_layouts[0])
            slide.shapes.title.text = _clean(t)
            if slide.placeholders[1] is not None:
                slide.placeholders[1].text = _clean(sub)

        def add_bullet_slide(t, lines):
            slide = prs.slides.add_slide(prs.slide_layouts[1])
            slide.shapes.title.text = _clean(t)
            tf = slide.placeholders[1].text_frame
            tf.word_wrap = True
            for i, line in enumerate(lines):
                p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                p.text = _clean(line)
                p.font.size = Pt(16)

        def add_image_slide(t, img, fallback_lines):
            slide = prs.slides.add_slide(prs.slide_layouts[5])
            slide.shapes.title.text = _clean(t)
            if img and Path(img).exists():
                try:
                    slide.shapes.add_picture(img, Inches(1.2), Inches(1.7), width=Inches(7.6))
                    return
                except Exception:  # noqa: BLE001
                    warnings.append(f"PPT 插图失败（{Path(img).name}，改用文字）")
            from pptx.util import Inches as _In
            box = slide.shapes.add_textbox(_In(1.2), _In(1.9), _In(7.6), _In(4.5))
            tf = box.text_frame
            tf.word_wrap = True
            for i, line in enumerate(fallback_lines or ["（无数据）"]):
                p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                p.text = _clean(line)
                p.font.size = Pt(15)

        add_title_slide(title,
                        f"GEO 投放效果回测报告 ｜ 生成时间 "
                        f"{_dt.datetime.now().strftime('%Y-%m-%d %H:%M')}")
        add_bullet_slide("总体结论", _summary_lines(stats, probes))

        trend_lines = [f"{t['stage']}：曝光率 {t['rate'] * 100:.0f}% ／ "
                       f"被引用 {t.get('cited_rate', 0) * 100:.0f}%"
                       f"（有效 {t['total']}，执行失败 {t.get('errors', 0)}）"
                       for t in stats["trend"]]
        add_image_slide("阶段趋势", charts.get("trend"), trend_lines)

        compare = et.compare_stages(probes)
        cmp_lines = [
            f"{s['stage']}：被引用（带来源）{s['cited_rate'] * 100:.0f}%"
            f"（{s['cited']}/{s['valid']}），曝光率 {s['exposure_rate'] * 100:.0f}%，"
            f"执行失败 {s['errors']}"
            + (f"，链接留存 {s['evidence_rate'] * 100:.0f}%" if s["cited"] else "")
            for s in compare["stages"]
        ]
        cmp_lines.append(_clean(compare["verdict"]))
        if compare["stages"]:
            add_bullet_slide("跨阶段对比（来源链接留存）", cmp_lines)

        engine_lines = [f"{n}：曝光率 {v['rate'] * 100:.0f}%（有效 {v['total']} 探针"
                        + (f"，执行失败 {v['errors']}" if v.get("errors") else "") + "）"
                        for n, v in stats["per_engine"].items()]
        add_image_slide("各 AI 平台曝光率", charts.get("engines"), engine_lines)

        dist_lines = [f"{et.RESULT_LABELS[k]}：{stats['counts'].get(k, 0)}"
                      for k in ("cited", "mentioned", "partial", "not_found")]
        if stats.get("errors"):
            dist_lines.append(f"执行失败（不计入曝光率）：{stats['errors']}")
        add_image_slide("结果分布", charts.get("dist"), dist_lines)

        sections = campaign_sections(load_campaign_report(campaign, warnings))
        if sections:
            loop_lines = list(sections["lines"])
            loop_lines += sections["action_lines"]
            add_bullet_slide(sections["title"], loop_lines)

        # 明细表（最多 12 行，保证排版不溢出）
        rows = _detail_rows(probes)[:12]
        if rows:
            slide = prs.slides.add_slide(prs.slide_layouts[5])
            slide.shapes.title.text = "回测明细（节选）"
            n_rows, n_cols = len(rows) + 1, 6
            shape = slide.shapes.add_table(n_rows, n_cols,
                                           Inches(0.4), Inches(1.6),
                                           Inches(9.2), Inches(0.4 * n_rows))
            table = shape.table
            headers = ["阶段", "AI平台", "投放平台", "探针问题", "结果", "回答片段"]
            for i, h in enumerate(headers):
                cell = table.cell(0, i)
                cell.text = h
                cell.text_frame.paragraphs[0].font.size = Pt(11)
            for ri, row in enumerate(rows, start=1):
                for ci, val in enumerate(row):
                    cell = table.cell(ri, ci)
                    cell.text = _clean(val)[:60]
                    cell.text_frame.paragraphs[0].font.size = Pt(10)

        prs.save(out_path)
        return True
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"PPT 报告生成失败: {type(exc).__name__}: {exc}")
        return False


# ---------------------------------------------------------------- CLI
def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="GEO 投放效果报告生成器")
    ap.add_argument("--format", default="all", choices=["all", "word", "excel", "ppt"])
    ap.add_argument("--out-dir", default="",
                    help="输出目录，优先级高于 GCP_REPORT_DIR；两者都不设时用桌面")
    ap.add_argument("--title", default="", help="报告标题，默认 GEO 投放效果报告")
    ap.add_argument("--campaign", default="",
                    help="战役 id：在报告里追加 KPI 达成/多维对比/优化行动/闭环状态区块")
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir) if args.out_dir else resolve_desktop()
    out_dir.mkdir(parents=True, exist_ok=True)
    title = args.title or "GEO 投放效果报告"
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M")

    stats, probes = load_report_data()
    warnings: list[str] = []
    if not probes:
        warnings.append("当前无探针数据，报告将以空数据生成（投放后运行 effect_tracker.py sync）")

    with tempfile.TemporaryDirectory() as td:
        charts = make_charts(stats, Path(td), warnings)
        formats = ["word", "excel", "ppt"] if args.format == "all" else [args.format]
        written = []
        for fmt in formats:
            if fmt == "word":
                path = out_dir / f"GEO投放效果报告_{stamp}.docx"
                if build_word(stats, probes, path, charts, title, warnings,
                              campaign=args.campaign):
                    written.append(path)
            elif fmt == "excel":
                path = out_dir / f"GEO投放效果报告_{stamp}.xlsx"
                if build_excel(stats, probes, path, title, warnings,
                               campaign=args.campaign):
                    written.append(path)
            else:
                path = out_dir / f"GEO投放效果报告_{stamp}.pptx"
                if build_ppt(stats, probes, path, charts, title, warnings,
                             campaign=args.campaign):
                    written.append(path)

    for w in warnings:
        print(f"[WARN] {w}")
    if written:
        for p in written:
            print(f"[OK] 已生成 {p}")
        return 0
    print("[FAIL] 所有格式均生成失败，请查看上方告警", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
