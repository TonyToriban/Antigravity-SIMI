# A股行业与指数估值周报（100% 免费开源方案）

零付费 API、零账号依赖，每周自动拉取 **申万一级 31 个行业近 10 年估值百分位 + 流通市值历史权重变化 + 宽基与红利策略指数估值**，并一键生成：

- `output/weekly_valuation_YYYY-MM-DD.html`（交互式估值温度表网页，支持筛选与排序）
- `output/weekly_valuation_YYYY-MM-DD.png`（高清长图，复刻雪牛牛估值表排版，适合直接转发微信/飞书）
- `output/weekly_valuation_YYYY-MM-DD.xlsx`（多 Sheet Excel：申万31行业估值与权重 / 行业近10年历史权重 / 宽基与策略指数）
- `output/weekly_valuation_YYYY-MM-DD.csv`（平面数据表）

## 免费数据源

1. **申万宏源研究 (`AKShare`)**：`index_analysis_weekly_sw` / `index_analysis_monthly_sw`，覆盖全部 31 个申万一级行业近 10 年 PE、PB、股息率、流通市值（用于计算历史权重）、成交额占比、周涨跌幅。首次运行抓取近 10 年历史并缓存到 `data/sw_l1_history.csv`，后续每周增量运行仅需 **2~5 秒**。
2. **雪球蛋卷公开估值接口**：`https://danjuanfunds.com/djapi/index_eva/dj`，实时免费返回 63 个宽基、红利策略与主题指数的 PE/PB/股息率/ROE 及历史百分位。

## 手动运行

```bash
./run_weekly.sh
```

## 每周自动运行方案（3 种免费方式任选）

### 方式一：GitHub Actions + GitHub Pages（推荐，0 费用、电脑关机也能跑）
推送到 GitHub Public 仓库后，开启 Settings → Pages（Branch `main` / `/docs`）与 Settings → Actions → General → `Read and write permissions`。内置工作流 `.github/workflows/friday_weekly.yml` 将在每周五 19:30（北京时间）自动拉取最新数据并更新网站。

### 方式二：macOS 本机 `crontab`
在终端执行 `crontab -e`，添加一行（每周五 19:30 自动运行）：
```cron
30 19 * * 5 /bin/zsh "<项目绝对路径>/run_weekly.sh" >> "<项目绝对路径>/data/cron.log" 2>&1
```

### 方式三：搭配 WorkBuddy / 免费 Gemini 网页版做 AI 深度复盘
打开网站首页，点击右上角「一键复制本周复盘 Prompt」按钮，直接粘贴到免费 Gemini 网页版或 WorkBuddy 即可获得深度文字复盘。
