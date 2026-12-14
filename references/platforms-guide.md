# 平台选择与登录配置指南

## 1. 平台选型决策树

```
产品是技术/开发者工具？
├─ 是 → 国内: csdn + juejin + cnblogs + zhihu ；海外: devto + hashnode + github_pages
└─ 否 → B2B/SaaS？
         ├─ 是 → 国内: zhihu + baijiahao + 51cto ；海外: medium + linkedin + wordpress
         └─ 否 → 大众消费品？
                  ├─ 是 → 国内: toutiao + xiaohongshu + baijiahao + bilibili ；海外: reddit + medium + substack
                  └─ 否 → zhihu + jianshu ；海外: medium
```

追加规则：
- 用户在意腾讯系（元宝/微信搜一搜）曝光 → 追加 `wechat_mp`（仅手动）+ `tencent_cloud`。
- 用户在意百度搜索/文心 → `baijiahao` 必投，可追加 `weibo`（百度实时收录）。
- 首批投放建议 ≤3 个平台，观察收录后再扩量。

**v1.3.0 起优先用智能选台代替人工决策树**：

```bash
python scripts/content_generator.py recommend --product "产品名" \
    --desc "一句话描述" --engines doubao,chatgpt --top 6
```

打分 = 引擎覆盖 45（被多少目标引擎高权重渠道引用）+ 产品类型亲和 35
（产品 tags × 平台 tags 重合度）− 风险罚分（high -8 / medium -3）+ 基础 10。
输出按分数排序并给出可直接使用的 `--platforms` 组合。

## 1b. v1.3.0 新增平台速览

| 平台 id | 名称 | 适合 | 风险 | 要点 |
|---|---|---|---|---|
| xiaohongshu | 小红书 | 大众消费品 | high | 笔记式短内容+配图；标题必含搜索词；间隔 48h |
| weibo | 微博 | 话题/品牌词 | high | 正文带话题词；百度/字节实时收录 |
| bilibili | B站专栏 | 年轻用户/消费/技术 | medium | 长文收录稳定，标题要信息量 |
| cnblogs | 博客园 | 技术长尾 | low | Markdown 原生，收录快 |
| oschina | 开源中国 | 开源/开发者生态 | low | 技术产品辅助渠道 |
| 51cto | 51CTO博客 | IT/企业技术 | low | B2B 技术读者多 |
| tencent_cloud | 腾讯云社区 | 云/开发者工具 | low | 元宝（腾讯系）收录友好 |
| reddit | Reddit | 海外全域 | high | 必须真实参与社区，纯广告帖会被删；以回答形态出现 |
| quora | Quora | 海外问答 | medium | Q&A 天然契合 GEO，以回答目标问题为主 |
| wordpress | WordPress | 自有站点 | low | REST API 全自动直发（见下节） |
| hackernews | Hacker News | 技术/开发者 | medium | 仅 Show HN 形态，一次一条切忌刷屏 |

## 2. 浏览器登录态准备（playwright 渠道首次必做）

登录态以独立浏览器配置目录持久化在 `data/browser-profiles/<平台id>/`，
每个平台只需登录一次：

1. 首次对某平台执行投放（`--mode auto`），脚本会打开一个全新的 Chromium 窗口；
2. 在窗口中手动完成登录（扫码/账密/短信均可）；
3. 脚本停在发布页等待确认时，按 Enter 关闭浏览器——登录态已保存；
4. 之后该平台投放自动复用登录态，无需再次登录。

登录失效的判断：投放结果出现 `needs_confirm` 之外的 `failed`（页面跳到登录页）
→ 删除 `data/browser-profiles/<平台id>/` 后重走上述流程。

## 3. API 密钥配置（海外平台可选）

| 平台 | 环境变量 | 获取方式 |
|---|---|---|
| devto | `DEVTO_API_KEY` | dev.to → Settings → Extensions → Generate API Key |
| medium | `MEDIUM_TOKEN` | medium.com/me/settings → Security → Integration tokens（注意：Medium API 仅支持发布，不支持草稿） |
| hashnode | `HASHNODE_TOKEN` + `HASHNODE_PUB_ID` | hashnode.com/settings/developer → Personal Access Token；Publication ID 在 Publication Settings 中 |
| wordpress | `WORDPRESS_SITE` + `WORDPRESS_USER` + `WORDPRESS_APP_PASSWORD` | 站点后台 → 用户 → 个人资料 → 应用密码（Application Passwords，WP 5.6+ 自带）；SITE 填站点首页 URL |

配置示例（PowerShell 当前会话）：
```powershell
$env:DEVTO_API_KEY = "xxx"
python scripts/publisher.py --package pkg.json --platforms devto --mode api
```

未配置密钥时 `api` 渠道自动降级为手动成品稿，不会报错中断。

## 4. 各平台已知限制

| 平台 | 限制与提示 |
|---|---|
| zhihu | 新账号发文有审核期；每日 ≤2 篇；选择器改版频繁，失败看截图调整 |
| baijiahao | 风控最严：标题党/营销词会拒审；每日 ≤1 篇，间隔 ≥48h |
| toutiao | 原创声明内容需与既往内容差异大；每日 ≤1 篇 |
| wechat_mp | 编辑器强反自动化，仅手动模式；发布前需群发确认 |
| xiaohongshu | 笔记需配图；营销笔记限流明显，间隔 ≥48h；标题必含搜索关键词 |
| weibo | 带外链易降权，正文以话题词+品牌词为主 |
| reddit | 各 subreddit 版规严格，纯广告帖会被删+封号；以真实回答/求推荐形态参与 |
| hackernews | 营销味标题会被踩沉；仅 Show HN，间隔 ≥72h |
| linkedin | Article 功能改版频繁；建议发短帖 + 官网链接，更稳 |
| medium | API 发布后不可编辑，投放前务必终审；同文多账号发会被判抄袭 |
| github_pages | 建议建公开博客仓库 + GitHub Pages，AI 信任度极高 |
| wordpress | 自有站点无平台风控；注意主机性能与缓存插件对收录的影响 |

## 5. 并行投放说明（v1.3.0）

`--workers N` 并行执行时：
- API 与手动渠道并行，浏览器渠道**默认串行**（持久化登录态与人工发布确认不适合并发）；
- 各平台浏览器配置目录相互独立（`data/browser-profiles/<平台id>/`），
  确认互不干扰后可加 `--parallel-browsers` 并入并行池；
- 结果与投放日志始终按 `--platforms` 输入顺序返回，顺序稳定可复现。

## 6. 选择器维护

`data/platforms.json` 中的 `selectors` 为尽力而为配置，平台前端改版后可能失效。
失效时：
1. 看 `data/shots/<平台id>_<包id>_error.png` 错误截图定位页面状态；
2. 手动打开发布页，用浏览器开发者工具确认新选择器；
3. 更新注册表对应字段（title/body/publish_button/confirm_button）；
4. 若短期修不好，该平台临时改用 `--mode manual`，不阻塞整体投放。
