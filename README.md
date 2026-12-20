# A股复盘监控台（行业估值周报 + 自选个股日报）

100% 免费、零付费 API Key、零服务器成本，依托 GitHub Actions + GitHub Pages 自动运行的双看板系统：

1. **行业估值周报（`docs/index.html`）**：申万 31 个一级行业近 10 年估值百分位、历史市值权重变化、宽基与红利策略全景。每周五晚自动更新（`.github/workflows/friday_weekly.yml`）。
2. **自选个股日报（`docs/stocks.html`）**：腾讯行情/K 线/主力资金流/所属板块 + 百度近 5 年 PE/PB 估值带 + 同花顺一致预期（前向 PE/PEG）+ 新浪财报与研报 + 巨潮官方公告与分红 + 所属申万行业估值联动 + 规则化 100 分制评分与每日轨迹快照。每个工作日 17:30 自动更新（`.github/workflows/daily_stocks.yml`）。

## 如何增删每日跟踪的个股

直接编辑根目录的 [`stocks_config.json`](stocks_config.json)，在 `stocks` 数组里新增条目即可：

```json
{
  "code": "600519",
  "name": "贵州茅台",
  "hk_code": "",
  "sw_l1": "食品饮料",
  "tags": ["消费龙头"],
  "note": "重点跟踪批价与分红率"
}
```

推送后，在 GitHub Actions 里手动运行一次 `Daily A-Share Stock Tracker Auto Update`（或等待次日 17:30 自动运行）即可出现在看板顶部切换栏。

## 本地手动运行

```bash
# 更新行业估值周报
./run_weekly.sh

# 更新自选个股日报
.venv/bin/python fetch_stocks.py && .venv/bin/python generate_stocks_report.py
```
