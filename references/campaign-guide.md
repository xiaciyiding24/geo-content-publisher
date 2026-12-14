# GEO 投放闭环指南（受众 / 场景 / KPI）

适用对象：需要"明确打给谁、在什么场景下被问到、效果怎么衡量、不达标怎么改"的投放。
脚本只做计划、统计与建议，**不代用户向 AI 平台提问、不伪造回测结果**。

## 1. 三个概念先分清

- **目标受众（audience）**：真实人群，如"中小企业主""运营负责人"。字段：`id`、`name`、
  `keywords`（该人群会用的问法）、`priority`、`platforms`（该人群常出没的内容平台）、
  `pain_points`（可选，写进模板供 Agent 润色时参考）。
- **投放场景（scenario）**：用户是带着什么意图提问的，如"选型对比""上手实践"。字段：
  `id`、`name`、`intent`（`informational`/`comparison`/`how_to`/`review`/`purchase`）、
  `queries`（提问词模板，支持 `{product}` `{kw}` `{audience}` `{scenario}`）、`platforms`。
- **KPI**：可衡量的效果目标。字段：`id`、`name`、`metric`、`target`、`op`（`>=`/`<=`）、
  `min_samples`、`weight`。样本不足时判 `insufficient`，不计入达成率分母。

受众回答"打给谁"，场景回答"在什么问法下被找到"，KPI 回答"怎样算做到了"。

## 2. 快速上手

```bash
python scripts/geo_campaign.py sample --out campaign.json
# 编辑 campaign.json：改 product/engines/platforms/audiences/scenarios/kpis
python scripts/geo_campaign.py init --id crm --product "云雀CRM" --config campaign.json
python scripts/geo_campaign.py plan --id crm --top 8
python scripts/geo_campaign.py loop --id crm
```

不想先写文件时可直接内联（受众/场景用 JSON 数组，KPI 用 JSON 数组）：

```bash
python scripts/geo_campaign.py init --id crm --product "云雀CRM" --engines doubao,deepseek \
    --audiences '[{"id":"smb","name":"中小企业主","keywords":["中小企业"],"platforms":["zhihu"]}]' \
    --scenarios '[{"id":"sel","name":"选型对比","intent":"comparison","queries":["{kw}怎么选？"]}]' \
    --kpis '[{"metric":"exposure_rate","target":0.5,"op":">=","weight":3}]'
python scripts/geo_campaign.py list
```

`init --id` 重复时默认拒绝，确认要覆盖才加 `--replace`。

## 3. 可用的 KPI 指标

| metric | 含义 | 建议方向 |
|---|---|---|
| `exposure_rate` | (被引用+被提及) / 有效样本 | `>=` |
| `citation_rate` | 带来源链接的被引用 / 有效样本 | `>=` |
| `score` | 四级结果加权综合分 0-100 | `>=` |
| `citation_quality` | 带来源 / 被引用 | `>=` |
| `evidence_rate` | 带来源 / 有效样本 | `>=` |
| `error_rate` | 执行失败 / (有效+失败) | `<=` |
| `done_count` | 有效回测样本数 | `>=` |
| `coverage_rate` | 实际投放平台 / 计划平台 | `>=` |

默认目标：曝光率 ≥50%、被引用率 ≥20%、引用质量 ≥60%、覆盖完成率 ≥80%、执行失败率 ≤20%，
每组至少 3 条有效样本。执行失败（登录拦截/JS 失败/网络不通）**不进曝光率分母**，只单独计数。

## 4. 计划阶段：精准度 × 覆盖率

`plan` 沿用 `content_generator recommend` 的引擎覆盖 45 + 类型亲和 35 − 风险罚分 + 基础 10，
再叠加战役层亲和，两个分数分别输出：

- **精准度** = 原选台分 × 0.5 + 受众偏好平台 25 + 场景指定平台 25 + 意图内容形态 10（上限 50）；
- **覆盖率** = 命中目标 AI 引擎渠道的比例 × 100；
- **综合分** = 精准度 × 0.6 + 覆盖率 × 0.4。

同时生成"受众 × 场景"提问矩阵。模板里的 `{kw}` 取该受众的第一个关键词，
`{product}` 取产品名；提问词会随探针写入 `question`，回测时按真实问法提问。

## 5. 投放与同步：让维度有真实数据

内容包带上 targeting，发布日志与探针就会自动携带受众/场景：

```bash
python scripts/content_generator.py new --product "云雀CRM" \
    --audience "中小企业主,运营负责人" --scenario "选型对比,上手实践" \
    --platforms zhihu,csdn --out pkg.json
python scripts/publisher.py --package pkg.json --platforms zhihu,csdn --dry-run
python scripts/geo_campaign.py sync --id crm --package pkg.json --days 1,7,30 --dry-run
python scripts/geo_campaign.py sync --id crm --package pkg.json --days 1,7,30
python scripts/effect_tracker.py list --due
```

`sync` 只把**真实发布日志**里的记录转成探针，并为每条探针分配一个受众×场景×提问词组合；
重复运行按 `(包,平台,引擎,阶段,受众,场景)` 去重，不会重复生成。随后仍由 Agent 按 R7 流程
真实提问并用 `record` 录入结果。

## 6. 追踪、对比、优化

```bash
python scripts/geo_campaign.py track --id crm
python scripts/geo_campaign.py track --id crm --snapshot
python scripts/geo_campaign.py compare --id crm --dims audience,scenario,engine,stage
python scripts/geo_campaign.py optimize --id crm --dry-run
python scripts/geo_campaign.py optimize --id crm
python scripts/geo_campaign.py actions --id crm
python scripts/geo_campaign.py actions --id crm --action-id AC_XXXXXXXX --status done
python scripts/geo_campaign.py loop --id crm
```

判读口径：

- `track`：达成率 = 已达标权重 / 有效权重 × 100；`at_risk`（距目标 ≤10%）算半达标，
  `insufficient` 不进分母。`--snapshot` 写入历史，`loop` 会显示基线与当前差值。
- `compare`：每个维度给出有效/曝光率/被引用率/得分/证据留存率，并标出样本不足的组；
  同时给出"受众 × 场景"交叉表与最佳/最弱细分（仅当两组都达到最小样本）。
- `optimize`：汇总四类信号生成行动——KPI 缺口、细分差异、引擎补投缺口、探针适配健康、
  来源链接流失。每条行动含 `priority`、`finding`、`action`、`expected_gain`、`loop_stage`。
  相同 `(战役,类型,目标)` 的未关闭行动不会重复开单。
- `actions --status` 可选 `open`/`doing`/`done`/`dismissed`，回写后才算完成优化。
- `loop`：把"投放→追踪→分析→优化→再投放"压缩成一屏，直接给出下一步该做什么。

报告里也要能看到闭环。给 R7 的图文报告加 `--campaign` 即追加"投放闭环"区块
（KPI 达成情况、多维对比、优化行动台账、闭环状态与下一步），Word/Excel/PPT 三格式一致；
不带该参数时报告与旧版完全相同：

```bash
python scripts/effect_tracker.py report --format all --campaign crm
python scripts/report_builder.py --format excel --out-dir reports --campaign crm
```

`stats` 的对话框摘要在探针带有受众/场景维度时也会多输出两行分组对比。

## 7. 可扩展性与数据落点

- 新增 KPI：在 `geo_campaign.py` 的 `SUPPORTED_METRICS` 注册指标名，并在 `metric_values()`
  里补一行算法；配置文件、CLI、台账格式都不用改。
- 新增对比维度：在 `DIM_FIELDS` 注册字段映射即可。
- 战役配置 `<data_dir>/geo_campaigns.json`、行动台账 `<data_dir>/geo_actions.json`、
  KPI 快照 `<data_dir>/geo_kpi_history.jsonl` 都是用户历史，遵循 `GCP_DATA_DIR` 隔离，
  不随包上传；损坏时先备份为 `.corrupt-*` 再重建，不静默清空。
- 所有解析都用 `.get`，老版本内容包/探针缺字段时退化为"未指定"，历史统计口径不变。
