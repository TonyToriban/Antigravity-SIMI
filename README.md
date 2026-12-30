# A股 & 港股复盘监控台（行业估值周报 + 自选个股日报）

100% 免费、零付费 API Key、零服务器成本，依托 GitHub Actions + GitHub Pages 自动运行的双看板系统（完整支持手机端 PWA 添加到主屏幕）：

1. **行业估值周报（`docs/index.html`）**：申万 31 个一级行业近 10 年估值百分位、历史市值权重变化、宽基与红利策略全景。每周六北京时间 09:00 自动更新（确保申万与蛋卷双源严格对齐周五收盘），并同步刷新个股页的行业联动分位。
2. **自选个股日报（`docs/stocks.html`）**：支持 A 股（含 A+H 溢价）与港股；含今日异动与预警雷达、可排序/筛选全景总表、公平归一化风格评分、120 日触摸 K 线与观察价线、5 年 PE/PB 温度带、筹码分布、资金流、财报分红、公告研报与多日轨迹双轴趋势图。每个工作日 17:30 自动更新（休市日自动跳过空提交）。

## 如何增删自选股与设置观察预警线

直接编辑 [`stocks_config.json`](stocks_config.json)：

```json
{
  "code": "003816",
  "market": "a",
  "name": "中国广核",
  "hk_code": "01816",
  "sw_l1": "公用事业",
  "style": "dividend",
  "tags": ["核电龙头", "红利防御"],
  "alerts": {
    "buy_price": null,
    "sell_price": null,
    "buy_pe_pct": 20,
    "sell_pe_pct": 85
  },
  "note": "重点跟踪要点"
}
```

- `style` 支持：`dividend`（红利防御）、`growth`（成长趋势）、`cyclical`（周期装备）、`balanced`（均衡配置）。
- `alerts` 中 `buy_price` / `sell_price` 填写数字后会在 K 线图画出参考虚线，触及后进入顶部「今日异动与预警雷达」（不写真实仓位，Public 仓库无隐私风险）。

## 可选：开启 0 成本每日/每周消息推送

在仓库 `Settings → Secrets and variables → Actions → New repository secret` 中按需填入任意一个即可自动生效（完全私密）：

- **飞书群机器人**：`FEISHU_WEBHOOK_URL`
- **企业微信机器人**：`WECHAT_WEBHOOK_URL`
- **iPhone Bark**：`BARK_URL`（如 `https://api.day.app/你的Key`）
- **邮箱 SMTP**：`EMAIL_SENDER`、`EMAIL_PASSWORD`、`EMAIL_TO`（可选 `EMAIL_SMTP` 默认 `smtp.qq.com`，`EMAIL_PORT` 默认 `465`）

## 本地手动运行

```bash
# 更新行业估值周报
./run_weekly.sh

# 更新自选个股日报（5天智能缓存；加 --force-full 强制全量重拉低频数据）
.venv/bin/python fetch_stocks.py && .venv/bin/python generate_stocks_report.py
```
