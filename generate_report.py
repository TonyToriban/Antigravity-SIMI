#!/usr/bin/env python3
"""
A股行业与指数估值周报 - 报告生成模块
生成：
1. 高颜值估值温度表 HTML（复刻雪牛牛估值表排版 + 申万31行业历史权重演化）
2. 高清长图 PNG（调用本机 Google Chrome 无头渲染，适合直接转发微信/飞书）
3. 多 Sheet Excel 表格 + CSV（方便进一步筛选、透视与存档）
"""

import os
import json
import html
import shutil
import subprocess
from datetime import datetime

import pandas as pd
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
DOCS_DIR = os.path.join(BASE_DIR, "docs")
ARCHIVE_DIR = os.path.join(DOCS_DIR, "archive")
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(ARCHIVE_DIR, exist_ok=True)

PROCESSED_JSON = os.path.join(DATA_DIR, "latest_valuation_data.json")
SW_HISTORY_CSV = os.path.join(DATA_DIR, "sw_l1_history.csv")


def fmt_num(v, suffix="", digits=2, default="—"):
    if v is None or pd.isna(v):
        return default
    return f"{float(v):.{digits}f}{suffix}"


def fmt_signed(v, suffix="%", digits=2):
    if v is None or pd.isna(v):
        return "—"
    v = float(v)
    sign = "+" if v > 0 else ""
    return f"{sign}{v:.{digits}f}{suffix}"


def method_badge_html(method: str) -> str:
    cls_map = {
        "PE": "badge-pe",
        "PB": "badge-pb",
        "股息率": "badge-dy",
        "盈利收益率": "badge-ey",
    }
    cls = cls_map.get(method, "badge-pe")
    return f'<span class="method-badge {cls}">{html.escape(method)}</span>'


def status_pill_html(label: str, key: str) -> str:
    return f'<span class="status-pill status-{html.escape(key)}">{html.escape(label)}</span>'


def gauge_bar_html(val_str: str, pct: float | None) -> str:
    if pct is None or pd.isna(pct):
        pos = 50.0
        pct_str = "—"
    else:
        pos = max(1.0, min(99.0, float(pct)))
        pct_str = f"{float(pct):.1f}%"
    return f"""
    <div class="gauge-wrap">
      <span class="gauge-val">{val_str}</span>
      <div class="gauge-track">
        <div class="seg seg-1"></div>
        <div class="seg seg-2"></div>
        <div class="seg seg-3"></div>
        <div class="seg seg-4"></div>
        <div class="gauge-needle" style="left: {pos:.1f}%;"></div>
      </div>
      <span class="gauge-pct">{pct_str}</span>
    </div>
    """


def render_sw_rows(rows: list[dict]) -> str:
    out = []
    for r in rows:
        pct = r["primary_pct"]
        val_str = fmt_num(r["primary_value"], "", 2)
        w_diff = r["weight_diff_10y"]
        if w_diff is not None:
            if w_diff > 0.15:
                diff_cls = "delta-up"
                arrow = "▲"
            elif w_diff < -0.15:
                diff_cls = "delta-down"
                arrow = "▼"
            else:
                diff_cls = "delta-flat"
                arrow = "•"
            diff_html = f'<span class="{diff_cls}">{arrow}{abs(w_diff):.2f}%</span>'
        else:
            diff_html = '<span class="delta-flat">—</span>'

        chg = r["chg_pct"]
        chg_cls = "chg-up" if (chg is not None and chg > 0) else ("chg-down" if (chg is not None and chg < 0) else "chg-flat")

        pe_sub = f"分位 {r['pe_pct']:.0f}%" if r["pe_pct"] is not None else "—"
        pb_sub = f"分位 {r['pb_pct']:.0f}%" if r["pb_pct"] is not None else "—"
        dy_sub = f"分位 {r['dy_pct']:.0f}%" if r["dy_pct"] is not None else "—"
        sample_note = "10年" if r["sample_count"] >= 100 else f"{max(1, round(r['sample_count']/12))}年"

        out.append(f"""
        <tr class="data-row"
            data-status="{r['status_key']}"
            data-pct="{pct if pct is not None else 999}"
            data-weight="{r['weight_now'] if r['weight_now'] is not None else 0}"
            data-dy="{r['dy'] if r['dy'] is not None else 0}"
            data-wdiff="{w_diff if w_diff is not None else 0}"
            data-chg="{chg if chg is not None else 0}">
          <td class="col-name">
            <div class="item-name">{html.escape(r['name'])}</div>
            <div class="item-code">{html.escape(r['code'])} · {sample_note}</div>
          </td>
          <td class="col-method">{method_badge_html(r['method'])}</td>
          <td class="col-gauge">{gauge_bar_html(val_str, pct)}</td>
          <td class="col-status">{status_pill_html(r['status_label'], r['status_key'])}</td>
          <td class="col-num">
            <div class="num-main">{fmt_num(r['pe'], '', 2)}</div>
            <div class="num-sub">{pe_sub}</div>
          </td>
          <td class="col-num">
            <div class="num-main">{fmt_num(r['pb'], '', 2)}</div>
            <div class="num-sub">{pb_sub}</div>
          </td>
          <td class="col-num">
            <div class="num-main">{fmt_num(r['dy'], '%', 2)}</div>
            <div class="num-sub">{dy_sub}</div>
          </td>
          <td class="col-weight">
            <div class="num-main">{fmt_num(r['weight_now'], '%', 2)} {diff_html}</div>
            <div class="num-sub">均值 {fmt_num(r['weight_avg_10y'], '%', 2)} · 1Y {fmt_num(r['weight_1y'], '%', 2)}</div>
          </td>
          <td class="col-num">
            <div class="num-main">{fmt_num(r['turnover_share'], '%', 2)}</div>
            <div class="num-sub {chg_cls}">周 {fmt_signed(chg, '%', 2)}</div>
          </td>
        </tr>
        """)
    return "\n".join(out)


def render_index_rows(rows: list[dict]) -> str:
    out = []
    for r in rows:
        pct = r["primary_pct"]
        val_suffix = "%" if r["method"] == "股息率" else ""
        val_str = fmt_num(r["primary_value"], val_suffix, 2)
        pe_sub = f"分位 {r['pe_pct']:.1f}%" if r["pe_pct"] is not None else "—"
        pb_sub = f"分位 {r['pb_pct']:.1f}%" if r["pb_pct"] is not None else "—"

        out.append(f"""
        <tr class="data-row"
            data-status="{r['status_key']}"
            data-pct="{pct if pct is not None else 999}"
            data-weight="0"
            data-dy="{r['dy'] if r['dy'] is not None else 0}"
            data-wdiff="0">
          <td class="col-name">
            <div class="item-name">{html.escape(r['name'])}</div>
            <div class="item-code">{html.escape(r['code'])}</div>
          </td>
          <td class="col-method">{method_badge_html(r['method'])}</td>
          <td class="col-gauge">{gauge_bar_html(val_str, pct)}</td>
          <td class="col-status">{status_pill_html(r['status_label'], r['status_key'])}</td>
          <td class="col-num">
            <div class="num-main">{fmt_num(r['pe'], '', 2)}</div>
            <div class="num-sub">{pe_sub}</div>
          </td>
          <td class="col-num">
            <div class="num-main">{fmt_num(r['pb'], '', 2)}</div>
            <div class="num-sub">{pb_sub}</div>
          </td>
          <td class="col-num">
            <div class="num-main">{fmt_num(r['dy'], '%', 2)}</div>
            <div class="num-sub">股息率</div>
          </td>
          <td class="col-num">
            <div class="num-main">{fmt_num(r['roe'], '%', 1)}</div>
            <div class="num-sub">净资产收益</div>
          </td>
          <td class="col-num">
            <div class="num-main">{fmt_num(r['ey'], '%', 2)}</div>
            <div class="num-sub">盈利收益率</div>
          </td>
        </tr>
        """)
    return "\n".join(out)


def render_weight_movers(sw_all: list[dict]) -> str:
    valid = [r for r in sw_all if r["weight_diff_10y"] is not None]
    gainers = sorted(valid, key=lambda x: x["weight_diff_10y"], reverse=True)[:6]
    losers = sorted(valid, key=lambda x: x["weight_diff_10y"])[:6]
    max_abs = max([abs(r["weight_diff_10y"]) for r in gainers + losers] + [1.0])

    def bars_html(items, is_gain):
        html_rows = []
        for r in items:
            d = r["weight_diff_10y"]
            w_pct = min(100.0, abs(d) / max_abs * 100.0)
            bar_cls = "mover-bar-up" if is_gain else "mover-bar-down"
            sign = "+" if d > 0 else ""
            html_rows.append(f"""
            <div class="mover-row">
              <div class="mover-name">{html.escape(r['name'])}</div>
              <div class="mover-track"><div class="mover-fill {bar_cls}" style="width: {w_pct:.1f}%"></div></div>
              <div class="mover-val {'delta-up' if is_gain else 'delta-down'}">{sign}{d:.2f}%</div>
              <div class="mover-now">现 {r['weight_now']:.2f}%</div>
            </div>
            """)
        return "\n".join(html_rows)

    return f"""
    <div class="movers-grid">
      <div class="mover-card">
        <div class="mover-title"><span class="dot-up"></span>近10年市值权重扩张 Top 6 行业（较10年均值）</div>
        {bars_html(gainers, True)}
      </div>
      <div class="mover-card">
        <div class="mover-title"><span class="dot-down"></span>近10年市值权重收缩 Top 6 行业（较10年均值）</div>
        {bars_html(losers, False)}
      </div>
    </div>
    """


def render_friday_review_deck(data: dict) -> str:
    """周五晚复盘总览模块：本周涨跌排行 + 资金拥挤度 + 三低机会雷达"""
    sw_all = data["sw_all"]
    valid_chg = [r for r in sw_all if r.get("chg_pct") is not None]
    up_cnt = sum(1 for r in valid_chg if r["chg_pct"] > 0)
    down_cnt = sum(1 for r in valid_chg if r["chg_pct"] < 0)
    flat_cnt = len(valid_chg) - up_cnt - down_cnt
    avg_chg = sum(r["chg_pct"] for r in valid_chg) / max(1, len(valid_chg))

    top_up = sorted(valid_chg, key=lambda x: x["chg_pct"], reverse=True)[:5]
    top_down = sorted(valid_chg, key=lambda x: x["chg_pct"])[:5]
    max_chg = max([abs(r["chg_pct"]) for r in top_up + top_down] + [1.0])

    # 资金拥挤度 Top 5 (成交额占比)
    valid_turn = [r for r in sw_all if r.get("turnover_share") is not None]
    top_turn = sorted(valid_turn, key=lambda x: x["turnover_share"], reverse=True)[:5]

    # 三低共振：估值主分位 < 20% 且 历史权重分位 < 20%
    triple_low = [
        r for r in sw_all
        if r.get("primary_pct") is not None and r["primary_pct"] < 20
        and r.get("weight_pct") is not None and r["weight_pct"] < 20
    ]
    # PE/PB 双低（均 < 20%）
    double_low = [
        r for r in sw_all
        if r.get("pe_pct") is not None and r["pe_pct"] < 20
        and r.get("pb_pct") is not None and r["pb_pct"] < 20
    ]

    def chg_bars(items, is_up):
        rows_html = []
        for r in items:
            c = r["chg_pct"]
            w = min(100.0, abs(c) / max_chg * 100.0)
            bar_cls = "mover-bar-up" if c >= 0 else "mover-bar-down"
            val_cls = "delta-up" if c >= 0 else "delta-down"
            rows_html.append(f"""
            <div class="rev-row">
              <div class="rev-name">{html.escape(r['name'])}</div>
              <div class="mover-track"><div class="mover-fill {bar_cls}" style="width:{w:.1f}%"></div></div>
              <div class="rev-val {val_cls}">{fmt_signed(c, '%', 2)}</div>
              <div class="rev-pill">{status_pill_html(r['status_label'], r['status_key'])}</div>
            </div>
            """)
        return "\n".join(rows_html)

    triple_pills = "".join(
        f'<span class="radar-chip"><strong>{html.escape(r["name"])}</strong> 分位{r["primary_pct"]:.1f}% · 权分位{r["weight_pct"]:.1f}%</span>'
        for r in triple_low
    ) or '<span class="radar-empty">本周暂无估值与权重双&lt;20%行业</span>'

    double_names = "、".join(r["name"] for r in double_low) or "暂无"
    turn_str = " · ".join(f"{r['name']} {r['turnover_share']:.1f}%" for r in top_turn)

    return f"""
    <div class="review-deck">
      <div class="review-head">
        <div class="review-head-left">
          <span class="rev-badge">周五复盘</span>
          <span class="review-title">本周行业强弱 · 资金拥挤 · 低估共振雷达</span>
        </div>
        <div class="review-kpi">
          <span>上涨 <strong class="delta-up">{up_cnt}</strong> / 下跌 <strong class="delta-down">{down_cnt}</strong>{f' / 平 {flat_cnt}' if flat_cnt else ''}</span>
          <span>31行业等权周涨跌 <strong class="{'delta-up' if avg_chg >= 0 else 'delta-down'}">{fmt_signed(avg_chg, '%', 2)}</strong></span>
        </div>
      </div>
      <div class="review-grid">
        <div class="review-col">
          <div class="review-sub"><span class="dot-up"></span>本周领涨 Top 5 行业</div>
          {chg_bars(top_up, True)}
        </div>
        <div class="review-col">
          <div class="review-sub"><span class="dot-down"></span>本周领跌 Top 5 行业</div>
          {chg_bars(top_down, False)}
        </div>
        <div class="review-col review-radar">
          <div class="review-sub"><span class="dot-blue"></span>估值&lt;20% 且 权重分位&lt;20%（双重冰点）</div>
          <div class="radar-chips">{triple_pills}</div>
          <div class="radar-meta"><strong>PE/PB 双低(&lt;20%)：</strong>{html.escape(double_names)}</div>
          <div class="radar-meta"><strong>成交拥挤 Top 5：</strong>{html.escape(turn_str)}</div>
        </div>
      </div>
    </div>
    """


def build_ai_prompt_text(data: dict) -> str:
    """生成可直接粘贴给免费 Gemini 网页版 / WorkBuddy 的本周深度复盘 Prompt 与结构化数据"""
    date_str = data["data_date"]
    ms = data["market_summary"]
    sw_all = data["sw_all"]
    valid_chg = [r for r in sw_all if r.get("chg_pct") is not None]
    top_up = sorted(valid_chg, key=lambda x: x["chg_pct"], reverse=True)[:5]
    top_down = sorted(valid_chg, key=lambda x: x["chg_pct"])[:5]
    low_inds = [r for r in sw_all if r["status_key"] == "low"]
    triple_low = [r for r in low_inds if r.get("weight_pct") is not None and r["weight_pct"] < 20]
    turn_top5 = sorted(sw_all, key=lambda x: x.get("turnover_share") or 0, reverse=True)[:5]

    lines = [
        f"请作为我的A股周五复盘分析师，基于以下真实收盘数据（数据日期：{date_str}），帮我完成一份结构化周度复盘：",
        "",
        "【一、全市场温度】",
        f"- 申万31个一级行业估值中位百分位：{ms['median_pct']}%（{ms['status_label']}）",
        f"- 四档分布：低估 {ms['dist']['low']} 个 | 合理偏低 {ms['dist']['mid_low']} 个 | 合理偏高 {ms['dist']['mid_high']} 个 | 高估 {ms['dist']['high']} 个",
        "",
        "【二、本周涨跌极值】",
        "- 领涨 Top 5：" + "、".join(f"{r['name']}({fmt_signed(r['chg_pct'], '%', 2)}, {r['status_label']})" for r in top_up),
        "- 领跌 Top 5：" + "、".join(f"{r['name']}({fmt_signed(r['chg_pct'], '%', 2)}, {r['status_label']})" for r in top_down),
        "- 成交额占比 Top 5：" + "、".join(f"{r['name']}({r['turnover_share']}%)" for r in turn_top5),
        "",
        "【三、低估行业与历史权重双低名单】",
    ]
    for r in low_inds:
        lines.append(
            f"- {r['name']}({r['method']}): 主分位 {r['primary_pct']}% | PE {r['pe']}({r['pe_pct']}%) | PB {r['pb']}({r['pb_pct']}%) | 股息率 {r['dy']}% | 当前权重 {r['weight_now']}%(历史权重分位 {r['weight_pct']}%) | 本周 {fmt_signed(r['chg_pct'], '%', 2)}"
        )
    lines.append("")
    lines.append("【四、核心宽基参考】")
    for b in data["benchmarks"]:
        lines.append(f"- {b['name']}: 主分位 {b['primary_pct']}%({b['status_label']}) | PE {b['pe']} | PB {b['pb']} | 股息率 {b['dy']}%")

    lines.extend([
        "",
        "请输出以下 4 个模块的复盘（简洁、有洞察、拒绝空话）：",
        "1. 本周主线总结：资金在交易什么风格？（结合领涨/领跌与成交拥挤度分析）",
        "2. 估值与拥挤度风险提示：哪些板块已经偏热/拥挤？",
        "3. 赔率最好的 3 个低估方向：从上述“低估+权重低位”名单里挑出 3 个最具均值回归潜力的行业，说明逻辑与潜在风险点。",
        "4. 下周观察清单：给出 3 个具体可跟踪的信号（如成交占比拐点、宽基分位变化等）。",
    ])
    return "\n".join(lines)


def build_html(data: dict, archive_dates: list[str] | None = None, is_archive_page: bool = False) -> str:
    data_date = data["data_date"]
    dt_obj = datetime.strptime(data_date, "%Y-%m-%d")
    week_num = dt_obj.isocalendar()[1]

    ms = data["market_summary"]
    dist = ms["dist"]
    total_ind = max(1, ms["total_industries"])
    pct_low = dist["low"] / total_ind * 100
    pct_ml = dist["mid_low"] / total_ind * 100
    pct_mh = dist["mid_high"] / total_ind * 100
    pct_high = dist["high"] / total_ind * 100

    sw_pe = data["sections"]["sw_pe_industries"]
    sw_pb = data["sections"]["sw_pb_industries"]
    broad = data["sections"]["broad_indices"]
    strategy = data["sections"]["strategy_indices"]

    # 统计每个板块的低估+偏低数量
    def cheap_cnt(rows):
        return sum(1 for r in rows if r["status_key"] in ("low", "mid_low"))

    avg_strategy_dy = sum(r["dy"] for r in strategy) / max(1, len(strategy))

    # 大盘基准行
    bench_rows_html = []
    bench_rows_html.append(f"""
    <tr class="bench-highlight">
      <td><strong>全A 31行业中位数</strong></td>
      <td><strong>{ms['median_pct']:.1f}%</strong></td>
      <td>{status_pill_html(ms['status_label'], ms['status_key'])}</td>
      <td>总流通 {data['sw_meta']['total_float_mcap_yi']:,.0f} 亿</td>
    </tr>
    """)
    for b in data["benchmarks"]:
        bench_rows_html.append(f"""
        <tr>
          <td>{html.escape(b['name'])}</td>
          <td><strong>{b['primary_pct']:.1f}%</strong></td>
          <td>{status_pill_html(b['status_label'], b['status_key'])}</td>
          <td>PE {fmt_num(b['pe'], '', 2)} · PB {fmt_num(b['pb'], '', 2)}</td>
        </tr>
        """)

    dj_date = data.get("danjuan_date")
    dj_suffix = f" · 宽基截面：{dj_date}" if (dj_date and dj_date != data_date) else ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-title" content="A股复盘" />
<meta name="theme-color" content="#0f172a" />
<link rel="manifest" href="{'../manifest.json' if is_archive_page else './manifest.json'}" />
<link rel="apple-touch-icon" href="{'../apple-touch-icon.png' if is_archive_page else './apple-touch-icon.png'}" />
<title>A股行业与指数估值周报 · {data_date}</title>
<style>
  :root {{
    --bg: #f3f5f9;
    --card: #ffffff;
    --text: #1e293b;
    --muted: #64748b;
    --border: #e5eaf2;
    --blue: #2563eb;
    --purple: #7c3aed;
    --gold: #d97706;
    --teal: #0d9488;
    --green-dark: #16a34a;
    --green-light: #4ade80;
    --amber: #f59e0b;
    --red: #ef4444;
  }}

  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", sans-serif;
    background: var(--bg);
    color: var(--text);
    font-size: 13px;
    line-height: 1.45;
    -webkit-font-smoothing: antialiased;
    padding: 18px 14px 28px;
  }}

  .page {{
    max-width: 1120px;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }}

  /* Header Banner */
  .hero {{
    background: linear-gradient(135deg, #fffdf7 0%, #f8fafc 55%, #eef6ff 100%);
    border: 1px solid #e7dfd0;
    border-radius: 14px;
    padding: 18px 22px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
  }}
  .hero-left {{ display: flex; align-items: center; gap: 16px; }}
  .logo-badge {{
    width: 56px;
    height: 56px;
    border-radius: 50%;
    background: radial-gradient(circle at 30% 30%, #fef3c7, #d97706);
    border: 3px solid #f59e0b;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    color: #fff;
    font-weight: 800;
    box-shadow: 0 4px 12px rgba(217, 119, 6, 0.25);
    flex-shrink: 0;
  }}
  .logo-badge span:first-child {{ font-size: 16px; letter-spacing: 0.5px; line-height: 1.1; }}
  .logo-badge span:last-child {{ font-size: 9px; opacity: 0.92; letter-spacing: 1px; }}

  .hero-title-row {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
  .hero-title {{ font-size: 22px; font-weight: 800; color: #0f172a; letter-spacing: -0.3px; }}
  .hero-tag {{
    background: linear-gradient(90deg, #b45309, #d97706);
    color: #fff;
    font-size: 11px;
    font-weight: 700;
    padding: 2px 9px;
    border-radius: 999px;
  }}
  .hero-sub {{ color: #475569; font-size: 13px; margin-top: 3px; }}
  .hero-pills {{ display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; }}
  .hero-pill {{
    background: #fff;
    border: 1px solid #e2e8f0;
    color: #475569;
    font-size: 11px;
    padding: 2px 9px;
    border-radius: 6px;
  }}

  .hero-right {{
    text-align: right;
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 6px;
  }}
  .week-pill {{
    background: #ecfdf5;
    border: 1px solid #a7f3d0;
    color: #047857;
    font-weight: 700;
    font-size: 13px;
    padding: 6px 14px;
    border-radius: 10px;
  }}
  .update-time {{ color: var(--muted); font-size: 11.5px; font-variant-numeric: tabular-nums; }}

  /* 4 Summary Cards */
  .cards-grid {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 12px;
  }}
  .summary-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 11px;
    padding: 12px 14px;
    border-left: 4px solid var(--blue);
    box-shadow: 0 1px 4px rgba(15, 23, 42, 0.03);
  }}
  .summary-card.c-blue {{ border-left-color: var(--blue); }}
  .summary-card.c-purple {{ border-left-color: var(--purple); }}
  .summary-card.c-gold {{ border-left-color: var(--gold); }}
  .summary-card.c-teal {{ border-left-color: var(--teal); }}
  .sc-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 5px; }}
  .sc-title {{ font-weight: 700; font-size: 13.5px; color: #0f172a; }}
  .sc-count {{ font-size: 11.5px; font-weight: 700; color: var(--muted); font-variant-numeric: tabular-nums; }}
  .sc-desc {{ font-size: 11.5px; color: var(--muted); line-height: 1.45; }}
  .sc-desc strong {{ color: #0f172a; }}

  /* Market Temperature Bar */
  .temp-panel {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    display: grid;
    grid-template-columns: 165px 1fr 185px;
    overflow: hidden;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
  }}
  .temp-left {{
    background: linear-gradient(135deg, #0f172a, #1e293b);
    color: #fff;
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    justify-content: center;
  }}
  .temp-left-title {{ font-size: 14px; font-weight: 700; }}
  .temp-left-sub {{ font-size: 11px; color: #94a3b8; margin-top: 3px; }}

  .temp-mid {{
    padding: 14px 18px;
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 8px;
  }}
  .dist-bar {{
    height: 22px;
    border-radius: 6px;
    overflow: hidden;
    display: flex;
    background: #e2e8f0;
  }}
  .dist-seg {{
    display: flex;
    align-items: center;
    justify-content: center;
    color: #fff;
    font-size: 11.5px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
  }}
  .dist-low {{ background: #16a34a; }}
  .dist-mid-low {{ background: #4ade80; color: #064e3b; }}
  .dist-mid-high {{ background: #d97706; }}
  .dist-high {{ background: #dc2626; }}

  .dist-legend {{
    display: flex;
    gap: 16px;
    font-size: 11.5px;
    color: var(--muted);
    flex-wrap: wrap;
  }}
  .dist-legend span {{ display: inline-flex; align-items: center; gap: 5px; }}
  .dot {{ width: 8px; height: 8px; border-radius: 50%; display: inline-block; }}

  .temp-right {{
    background: #fffbeb;
    border-left: 1px solid #fde68a;
    padding: 12px 16px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
  }}
  .temp-right-label {{ font-size: 11px; color: #78350f; font-weight: 600; }}
  .temp-right-val {{
    font-size: 26px;
    font-weight: 800;
    color: #b45309;
    font-variant-numeric: tabular-nums;
    line-height: 1.15;
    margin: 2px 0;
  }}

  /* Interactive Controls (hidden in export/print) */
  .controls {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 8px 14px;
  }}
  .ctrl-group {{ display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }}
  .ctrl-label {{ font-size: 12px; color: var(--muted); font-weight: 600; margin-right: 2px; }}
  .ctrl-btn {{
    border: 1px solid #cbd5e1;
    background: #fff;
    color: #334155;
    font-size: 12px;
    padding: 4px 10px;
    border-radius: 6px;
    cursor: pointer;
    transition: all 0.15s;
  }}
  .ctrl-btn:hover {{ background: #f1f5f9; }}
  .ctrl-btn.active {{ background: #0f172a; color: #fff; border-color: #0f172a; }}
  body.export-mode .controls {{ display: none !important; }}
  @media print {{ .controls {{ display: none !important; }} }}

  /* Section Tables */
  .section-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    overflow: hidden;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.035);
  }}
  .sec-header {{
    padding: 11px 16px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-bottom: 1px solid var(--border);
  }}
  .sec-header.h-blue {{ background: linear-gradient(90deg, #eff6ff, #fff); border-left: 4px solid var(--blue); }}
  .sec-header.h-purple {{ background: linear-gradient(90deg, #f5f3ff, #fff); border-left: 4px solid var(--purple); }}
  .sec-header.h-gold {{ background: linear-gradient(90deg, #fffbeb, #fff); border-left: 4px solid var(--gold); }}
  .sec-header.h-teal {{ background: linear-gradient(90deg, #f0fdfa, #fff); border-left: 4px solid var(--teal); }}

  .sec-title-wrap {{ display: flex; align-items: center; gap: 8px; }}
  .sec-icon {{
    width: 22px;
    height: 22px;
    border-radius: 6px;
    color: #fff;
    font-size: 11px;
    font-weight: 800;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }}
  .ic-blue {{ background: var(--blue); }}
  .ic-purple {{ background: var(--purple); }}
  .ic-gold {{ background: var(--gold); }}
  .ic-teal {{ background: var(--teal); }}

  .sec-title {{ font-size: 14.5px; font-weight: 800; color: #0f172a; }}
  .sec-sub {{ font-size: 12px; color: var(--muted); }}
  .sec-badge {{
    font-size: 11.5px;
    font-weight: 700;
    color: #475569;
    background: #f1f5f9;
    padding: 2px 9px;
    border-radius: 999px;
  }}

  table.val-table {{
    width: 100%;
    border-collapse: collapse;
    font-variant-numeric: tabular-nums;
  }}
  table.val-table thead th {{
    background: #f8fafc;
    color: #64748b;
    font-size: 11.5px;
    font-weight: 700;
    padding: 8px 10px;
    border-bottom: 1px solid var(--border);
    text-align: right;
    white-space: nowrap;
  }}
  table.val-table thead th:first-child {{ text-align: left; padding-left: 16px; }}
  table.val-table thead th:nth-child(2),
  table.val-table thead th:nth-child(3),
  table.val-table thead th:nth-child(4) {{ text-align: center; }}
  table.val-table thead th:last-child {{ padding-right: 16px; }}

  table.val-table tbody tr {{
    border-bottom: 1px solid #f1f5f9;
  }}
  table.val-table tbody tr:nth-child(even) {{ background: #fcfdff; }}
  table.val-table tbody tr:hover {{ background: #f1f5f9; }}
  table.val-table tbody tr:last-child {{ border-bottom: none; }}

  table.val-table td {{
    padding: 7.5px 10px;
    vertical-align: middle;
  }}
  table.val-table td.col-name {{ padding-left: 16px; text-align: left; min-width: 120px; }}
  table.val-table td.col-method {{ text-align: center; width: 68px; }}
  table.val-table td.col-gauge {{ text-align: center; width: 255px; }}
  table.val-table td.col-status {{ text-align: center; width: 84px; }}
  table.val-table td.col-num {{ text-align: right; white-space: nowrap; }}
  table.val-table td.col-weight {{ text-align: right; white-space: nowrap; min-width: 145px; }}
  table.val-table td:last-child {{ padding-right: 16px; }}

  .item-name {{ font-weight: 700; font-size: 13px; color: #0f172a; }}
  .item-code {{ font-size: 11px; color: #94a3b8; }}

  .num-main {{ font-weight: 700; font-size: 12.8px; color: #1e293b; }}
  .num-sub {{ font-size: 11px; color: #94a3b8; }}

  /* Method Badges */
  .method-badge {{
    display: inline-block;
    font-size: 11px;
    font-weight: 700;
    padding: 2px 7px;
    border-radius: 5px;
    color: #fff;
    min-width: 34px;
    text-align: center;
  }}
  .badge-pe {{ background: #3b82f6; }}
  .badge-pb {{ background: #8b5cf6; }}
  .badge-dy {{ background: #d97706; }}
  .badge-ey {{ background: #0d9488; }}

  /* Gauge Bar (Signature Reference Visual) */
  .gauge-wrap {{
    display: inline-flex;
    align-items: center;
    gap: 8px;
    justify-content: center;
  }}
  .gauge-val {{
    width: 48px;
    text-align: right;
    font-weight: 800;
    font-size: 13px;
    color: #0f172a;
  }}
  .gauge-track {{
    position: relative;
    width: 128px;
    height: 10px;
    border-radius: 5px;
    display: flex;
    overflow: visible;
    background: #e2e8f0;
  }}
  .gauge-track .seg {{ height: 100%; }}
  .gauge-track .seg-1 {{ width: 20%; background: #86efac; border-radius: 5px 0 0 5px; }}
  .gauge-track .seg-2 {{ width: 20%; background: #bbf7d0; }}
  .gauge-track .seg-3 {{ width: 40%; background: #fde68a; }}
  .gauge-track .seg-4 {{ width: 20%; background: #fca5a5; border-radius: 0 5px 5px 0; }}
  .gauge-needle {{
    position: absolute;
    top: -3px;
    width: 3px;
    height: 16px;
    background: #1e293b;
    border-radius: 2px;
    transform: translateX(-50%);
    box-shadow: 0 0 0 1.5px #fff;
  }}
  .gauge-pct {{
    width: 44px;
    text-align: left;
    font-size: 12px;
    font-weight: 700;
    color: #334155;
  }}

  /* Status Pills */
  .status-pill {{
    display: inline-block;
    font-size: 11px;
    font-weight: 700;
    padding: 2px 9px;
    border-radius: 999px;
    white-space: nowrap;
  }}
  .status-low {{ background: #dcfce7; color: #15803d; border: 1px solid #86efac; }}
  .status-mid_low {{ background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }}
  .status-mid_high {{ background: #fef3c7; color: #b45309; border: 1px solid #fcd34d; }}
  .status-high {{ background: #fee2e2; color: #b91c1c; border: 1px solid #fca5a5; }}
  .status-unknown {{ background: #f1f5f9; color: #64748b; }}

  /* Deltas */
  .delta-up {{ color: #dc2626; font-weight: 700; font-size: 11px; }}
  .delta-down {{ color: #16a34a; font-weight: 700; font-size: 11px; }}
  .delta-flat {{ color: #94a3b8; font-size: 11px; }}
  .chg-up {{ color: #dc2626 !important; }}
  .chg-down {{ color: #16a34a !important; }}

  /* Historical Weight Movers */
  .movers-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
  }}
  .mover-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 13px 16px;
  }}
  .mover-title {{
    font-size: 13px;
    font-weight: 800;
    color: #0f172a;
    margin-bottom: 10px;
    display: flex;
    align-items: center;
    gap: 7px;
  }}
  .dot-up {{ width: 8px; height: 8px; border-radius: 50%; background: #dc2626; }}
  .dot-down {{ width: 8px; height: 8px; border-radius: 50%; background: #16a34a; }}
  .mover-row {{
    display: grid;
    grid-template-columns: 74px 1fr 56px 68px;
    align-items: center;
    gap: 8px;
    margin-bottom: 6px;
    font-variant-numeric: tabular-nums;
  }}
  .mover-row:last-child {{ margin-bottom: 0; }}
  .mover-name {{ font-size: 12px; font-weight: 600; color: #334155; }}
  .mover-track {{ height: 8px; background: #f1f5f9; border-radius: 4px; overflow: hidden; }}
  .mover-fill {{ height: 100%; border-radius: 4px; }}
  .mover-bar-up {{ background: linear-gradient(90deg, #fca5a5, #dc2626); }}
  .mover-bar-down {{ background: linear-gradient(90deg, #86efac, #16a34a); }}
  .mover-val {{ text-align: right; font-size: 12px; }}
  .mover-now {{ text-align: right; font-size: 11px; color: var(--muted); }}

  /* Bottom Legend & Benchmark */
  .bottom-grid {{
    display: grid;
    grid-template-columns: 1fr 1.25fr;
    gap: 12px;
  }}
  .info-box {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px 16px;
  }}
  .info-title {{
    font-size: 13.5px;
    font-weight: 800;
    color: #0f172a;
    margin-bottom: 10px;
    padding-left: 8px;
    border-left: 3px solid #334155;
  }}
  .legend-row {{
    display: grid;
    grid-template-columns: 78px 1fr;
    align-items: center;
    gap: 10px;
    margin-bottom: 7px;
    font-size: 12px;
    color: #475569;
  }}
  .legend-note {{
    margin-top: 10px;
    padding-top: 8px;
    border-top: 1px dashed var(--border);
    font-size: 11.5px;
    color: var(--muted);
    line-height: 1.55;
  }}

  table.bench-table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
    font-variant-numeric: tabular-nums;
  }}
  table.bench-table th {{
    text-align: left;
    color: var(--muted);
    font-weight: 700;
    padding: 6px 8px;
    border-bottom: 1px solid var(--border);
    background: #f8fafc;
  }}
  table.bench-table td {{
    padding: 6px 8px;
    border-bottom: 1px solid #f1f5f9;
  }}
  table.bench-table tr.bench-highlight {{ background: #eff6ff; }}

  .footer {{
    background: #fff;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 10px 16px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 11.5px;
    color: var(--muted);
  }}

  /* Friday Weekly Review Deck */
  .review-deck {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    overflow: hidden;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.035);
  }}
  .review-head {{
    padding: 10px 16px;
    background: linear-gradient(90deg, #fff7ed 0%, #ffffff 55%, #f8fafc 100%);
    border-bottom: 1px solid var(--border);
    border-left: 4px solid #ea580c;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }}
  .review-head-left {{ display: flex; align-items: center; gap: 8px; }}
  .rev-badge {{
    background: #ea580c;
    color: #fff;
    font-size: 11px;
    font-weight: 800;
    padding: 2px 8px;
    border-radius: 5px;
  }}
  .review-title {{ font-size: 14px; font-weight: 800; color: #0f172a; }}
  .review-kpi {{ display: flex; gap: 14px; font-size: 12px; color: #475569; font-variant-numeric: tabular-nums; }}
  .review-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr 1.15fr;
    gap: 0;
  }}
  .review-col {{
    padding: 12px 15px;
    border-right: 1px solid #f1f5f9;
  }}
  .review-col:last-child {{ border-right: none; }}
  .review-sub {{
    font-size: 12px;
    font-weight: 700;
    color: #334155;
    margin-bottom: 8px;
    display: flex;
    align-items: center;
    gap: 6px;
  }}
  .dot-blue {{ width: 8px; height: 8px; border-radius: 50%; background: #2563eb; display: inline-block; }}
  .rev-row {{
    display: grid;
    grid-template-columns: 64px 1fr 56px 64px;
    align-items: center;
    gap: 6px;
    margin-bottom: 6px;
    font-variant-numeric: tabular-nums;
  }}
  .rev-row:last-child {{ margin-bottom: 0; }}
  .rev-name {{ font-size: 12px; font-weight: 600; color: #1e293b; }}
  .rev-val {{ text-align: right; font-size: 12px; }}
  .rev-pill {{ text-align: right; }}
  .rev-pill .status-pill {{ font-size: 10px; padding: 1px 6px; }}
  .radar-chips {{ display: flex; flex-wrap: wrap; gap: 5px; margin-bottom: 8px; }}
  .radar-chip {{
    background: #eff6ff;
    border: 1px solid #bfdbfe;
    color: #1e40af;
    font-size: 11px;
    padding: 2px 7px;
    border-radius: 6px;
  }}
  .radar-empty {{ font-size: 11.5px; color: var(--muted); }}
  .radar-meta {{ font-size: 11.3px; color: #475569; line-height: 1.5; margin-top: 4px; }}
  .radar-meta strong {{ color: #0f172a; }}

  /* Web Action Bar (Archive + Copy Prompt) */
  .web-actions {{
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    margin-top: 4px;
  }}
  .archive-select {{
    font-size: 12px;
    padding: 4px 8px;
    border-radius: 7px;
    border: 1px solid #cbd5e1;
    background: #fff;
    color: #1e293b;
    cursor: pointer;
  }}
  .ai-copy-btn {{
    border: 1px solid #2563eb;
    background: #eff6ff;
    color: #1d4ed8;
    font-size: 12px;
    font-weight: 700;
    padding: 4px 11px;
    border-radius: 7px;
    cursor: pointer;
    transition: all 0.15s;
  }}
  .ai-copy-btn:hover {{ background: #2563eb; color: #fff; }}
  body.export-mode .web-actions {{ display: none !important; }}
  @media print {{ .web-actions {{ display: none !important; }} }}

  /* Shared Top Site Navigation */
  .site-nav {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    background: #0f172a;
    color: #e2e8f0;
    padding: 8px 14px;
    border-radius: 12px;
    flex-wrap: wrap;
    gap: 8px;
  }}
  .nav-brand {{ font-weight: 800; font-size: 13.5px; color: #fff; display: flex; align-items: center; gap: 8px; }}
  .nav-dot {{ width: 9px; height: 9px; border-radius: 50%; background: #22c55e; display: inline-block; }}
  .nav-tabs {{ display: flex; gap: 6px; }}
  .nav-tab {{
    color: #cbd5e1;
    text-decoration: none;
    font-size: 12.5px;
    font-weight: 700;
    padding: 5px 13px;
    border-radius: 8px;
    transition: all 0.15s;
  }}
  .nav-tab:hover {{ background: rgba(255,255,255,0.12); color: #fff; }}
  .nav-tab.active {{ background: #2563eb; color: #fff; }}
  .nav-meta {{ font-size: 11.5px; color: #94a3b8; font-variant-numeric: tabular-nums; }}
  body.export-mode .site-nav {{ display: none !important; }}
  @media print {{ .site-nav {{ display: none !important; }} }}

  /* Responsive Mobile Support */
  .tbl-scroll {{ overflow-x: auto; -webkit-overflow-scrolling: touch; width: 100%; max-width: 100%; }}
  html, body {{ max-width: 100%; overflow-x: hidden; }}
  .page > * {{ min-width: 0; max-width: 100%; }}
  .scroll-hint {{ display: none; font-size: 10.5px; color: #64748b; background: #f1f5f9; padding: 2px 8px; border-radius: 999px; }}
  table.val-table thead th:first-child,
  table.val-table tbody td.col-name {{
    position: sticky;
    left: 0;
    z-index: 2;
    background: #fff;
    box-shadow: 2px 0 6px -4px rgba(15, 23, 42, 0.16);
  }}
  table.val-table tbody tr:nth-child(even) td.col-name {{ background: #fcfdff; }}
  table.val-table thead th:first-child {{ background: #f8fafc; z-index: 3; }}

  @media (max-width: 860px) {{
    .cards-grid, .movers-grid, .bottom-grid, .review-grid, .temp-panel {{
      grid-template-columns: 1fr !important;
    }}
    .review-col {{ border-right: none; border-bottom: 1px solid #f1f5f9; }}
    .hero {{ flex-direction: column; align-items: flex-start; gap: 12px; }}
    .hero-right {{ align-items: flex-start; text-align: left; width: 100%; }}
  }}
  @media (max-width: 680px) {{
    body {{ padding: 8px 8px calc(24px + env(safe-area-inset-bottom)); font-size: 12.5px; }}
    .page {{ gap: 10px; }}
    .site-nav {{ position: sticky; top: 6px; z-index: 40; padding: 8px 10px; gap: 6px; box-shadow: 0 4px 14px rgba(15, 23, 42, 0.18); }}
    .nav-brand {{ font-size: 12.5px; width: 100%; justify-content: center; }}
    .nav-tabs {{ width: 100%; display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }}
    .nav-tab {{ text-align: center; padding: 7px 8px; font-size: 12.5px; }}
    .nav-meta {{ width: 100%; font-size: 10.5px; text-align: center; }}

    .hero {{ padding: 13px 12px; border-radius: 12px; }}
    .hero-left {{ flex-direction: column; align-items: flex-start; gap: 10px; width: 100%; min-width: 0; }}
    .logo-badge {{ width: 44px; height: 44px; }}
    .logo-badge span:first-child {{ font-size: 13px; }}
    .logo-badge span:last-child {{ font-size: 8px; }}
    .hero-title {{ font-size: 18px; }}
    .hero-sub {{ font-size: 11.8px; line-height: 1.45; }}
    .hero-pills {{ gap: 5px; }}
    .hero-pill {{ font-size: 10.5px; max-width: 100%; word-break: break-word; }}
    .web-actions {{ width: 100%; }}
    .archive-select {{ flex: 1 1 100%; padding: 8px 10px; font-size: 12.5px; }}
    .ai-copy-btn {{ width: 100%; padding: 9px 12px; font-size: 12px; text-align: center; }}

    .cards-grid {{ gap: 8px; }}
    .summary-card {{ padding: 10px 12px; }}
    .temp-left {{ padding: 10px 12px; }}
    .temp-mid {{ padding: 11px 12px; }}
    .dist-legend {{ gap: 8px 12px; font-size: 11px; }}
    .temp-right {{ padding: 10px 12px; border-left: none; border-top: 1px solid #fde68a; }}
    .temp-right-val {{ font-size: 23px; }}

    .review-head {{ padding: 9px 11px; }}
    .review-title {{ font-size: 12.8px; }}
    .review-kpi {{ flex-wrap: wrap; gap: 6px 12px; font-size: 11.2px; }}
    .review-col {{ padding: 10px 11px; }}
    .rev-row {{ grid-template-columns: 56px 1fr 50px 54px; gap: 5px; }}
    .rev-name {{ font-size: 11.3px; }}
    .rev-val {{ font-size: 11.2px; }}
    .radar-chip {{ font-size: 10.2px; padding: 2px 6px; }}

    .mover-card {{ padding: 11px 12px; }}
    .mover-row {{ grid-template-columns: 58px 1fr 50px 58px; gap: 5px; }}
    .mover-name {{ font-size: 11.2px; }}
    .mover-val {{ font-size: 11px; }}
    .mover-now {{ font-size: 10.2px; }}

    .controls {{ padding: 8px 10px; gap: 7px; }}
    .ctrl-label {{ width: 100%; font-size: 11px; }}
    .ctrl-btn {{ font-size: 11.2px; padding: 5px 9px; }}

    .sec-header {{ padding: 9px 11px; flex-wrap: wrap; gap: 6px; }}
    .sec-title-wrap {{ flex-wrap: wrap; gap: 5px 7px; min-width: 0; }}
    .sec-title {{ font-size: 13px; }}
    .sec-sub {{ font-size: 10.8px; width: 100%; }}
    .scroll-hint {{ display: inline-block; }}

    table.val-table {{ font-size: 11.5px; }}
    table.val-table td.col-name {{ min-width: 96px; padding-left: 10px; }}
    table.val-table thead th:first-child {{ padding-left: 10px; }}
    table.val-table td.col-gauge {{ width: 215px; }}
    .gauge-track {{ width: 96px; }}

    .info-box {{ padding: 11px 12px; overflow-x: auto; }}
    .legend-row {{ font-size: 11.2px; grid-template-columns: 68px 1fr; gap: 7px; }}
    table.bench-table {{ font-size: 11.2px; }}
    .footer {{ flex-direction: column; align-items: flex-start; gap: 4px; padding: 9px 11px; font-size: 10.5px; }}
  }}
</style>
</head>
<body>
<div class="page">

  <!-- Unified Site Nav -->
  <nav class="site-nav">
    <div class="nav-brand"><span class="nav-dot"></span>A股复盘监控台 · Antigravity-SIMI</div>
    <div class="nav-tabs">
      <a href="{'../index.html' if is_archive_page else 'index.html'}" class="nav-tab active">行业估值周报</a>
      <a href="{'../stocks.html' if is_archive_page else 'stocks.html'}" class="nav-tab">自选个股日报</a>
    </div>
    <div class="nav-meta">数据截面 {data_date} · 北京时间 {data['generated_at']}</div>
  </nav>

  <!-- Header -->
  <div class="hero">
    <div class="hero-left">
      <div class="logo-badge">
        <span>A股</span>
        <span>WEEKLY</span>
      </div>
      <div>
        <div class="hero-title-row">
          <h1 class="hero-title">A股行业与指数估值温度表</h1>
          <span class="hero-tag">每周开源版</span>
        </div>
        <div class="hero-sub">申万31个一级行业近10年估值百分位 · 流通市值历史权重演化 · 宽基与红利策略全景</div>
        <div class="hero-pills">
          <span class="hero-pill">申万行业截面：{data_date}{dj_suffix}</span>
          <span class="hero-pill">历史跨度：{data['sw_meta']['history_start']} ~ {data_date} ({data['sw_meta']['total_snapshots']}期)</span>
          <span class="hero-pill">零付费 API：申万宏源研究(AKShare) + 雪球蛋卷公开接口</span>
        </div>
      </div>
    </div>
    <div class="hero-right">
      <div class="week-pill">{dt_obj.year}年 第{week_num}周 · 周五复盘</div>
      <div class="update-time">北京时间 {data['generated_at']}</div>
      <div class="web-actions">
        {f'''<select class="archive-select" onchange="if(this.value) window.location.href=this.value" title="切换历史周报">
          {"".join(
            f'<option value="{("../index.html" if is_archive_page else "index.html") if i == 0 else (f"{d}.html" if is_archive_page else f"archive/{d}.html")}" {"selected" if d == data_date else ""}>{"最新：" if i == 0 else "归档："}{d}</option>'
            for i, d in enumerate(archive_dates or [data_date])
          )}
        </select>''' if archive_dates and len(archive_dates) > 0 else ''}
        <button class="ai-copy-btn" onclick="copyAiPrompt(this)">一键复制本周复盘 Prompt (给 Gemini/WorkBuddy)</button>
      </div>
    </div>
  </div>

  <!-- 4 Summary Cards -->
  <div class="cards-grid">
    <div class="summary-card c-blue">
      <div class="sc-head">
        <span class="sc-title">PE估值 · 成长/消费行业</span>
        <span class="sc-count">{len(sw_pe)} 行业</span>
      </div>
      <div class="sc-desc">适用盈利驱动型行业（电子、医药、食品、军工等）；当前低估/偏低 <strong>{cheap_cnt(sw_pe)}</strong> 个。</div>
    </div>
    <div class="summary-card c-purple">
      <div class="sc-head">
        <span class="sc-title">PB估值 · 金融/周期行业</span>
        <span class="sc-count">{len(sw_pb)} 行业</span>
      </div>
      <div class="sc-desc">适用重资产强周期行业（银行、非银、地产、煤炭等）；当前低估/偏低 <strong>{cheap_cnt(sw_pb)}</strong> 个。</div>
    </div>
    <div class="summary-card c-gold">
      <div class="sc-head">
        <span class="sc-title">宽基与核心大盘指数</span>
        <span class="sc-count">{len(broad)} 指数</span>
      </div>
      <div class="sc-desc">覆盖沪深300、中证500、创业板、科创50及港美股；低估/偏低 <strong>{cheap_cnt(broad)}</strong> 个。</div>
    </div>
    <div class="summary-card c-teal">
      <div class="sc-head">
        <span class="sc-title">红利与高股息策略</span>
        <span class="sc-count">{len(strategy)} 指数</span>
      </div>
      <div class="sc-desc">覆盖中证红利、红利低波、消费红利、基本面50等策略；平均股息率 <strong>{avg_strategy_dy:.2f}%</strong>。</div>
    </div>
  </div>

  <!-- Full-Market Temperature Distribution Bar -->
  <div class="temp-panel">
    <div class="temp-left">
      <div class="temp-left-title">全A 31行业估值分布</div>
      <div class="temp-left-sub">按近10年主指标百分位</div>
    </div>
    <div class="temp-mid">
      <div class="dist-bar">
        {f'<div class="dist-seg dist-low" style="width:{pct_low:.1f}%">{dist["low"]}</div>' if dist["low"] else ''}
        {f'<div class="dist-seg dist-mid-low" style="width:{pct_ml:.1f}%">{dist["mid_low"]}</div>' if dist["mid_low"] else ''}
        {f'<div class="dist-seg dist-mid-high" style="width:{pct_mh:.1f}%">{dist["mid_high"]}</div>' if dist["mid_high"] else ''}
        {f'<div class="dist-seg dist-high" style="width:{pct_high:.1f}%">{dist["high"]}</div>' if dist["high"] else ''}
      </div>
      <div class="dist-legend">
        <span><i class="dot" style="background:#16a34a"></i>低估 (&lt;20%): <strong>{dist['low']}</strong></span>
        <span><i class="dot" style="background:#4ade80"></i>合理偏低 (20-40%): <strong>{dist['mid_low']}</strong></span>
        <span><i class="dot" style="background:#d97706"></i>合理偏高 (40-80%): <strong>{dist['mid_high']}</strong></span>
        <span><i class="dot" style="background:#dc2626"></i>高估 (≥80%): <strong>{dist['high']}</strong></span>
      </div>
    </div>
    <div class="temp-right">
      <div class="temp-right-label">31行业估值中位百分位</div>
      <div class="temp-right-val">{ms['median_pct']:.1f}%</div>
      {status_pill_html(ms['status_label'], ms['status_key'])}
    </div>
  </div>

  <!-- Friday Weekly Review Deck -->
  {render_friday_review_deck(data)}

  <!-- Interactive Controls (auto-hidden in PNG export) -->
  <div class="controls">
    <div class="ctrl-group">
      <span class="ctrl-label">筛选状态：</span>
      <button class="ctrl-btn active" onclick="filterStatus('all', this)">全部</button>
      <button class="ctrl-btn" onclick="filterStatus('low', this)">仅看低估</button>
      <button class="ctrl-btn" onclick="filterStatus('cheap', this)">低估 + 合理偏低</button>
      <button class="ctrl-btn" onclick="filterStatus('high', this)">仅看高估</button>
    </div>
    <div class="ctrl-group">
      <span class="ctrl-label">行业排序：</span>
      <button class="ctrl-btn active" onclick="sortTables('pct', 'asc', this)">百分位从低到高</button>
      <button class="ctrl-btn" onclick="sortTables('chg', 'desc', this)">本周涨幅从高到低</button>
      <button class="ctrl-btn" onclick="sortTables('weight', 'desc', this)">当前权重从高到低</button>
      <button class="ctrl-btn" onclick="sortTables('dy', 'desc', this)">股息率从高到低</button>
      <button class="ctrl-btn" onclick="sortTables('wdiff', 'desc', this)">10年权重扩张</button>
    </div>
  </div>

  <!-- Section 1: Shenwan PE Industries -->
  <div class="section-card">
    <div class="sec-header h-blue">
      <div class="sec-title-wrap">
        <span class="sec-icon ic-blue">PE</span>
        <span class="sec-title">申万一级行业 · PE估值法</span>
        <span class="sec-sub">成长 / 消费 / 科技制造 · 含流通市值历史权重变化</span>
      </div>
      <span class="sec-badge">共 {len(sw_pe)} 个行业</span>
    </div>
    <div class="tbl-scroll"><table class="val-table sortable-table">
      <thead>
        <tr>
          <th>行业名称</th>
          <th>估值法</th>
          <th>当前PE / 历史百分位</th>
          <th>估值状态</th>
          <th>PE (分位)</th>
          <th>PB (分位)</th>
          <th>股息率</th>
          <th>当前权重 / 历史对比</th>
          <th>成交占比 / 周涨跌</th>
        </tr>
      </thead>
      <tbody>
        {render_sw_rows(sw_pe)}
      </tbody>
    </table></div>
  </div>

  <!-- Section 2: Shenwan PB Industries -->
  <div class="section-card">
    <div class="sec-header h-purple">
      <div class="sec-title-wrap">
        <span class="sec-icon ic-purple">PB</span>
        <span class="sec-title">申万一级行业 · PB估值法</span>
        <span class="sec-sub">金融 / 地产 / 周期 / 重资产 · 含流通市值历史权重变化</span>
      </div>
      <span class="sec-badge">共 {len(sw_pb)} 个行业</span>
    </div>
    <div class="tbl-scroll"><table class="val-table sortable-table">
      <thead>
        <tr>
          <th>行业名称</th>
          <th>估值法</th>
          <th>当前PB / 历史百分位</th>
          <th>估值状态</th>
          <th>PE (分位)</th>
          <th>PB (分位)</th>
          <th>股息率</th>
          <th>当前权重 / 历史对比</th>
          <th>成交占比 / 周涨跌</th>
        </tr>
      </thead>
      <tbody>
        {render_sw_rows(sw_pb)}
      </tbody>
    </table></div>
  </div>

  <!-- Historical Weight Top Movers -->
  {render_weight_movers(data['sw_all'])}

  <!-- Section 3: Broad Market Indices -->
  <div class="section-card">
    <div class="sec-header h-gold">
      <div class="sec-title-wrap">
        <span class="sec-icon ic-gold">宽</span>
        <span class="sec-title">核心宽基指数估值</span>
        <span class="sec-sub">A股大中小盘 + 港股 + 海外核心宽基</span>
      </div>
      <span class="sec-badge">共 {len(broad)} 个指数</span>
    </div>
    <div class="tbl-scroll"><table class="val-table">
      <thead>
        <tr>
          <th>指数名称</th>
          <th>估值法</th>
          <th>当前值 / 历史百分位</th>
          <th>估值状态</th>
          <th>PE (分位)</th>
          <th>PB (分位)</th>
          <th>股息率</th>
          <th>ROE</th>
          <th>盈利收益率</th>
        </tr>
      </thead>
      <tbody>
        {render_index_rows(broad)}
      </tbody>
    </table></div>
  </div>

  <!-- Section 4: Dividend & Strategy Indices -->
  <div class="section-card">
    <div class="sec-header h-teal">
      <div class="sec-title-wrap">
        <span class="sec-icon ic-teal">红</span>
        <span class="sec-title">红利与策略指数估值</span>
        <span class="sec-sub">高股息 / 红利低波 / 价值 / 基本面因子</span>
      </div>
      <span class="sec-badge">共 {len(strategy)} 个指数</span>
    </div>
    <div class="tbl-scroll"><table class="val-table">
      <thead>
        <tr>
          <th>指数名称</th>
          <th>估值法</th>
          <th>当前值 / 历史百分位</th>
          <th>估值状态</th>
          <th>PE (分位)</th>
          <th>PB (分位)</th>
          <th>股息率</th>
          <th>ROE</th>
          <th>盈利收益率</th>
        </tr>
      </thead>
      <tbody>
        {render_index_rows(strategy)}
      </tbody>
    </table></div>
  </div>

  <!-- Bottom Legend & Benchmark -->
  <div class="bottom-grid">
    <div class="info-box">
      <div class="info-title">估值状态与权重口径说明</div>
      <div class="legend-row">{status_pill_html('低估', 'low')}<span>历史百分位 &lt; 20%，处于近10年底部区间，安全边际高</span></div>
      <div class="legend-row">{status_pill_html('合理偏低', 'mid_low')}<span>历史百分位 20% ~ 40%，具备较好配置性价比</span></div>
      <div class="legend-row">{status_pill_html('合理偏高', 'mid_high')}<span>历史百分位 40% ~ 80%，估值适中偏暖，注意节奏</span></div>
      <div class="legend-row">{status_pill_html('高估', 'high')}<span>历史百分位 ≥ 80%，情绪过热，谨防均值回归风险</span></div>
      <div class="legend-note">
        <strong>行业权重口径：</strong>各申万一级行业当前流通市值占31个一级行业总流通市值之比；“▲/▼”为当前权重相对近10年历史均值的变化百分点（2021年底新拆分行业按近5年均值计算）。
      </div>
    </div>
    <div class="info-box">
      <div class="info-title">核心大盘基准参考</div>
      <table class="bench-table">
        <thead>
          <tr><th>基准指数</th><th>估值分位</th><th>状态</th><th>核心指标</th></tr>
        </thead>
        <tbody>
          {''.join(bench_rows_html)}
        </tbody>
      </table>
    </div>
  </div>

  <!-- Footer -->
  <div class="footer">
    <div><strong>A股行业与指数估值周报</strong> · 100% 免费开源自动化方案（Python + AKShare）</div>
    <div>数据来源：申万宏源研究 · 雪球蛋卷公开估值接口 · 数据仅供参考，不构成投资建议</div>
  </div>

</div>

<textarea id="aiPromptStore" style="position:fixed;left:-9999px;top:-9999px;">{html.escape(build_ai_prompt_text(data))}</textarea>
<script>
  if (window.location.search.includes('export=1')) {{
    document.body.classList.add('export-mode');
  }}

  function copyAiPrompt(btn) {{
    const txt = document.getElementById('aiPromptStore').value;
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(txt).then(() => {{
        const old = btn.textContent;
        btn.textContent = '已复制！直接粘贴到 Gemini / WorkBuddy 即可';
        setTimeout(() => btn.textContent = old, 2600);
      }});
    }} else {{
      const ta = document.getElementById('aiPromptStore');
      ta.select();
      document.execCommand('copy');
      const old = btn.textContent;
      btn.textContent = '已复制！直接粘贴到 Gemini / WorkBuddy 即可';
      setTimeout(() => btn.textContent = old, 2600);
    }}
  }}

  function filterStatus(mode, btn) {{
    document.querySelectorAll('.controls .ctrl-group:first-child .ctrl-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    document.querySelectorAll('tr.data-row').forEach(tr => {{
      const st = tr.dataset.status;
      let show = true;
      if (mode === 'low') show = (st === 'low');
      else if (mode === 'cheap') show = (st === 'low' || st === 'mid_low');
      else if (mode === 'high') show = (st === 'high');
      tr.style.display = show ? '' : 'none';
    }});
  }}

  function sortTables(key, dir, btn) {{
    document.querySelectorAll('.controls .ctrl-group:last-child .ctrl-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    document.querySelectorAll('table.sortable-table tbody').forEach(tbody => {{
      const rows = Array.from(tbody.querySelectorAll('tr.data-row'));
      rows.sort((a, b) => {{
        const va = parseFloat(a.dataset[key] || 0);
        const vb = parseFloat(b.dataset[key] || 0);
        return dir === 'asc' ? va - vb : vb - va;
      }});
      rows.forEach(r => tbody.appendChild(r));
    }});
  }}
</script>
</body>
</html>
"""


def export_excel_and_csv(data: dict, date_str: str) -> tuple[str, str]:
    """导出多 Sheet 精美 Excel 工作簿 + 平面 CSV"""
    sw_df = pd.DataFrame(data["sw_all"])
    sw_export = pd.DataFrame({
        "行业代码": sw_df["code"],
        "行业名称": sw_df["name"],
        "估值方法": sw_df["method"],
        "主指标当前值": sw_df["primary_value"],
        "主指标历史百分位(%)": sw_df["primary_pct"],
        "估值状态": sw_df["status_label"],
        "PE(TTM)": sw_df["pe"],
        "PE历史百分位(%)": sw_df["pe_pct"],
        "PB": sw_df["pb"],
        "PB历史百分位(%)": sw_df["pb_pct"],
        "股息率(%)": sw_df["dy"],
        "当前市值权重(%)": sw_df["weight_now"],
        "10年平均权重(%)": sw_df["weight_avg_10y"],
        "较10年均权变化(%)": sw_df["weight_diff_10y"],
        "1年前权重(%)": sw_df["weight_1y"],
        "3年前权重(%)": sw_df["weight_3y"],
        "5年前权重(%)": sw_df["weight_5y"],
        "成交额占比(%)": sw_df["turnover_share"],
        "周涨跌幅(%)": sw_df["chg_pct"],
        "流通市值(亿元)": sw_df["float_mcap_yi"],
        "历史样本数": sw_df["sample_count"],
    })

    csv_path = os.path.join(OUTPUT_DIR, f"weekly_valuation_{date_str}.csv")
    sw_export.to_csv(csv_path, index=False, encoding="utf-8-sig")

    # 历史权重宽表（行=行业，列=近10年各年末+最新截面）
    hist_df = pd.read_csv(SW_HISTORY_CSV, dtype={"指数代码": str})
    hist_df["年份"] = hist_df["发布日期"].str.slice(0, 4)
    # 每年取最后一个可用日期
    year_last_dates = hist_df.groupby("年份")["发布日期"].max().tolist()
    pivot_w = (
        hist_df[hist_df["发布日期"].isin(year_last_dates)]
        .pivot_table(index=["指数代码", "指数名称"], columns="发布日期", values="市值权重")
        .round(2)
        .reset_index()
    )

    # 宽基 + 策略指数表
    idx_all = (
        data["sections"]["broad_indices"]
        + data["sections"]["strategy_indices"]
        + data["sections"]["theme_indices"]
    )
    cat_cn = {"broad": "宽基指数", "strategy": "红利/策略", "theme": "行业/主题"}
    idx_df = pd.DataFrame([
        {
            "类别": cat_cn.get(r["category"], r["category"]),
            "指数代码": r["code"],
            "指数名称": r["name"],
            "估值方法": r["method"],
            "主指标当前值": r["primary_value"],
            "历史百分位(%)": r["primary_pct"],
            "估值状态": r["status_label"],
            "PE": r["pe"],
            "PE百分位(%)": r["pe_pct"],
            "PB": r["pb"],
            "PB百分位(%)": r["pb_pct"],
            "股息率(%)": r["dy"],
            "ROE(%)": r["roe"],
            "盈利收益率(%)": r["ey"],
        }
        for r in idx_all
    ])

    xlsx_path = os.path.join(OUTPUT_DIR, f"weekly_valuation_{date_str}.xlsx")
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        sw_export.to_excel(writer, sheet_name="申万31行业估值与权重", index=False)
        pivot_w.to_excel(writer, sheet_name="行业近10年历史权重(%)", index=False)
        idx_df.to_excel(writer, sheet_name="宽基与策略指数估值", index=False)

        # 美化样式
        header_fill = PatternFill("solid", fgColor="1E293B")
        header_font = Font(name="PingFang SC", size=10, bold=True, color="FFFFFF")
        body_font = Font(name="PingFang SC", size=10, color="1E293B")
        thin = Side(style="thin", color="E2E8F0")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)

        status_fills = {
            "低估": PatternFill("solid", fgColor="DCFCE7"),
            "合理偏低": PatternFill("solid", fgColor="ECFDF5"),
            "合理偏高": PatternFill("solid", fgColor="FEF3C7"),
            "高估": PatternFill("solid", fgColor="FEE2E2"),
        }

        for sheet_name in writer.sheets:
            ws = writer.sheets[sheet_name]
            ws.freeze_panes = "C2"
            for col_idx in range(1, ws.max_column + 1):
                cell = ws.cell(row=1, column=col_idx)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.border = border

            for row_idx in range(2, ws.max_row + 1):
                for col_idx in range(1, ws.max_column + 1):
                    c = ws.cell(row=row_idx, column=col_idx)
                    c.font = body_font
                    c.border = border
                    if col_idx <= 2:
                        c.alignment = Alignment(horizontal="left", vertical="center")
                    else:
                        c.alignment = Alignment(horizontal="right", vertical="center")
                    if str(c.value) in status_fills:
                        c.fill = status_fills[str(c.value)]
                        c.alignment = Alignment(horizontal="center", vertical="center")

            for col_idx in range(1, ws.max_column + 1):
                col_letter = get_column_letter(col_idx)
                max_len = max(len(str(ws.cell(row=r, column=col_idx).value or "")) for r in range(1, ws.max_row + 1))
                ws.column_dimensions[col_letter].width = min(24, max(10, max_len * 1.5 + 3))

    return xlsx_path, csv_path


def render_png(html_path: str, png_path: str) -> bool:
    """使用本机 Google Chrome 无头模式渲染高清长图 PNG"""
    chrome_bin = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if not os.path.exists(chrome_bin):
        print("未找到 Google Chrome，跳过 PNG 长图生成")
        return False

    # 1. 先计算页面实际高度
    url = f"file://{html_path}?export=1"
    # 使用足够大的高度后自动裁剪底部空白，或先用 --dump-dom? 更简单：用 PIL 裁剪纯色底边！
    cmd = [
        chrome_bin,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--force-device-scale-factor=2",
        "--window-size=1180,7200",
        f"--screenshot={png_path}",
        url,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if res.returncode != 0 or not os.path.exists(png_path):
        print("Chrome 截图失败:", res.stderr)
        return False

    # 使用 PIL 精确裁剪底部多余的纯背景空白
    try:
        from PIL import Image
        import numpy as np

        im = Image.open(png_path).convert("RGB")
        arr = np.array(im)
        # 背景色为 #f3f5f9 = (243, 245, 249)
        bg = arr[-1, 0]
        diff = np.abs(arr.astype(int) - bg.astype(int)).sum(axis=2)
        non_bg_rows = np.where(diff.max(axis=1) > 8)[0]
        if len(non_bg_rows) > 0:
            last_row = min(im.height, int(non_bg_rows[-1]) + 48)
            im = im.crop((0, 0, im.width, last_row))
            im.save(png_path, optimize=True)
            print(f"PNG 长图已生成并裁剪完成: {png_path} ({im.width}x{im.height})")
    except Exception as e:
        print(f"PNG 已生成（未裁剪）: {png_path} ({e})")
    return True


def run_generate():
    with open(PROCESSED_JSON, "r", encoding="utf-8") as f:
        data = json.load(f)

    date_str = data["data_date"]

    # 收集已有归档日期并加入当前日期（倒序排列，最新在最前）
    existing_archives = [
        fn[:-5] for fn in os.listdir(ARCHIVE_DIR)
        if fn.endswith(".html") and len(fn) == 15
    ]
    archive_dates = sorted(set(existing_archives + [date_str]), reverse=True)

    html_content = build_html(data, archive_dates=archive_dates, is_archive_page=False)
    archive_html_content = build_html(data, archive_dates=archive_dates, is_archive_page=True)

    # 1. 输出到 output/ 目录（本地归档）
    html_path = os.path.join(OUTPUT_DIR, f"weekly_valuation_{date_str}.html")
    latest_html = os.path.join(OUTPUT_DIR, "latest.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    shutil.copy2(html_path, latest_html)
    print(f"HTML 报告已生成: {html_path}")

    # 2. 输出到 docs/ 目录（GitHub Pages 免费网站根目录 + 历史归档）
    docs_index = os.path.join(DOCS_DIR, "index.html")
    docs_archive = os.path.join(ARCHIVE_DIR, f"{date_str}.html")
    with open(docs_index, "w", encoding="utf-8") as f:
        f.write(html_content)
    with open(docs_archive, "w", encoding="utf-8") as f:
        f.write(archive_html_content)
    with open(os.path.join(DOCS_DIR, ".nojekyll"), "w", encoding="utf-8") as f:
        f.write("")

    # 同步保存一份可直接给 WorkBuddy / Gemini 使用的 Markdown 复盘底稿
    md_prompt_path = os.path.join(OUTPUT_DIR, f"weekly_prompt_{date_str}.md")
    latest_md_prompt = os.path.join(OUTPUT_DIR, "latest_prompt.md")
    prompt_text = build_ai_prompt_text(data)
    with open(md_prompt_path, "w", encoding="utf-8") as f:
        f.write(prompt_text)
    shutil.copy2(md_prompt_path, latest_md_prompt)
    print(f"网站首页已更新: {docs_index} (归档共 {len(archive_dates)} 期)")
    print(f"AI 复盘底稿已生成: {md_prompt_path}")

    xlsx_path, csv_path = export_excel_and_csv(data, date_str)
    print(f"Excel 表格已生成: {xlsx_path}")
    print(f"CSV 表格已生成: {csv_path}")

    png_path = os.path.join(OUTPUT_DIR, f"weekly_valuation_{date_str}.png")
    latest_png = os.path.join(OUTPUT_DIR, "latest.png")
    if render_png(html_path, png_path):
        shutil.copy2(png_path, latest_png)

    return html_path, png_path, xlsx_path, csv_path


if __name__ == "__main__":
    run_generate()
