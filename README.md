# NewsEventFeed · 新闻事件时间轴 RSS 订阅源

把「一条新闻」做成「一条可订阅的事件时间轴」：GitHub Actions **每小时**增量抓取后续报道 → 并入 `data/<slug>/event.json` → 重新生成 `<slug>.xml` → GitHub Pages 对外提供 RSS 2.0 订阅地址。一个仓库容纳全部事件，按 slug 隔离，互不干扰。

- 首页（列出全部 feed）：<https://ghaner.github.io/NewsEventFeed/>
- 仓库：<https://github.com/ghaner/NewsEventFeed>

## 当前事件

| slug | 事件 | 订阅地址 |
|---|---|---|
| `merck-moderna-interpath-005` | 默克与Moderna：个体化新抗原疗法intismeran autogene联合Keytruda的II期INTerpath-005达临床项目扩展标准 | <https://ghaner.github.io/NewsEventFeed/merck-moderna-interpath-005.xml> |

## 目录

```
src/events.json        事件清单（slug / keywords / since_days / feed / data_dir）
src/sources.json       渲染配置（event_json 解析器 + file 模式：读 data/<slug>/event.json）
src/generate_feed.py   通用「列表页 → RSS」生成器（配置驱动）；event_json 解析器把时间轴节点映射为条目
src/rebuild.py         把 Actions 抓到的 incoming.jsonl 合并进 event.json（去重→对齐→合并→版本快照）
src/fetch_articles.py  Google News RSS 抓取（.last_fetch 水位线增量，缺 pubDate 丢弃）
src/resolve_urls.py    把历史 Google 跳转链接还原为原文
data/<slug>/           meta.json / analysis.json / articles.jsonl / event.json
<slug>.xml             每事件一个 feed（根目录）
index.html             Pages 首页：列出全部 feed + 一键复制订阅地址
.github/workflows/generate.yml  每小时（cron 0 * * * *）增量抓取 + Pages 部署（双 job）
```

## 发布口径与已知事项

- 节点时间全部为**北京时间（UTC+8）**；feed 的 `pubDate` 为 RFC822（+0800）。
- `guid` = `来源链接#节点ID`，创建后不变；同一来源被多个节点引用时不会互相覆盖。
- 本仓库由 CI 小时级抓取产生的节点是「占位监测」精度（每条报道独立成节点、标题常带媒体后缀），与本地归类合并的人工节点（一个进展一个节点）在同一 feed 中共存，属设计预期。
- 无新增时 `rebuild.py` 打印 `NO_NEW`，不产生空提交；抓取失败或 0 条时保留上一版 feed。
- 新增事件：在 `src/events.json` 加一条 + 建 `data/<slug>/`（放 4 个文件）+ 在 `src/sources.json` 加同名源 + `index.html` 的 `FEEDS` 加一项，推送到 `main` 即自动纳入每小时更新。
