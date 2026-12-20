#!/usr/bin/env python3
"""
A股 & 港股自选个股每日跟踪看板 - HTML / Markdown Prompt 生成模块
输出：
- docs/stocks.html （含「全部自选股全景对比总表」+ 切换卡片 + 单股深度面板，零外部 CDN 依赖）
- output/stocks_latest_prompt.md （可直接粘贴到免费 Gemini 网页版 / WorkBuddy 的全部自选股复盘底稿）
- output/stocks_daily_YYYY-MM-DD.png （本地有 Chrome 时导出首页总览与首只个股截图）
"""

import os
import json
import html
import shutil
import subprocess

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DOCS_DIR = os.path.join(BASE_DIR, "docs")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")

IN_JSON = os.path.join(DATA_DIR, "stocks_daily_data.json")
OUT_HTML = os.path.join(DOCS_DIR, "stocks.html")
OUT_PROMPT = os.path.join(OUTPUT_DIR, "stocks_latest_prompt.md")

os.makedirs(DOCS_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)


def fmt(v, suffix="", digits=2, default="—"):
    if v is None:
        return default
    try:
        return f"{float(v):.{digits}f}{suffix}"
    except Exception:
        return default


def fmt_signed(v, suffix="%", digits=2, default="—"):
    if v is None:
        return default
    try:
        fv = float(v)
        sign = "+" if fv > 0 else ""
        return f"{sign}{fv:.{digits}f}{suffix}"
    except Exception:
        return default


def fmt_wan(v):
    if v is None:
        return "—"
    fv = float(v)
    if abs(fv) >= 10000:
        return f"{'+' if fv > 0 else ''}{fv / 10000:.2f}亿"
    return f"{'+' if fv > 0 else ''}{fv:.0f}万"


def status_pill(label: str, key: str) -> str:
    return f'<span class="status-pill status-{html.escape(key)}">{html.escape(label)}</span>'


def market_badge(s: dict) -> str:
    if s.get("market") == "hk":
        return '<span class="mkt-badge mkt-hk">港股</span>'
    if s.get("quote", {}).get("ah_info"):
        return '<span class="mkt-badge mkt-ah">A+H</span>'
    return '<span class="mkt-badge mkt-a">A股</span>'


def gauge_bar_html(val_str: str, pct) -> str:
    pos = 50.0 if pct is None else max(1.5, min(98.5, float(pct)))
    pct_str = "—" if pct is None else f"{float(pct):.1f}%"
    return f"""
    <div class="gauge-wrap">
      <span class="gauge-val">{val_str}</span>
      <div class="gauge-track">
        <div class="seg seg-1"></div>
        <div class="seg seg-2"></div>
        <div class="seg seg-3"></div>
        <div class="seg seg-4"></div>
        <div class="gauge-needle" style="left:{pos:.1f}%"></div>
      </div>
      <span class="gauge-pct">{pct_str}</span>
    </div>"""


def build_stock_prompt(s: dict, data_date: str) -> str:
    q, t, c, ff, v, cons, fin, sc = (
        s["quote"], s["tech"], s["chip"], s["fund_flow"],
        s["valuation"], s["consensus"], s["financials"], s["score"],
    )
    sw = s.get("sw_industry") or {}
    mkt_cn = "港股" if s["market"] == "hk" else "A股"
    cs = q["currency"]

    lines = [
        f"请作为我的{mkt_cn}投研分析师，基于以下真实收盘数据（数据日期：{q['quote_date']}），对【{q['name']}（{q['code']} · {mkt_cn}）】做一份深度每日复盘：",
        "",
        "【一、行情与区间表现】",
        f"- 收盘价：{cs}{q['price']}（当日 {fmt_signed(q['change_pct'])}），换手 {fmt(q['turnover_pct'], '%')}，成交额 {fmt(q.get('amount_yi'))}{q.get('unit_yi','亿')}，量比 {fmt(q['vol_ratio'])}",
        f"- 阶段涨跌：5日 {fmt_signed(t['ret_5d_pct'])} | 20日 {fmt_signed(t['ret_20d_pct'])} | 60日 {fmt_signed(t['ret_60d_pct'])} | 年内 {fmt_signed(t['ret_ytd_pct'])} | 52周区间位置 {t['pos_52w_pct']}%（{t['low_52w']}~{t['high_52w']}）",
        f"- 市值与股息：总市值 {q['total_mcap_yi']:.1f}{q.get('unit_yi','亿')}，流通市值 {q['float_mcap_yi']:.1f}{q.get('unit_yi','亿')}，股息率(TTM) {fmt(q['dividend_yield_pct'], '%')}",
    ]
    if q.get("ah_info"):
        ah = q["ah_info"]
        lines.append(f"- A/H对比：港股 {ah['hk_code']} 报 {ah['hk_price_hkd']} HKD（折 {ah['hk_price_cny']}元，PE {ah['hk_pe_ttm']}），A/H溢价 {ah['ah_premium_pct']:+.2f}%")

    lines.extend([
        "",
        "【二、估值与所属行业联动】",
        f"- PE-TTM：{fmt(q['pe_ttm'])}（近5年分位 {fmt(v['pe'].get('pct'), '%')}，中位 {fmt(v['pe'].get('p50'))}）",
        f"- PB：{fmt(q['pb'])}（近5年分位 {fmt(v['pb'].get('pct'), '%')}，中位 {fmt(v['pb'].get('p50'))}）",
    ])
    if sw:
        lines.append(f"- 联动申万一级行业：{sw.get('name')}（主估值分位 {sw.get('primary_pct')}% · {sw.get('status_label')}，周涨跌 {fmt_signed(sw.get('chg_pct'))}）")
    if cons.get("available"):
        cstr = " | ".join(f"{x['year']}E EPS {x['eps_avg']} (前向PE {x['forward_pe']})" for x in cons["summary"])
        lines.append(f"- 机构一致预期：{cstr} | 2Y CAGR {fmt(cons.get('eps_2y_cagr_pct'), '%')} | PEG {fmt(cons.get('peg'))}")

    lines.extend([
        "",
        "【三、技术面、筹码与主力资金】",
        f"- 均线状态：{t['ma_align']}（MA5={t['ma5']}, MA20={t['ma20']}, MA60={t['ma60']}, MA250={t['ma250']}，偏离MA20 {fmt_signed(t['bias_ma20'])}）",
        f"- 指标：MACD {t['macd_signal']}，RSI14={t['rsi14']}，KDJ=({t['kdj_k']}/{t['kdj_d']}/{t['kdj_j']})",
        f"- 筹码估算：获利盘 {c.get('profit_ratio_pct')}%，平均成本 {cs}{c.get('avg_cost')}，90%成本区间 {c.get('range_90')}",
    ])
    if ff.get("available"):
        st = ff.get("streak_days", 0)
        st_txt = f"连续{abs(st)}日净{'流入' if st > 0 else '流出'}" if st != 0 else "持平"
        lines.append(f"- 主力资金（腾讯口径）：今日 {fmt_wan(ff['today_main_wan'])}，近5日 {fmt_wan(ff['sum_5d_wan'])}，近20日 {fmt_wan(ff['sum_20d_wan'])}（{st_txt}）")

    if fin.get("available") and fin.get("periods"):
        lp = fin["periods"][0]
        lines.extend([
            "",
            "【四、最新财报与公告/动态】",
            f"- {lp['label']}：营收 {fmt(lp.get('rev_yi'), '亿', 1)}({fmt_signed(lp.get('rev_yoy'))}) | 归母净利 {fmt(lp.get('np_yi'), '亿', 2)}({fmt_signed(lp.get('np_yoy'))}) | ROE {fmt(lp.get('roe'), '%')} | 毛利率 {fmt(lp.get('gross_margin'), '%')} | 负债率 {fmt(lp.get('debt_ratio'), '%')}",
        ])
    for a in s.get("announcements", [])[:4]:
        lines.append(f"- 动态({a['date']})：{a['title']}")

    lines.extend([
        "",
        f"- 本站规则评分：{sc['total']}/100（{sc['verdict']}）",
        "",
        "请给出简洁、犀利、可跟踪的 4 段式分析（仅作投研框架推演，非投资建议）：",
        "1. 当下定价核心矛盾；2. 估值与筹码性价比；3. 关键价位与量价触发信号；4. 未来1-3个月3个核心催化或风险。",
    ])
    return "\n".join(lines)


def render_overview_table(stocks: list[dict]) -> str:
    sorted_s = sorted(stocks, key=lambda x: x["score"]["total"], reverse=True)
    rows = []
    for s in sorted_s:
        sid = s["id"]
        q, t, v, ff, sc = s["quote"], s["tech"], s["valuation"], s["fund_flow"], s["score"]
        cs = q["currency"]
        chg_c = "delta-up" if (q["change_pct"] or 0) > 0 else ("delta-down" if (q["change_pct"] or 0) < 0 else "")
        r5_c = "delta-up" if (t["ret_5d_pct"] or 0) > 0 else ("delta-down" if (t["ret_5d_pct"] or 0) < 0 else "")
        r20_c = "delta-up" if (t["ret_20d_pct"] or 0) > 0 else ("delta-down" if (t["ret_20d_pct"] or 0) < 0 else "")
        ytd_c = "delta-up" if (t["ret_ytd_pct"] or 0) > 0 else ("delta-down" if (t["ret_ytd_pct"] or 0) < 0 else "")
        ah_str = f"{q['ah_info']['ah_premium_pct']:+.1f}%" if q.get("ah_info") else "—"
        ff5_str = fmt_wan(ff.get("sum_5d_wan")) if ff.get("available") else "—"
        ff5_c = "delta-up" if (ff.get("available") and (ff.get("sum_5d_wan") or 0) > 0) else ("delta-down" if (ff.get("available") and (ff.get("sum_5d_wan") or 0) < 0) else "")
        sw = s.get("sw_industry")
        sw_str = f"{sw['name']} ({sw['primary_pct']:.0f}%)" if sw and sw.get("primary_pct") is not None else "—"
        rows.append(f"""
        <tr class="ov-row" onclick="selectStockById('{sid}', true)">
          <td class="td-left">
            <div class="ov-name">{html.escape(q['name'])} {market_badge(s)}</div>
            <div class="sub-tiny">{html.escape(q['symbol'].upper())} · 联动 {html.escape(sw_str)}</div>
          </td>
          <td><strong>{cs}{q['price']:.2f}</strong><div class="sub-tiny {chg_c}">{fmt_signed(q['change_pct'])}</div></td>
          <td class="{r5_c}">{fmt_signed(t['ret_5d_pct'], '%', 1)}</td>
          <td class="{r20_c}">{fmt_signed(t['ret_20d_pct'], '%', 1)}</td>
          <td class="{ytd_c}">{fmt_signed(t['ret_ytd_pct'], '%', 1)}</td>
          <td><strong>{fmt(q['pe_ttm'], '', 1)}</strong><div class="sub-tiny">{status_pill(v['pe']['status_label'], v['pe']['status_key'])} {fmt(v['pe'].get('pct'), '%', 0)}</div></td>
          <td><strong>{fmt(q['pb'], '', 2)}</strong><div class="sub-tiny">{status_pill(v['pb']['status_label'], v['pb']['status_key'])} {fmt(v['pb'].get('pct'), '%', 0)}</div></td>
          <td>{fmt(q['dividend_yield_pct'], '%', 2)}</td>
          <td>{ah_str}</td>
          <td>{html.escape(t['ma_align'])}</td>
          <td class="{ff5_c}">{ff5_str}</td>
          <td><span class="ov-score score-bg-{sc['verdict_key']}">{sc['total']:.1f}</span><div class="sub-tiny">{html.escape(sc['verdict'])}</div></td>
        </tr>""")

    return f"""
    <div class="panel-card">
      <div class="card-head">
        <div>
          <span class="card-title">自选股全景对比总表（按综合评分排序）</span>
          <span class="card-sub">点击任意一行直达下方深度看板 · 港股以港元计价 · 行业括号内为近10年估值分位</span>
        </div>
        <span class="tag-mini">共 {len(stocks)} 只（A股 {sum(1 for x in stocks if x['market']=='a')} / 港股 {sum(1 for x in stocks if x['market']=='hk')}）</span>
        <span class="scroll-hint">左右滑动表格 →</span>
      </div>
      <div class="tbl-scroll">
        <table class="mini-table ov-table">
          <thead>
            <tr>
              <th class="td-left">标的 / 联动行业</th>
              <th>现价 / 日涨跌</th>
              <th>5日</th>
              <th>20日</th>
              <th>年内</th>
              <th>PE (5Y分位)</th>
              <th>PB (5Y分位)</th>
              <th>股息率</th>
              <th>A/H溢价</th>
              <th>均线状态</th>
              <th>5日主力</th>
              <th>综合评分</th>
            </tr>
          </thead>
          <tbody>{''.join(rows)}</tbody>
        </table>
      </div>
    </div>"""


def render_stock_section(s: dict, idx: int, data_date: str) -> str:
    sid = s["id"]
    q, t, c, ff, v, cons, fin, sc = (
        s["quote"], s["tech"], s["chip"], s["fund_flow"],
        s["valuation"], s["consensus"], s["financials"], s["score"],
    )
    sw = s.get("sw_industry")
    divs, reports, anns, hist = s.get("dividends", []), s.get("reports", []), s.get("announcements", []), s.get("history_snapshots", [])
    cs = q["currency"]
    unit_yi = q.get("unit_yi", "亿")

    chg_cls = "delta-up" if (q["change_pct"] or 0) > 0 else ("delta-down" if (q["change_pct"] or 0) < 0 else "delta-flat")
    tags_html = "".join(f'<span class="tag-chip">{html.escape(tg)}</span>' for tg in s.get("tags", []))
    concepts_html = " · ".join(html.escape(x["name"]) for x in (s.get("boards", {}).get("concepts") or [])[:8])
    hk_ind_str = " · ".join(html.escape(x["name"]) for x in (s.get("boards", {}).get("industries") or [])[:3])

    ah_html = ""
    if q.get("ah_info"):
        ah = q["ah_info"]
        p_cls = "ah-high" if ah["ah_premium_pct"] >= 30 else "ah-normal"
        ah_html = f'<div class="ah-pill {p_cls}">港股 {ah["hk_code"]}：<strong>{ah["hk_price_hkd"]} HKD</strong> ({fmt_signed(ah["hk_change_pct"])}) · 折¥{ah["hk_price_cny"]} · A/H溢价 <strong>{ah["ah_premium_pct"]:+.1f}%</strong></div>'

    bd_html = "".join(
        f'<div class="bd-row"><span class="bd-lbl">{html.escape(b["label"])}</span><div class="bd-track"><div class="bd-fill" style="width:{b["score"]/b["max"]*100:.0f}%"></div></div><span class="bd-val">{b["score"]:.1f}/{b["max"]}</span></div>'
        for b in sc["breakdown"]
    )
    hl_html = "".join(f'<li><span class="li-dot li-ok"></span>{html.escape(x)}</li>' for x in sc["highlights"]) or "<li>暂无明显加分信号</li>"
    rk_html = "".join(f'<li><span class="li-dot li-warn"></span>{html.escape(x)}</li>' for x in sc["risks"]) or "<li>暂无明显风险提示</li>"

    sw_badge_html = "—"
    if sw:
        sw_badge_html = f'<a href="index.html" class="sw-link" title="点击返回申万行业周报">{html.escape(sw["name"])} {status_pill(sw["status_label"], sw["status_key"])}<span class="sw-sub">分位 {sw["primary_pct"]}% · 周 {fmt_signed(sw["chg_pct"])}</span></a>'

    fwd_pe_str, fwd_sub = "—", ("港股暂未接一致预期" if s["market"] == "hk" else "暂无一致预期")
    if cons.get("available") and cons.get("summary"):
        c0 = cons["summary"][0]
        fwd_pe_str = f"{c0['forward_pe']:.2f}" if c0.get("forward_pe") else "—"
        fwd_sub = f"{c0['year']}E · PEG {fmt(cons.get('peg'))}"

    if ff.get("available"):
        tiers = [("超大单", ff["today_super_wan"]), ("大单", ff["today_big_wan"]), ("中单", ff["today_normal_wan"]), ("小单", ff["today_small_wan"])]
        max_tier = max([abs(x[1]) for x in tiers] + [1.0])
        tier_html = "".join(
            f'<div class="tier-row"><span class="tier-lbl">{lbl}</span><div class="tier-track"><div class="tier-fill {"bar-up" if val>=0 else "bar-down"}" style="width:{min(100, abs(val)/max_tier*100):.1f}%"></div></div><span class="tier-val {"delta-up" if val>=0 else "delta-down"}">{fmt_wan(val)}</span></div>'
            for lbl, val in tiers
        )
        ff_summary = f"""
        <div class="ff-kpis">
          <div><div class="mini-lbl">今日主力</div><div class="mini-val {'delta-up' if ff['today_main_wan']>=0 else 'delta-down'}">{fmt_wan(ff['today_main_wan'])}</div></div>
          <div><div class="mini-lbl">近5日主力</div><div class="mini-val {'delta-up' if ff['sum_5d_wan']>=0 else 'delta-down'}">{fmt_wan(ff['sum_5d_wan'])}</div></div>
          <div><div class="mini-lbl">近10日主力</div><div class="mini-val {'delta-up' if ff['sum_10d_wan']>=0 else 'delta-down'}">{fmt_wan(ff['sum_10d_wan'])}</div></div>
          <div><div class="mini-lbl">近20日主力</div><div class="mini-val {'delta-up' if ff['sum_20d_wan']>=0 else 'delta-down'}">{fmt_wan(ff['sum_20d_wan'])}</div></div>
        </div>
        {tier_html}
        <div class="ff-chart-box" id="ff-chart-{sid}"></div>
        <div class="ff-note">{html.escape(ff.get('summary_text') or '腾讯口径：主力 = 超大单(≥20万/6万股) + 大单')}</div>"""
    else:
        ff_summary = f'<div class="empty-tip">{html.escape(ff.get("reason", "暂无资金流数据"))}<br><br>可重点关注上方「港股动态」中的大行持仓与卖空比例变动。</div>'

    if c:
        chip_html = f"""
        <div class="chip-profit-wrap">
          <div class="chip-profit-head"><span>获利盘比例（近120日筹码估算）</span><strong class="{'delta-up' if c['profit_ratio_pct']>=50 else 'delta-down'}">{c['profit_ratio_pct']:.1f}%</strong></div>
          <div class="chip-bar"><div class="chip-fill" style="width:{min(100, max(1, c['profit_ratio_pct'])):.1f}%"></div></div>
        </div>
        <div class="kv-grid">
          <div class="kv-item"><span>平均成本</span><strong>{cs}{c['avg_cost']:.3f}</strong></div>
          <div class="kv-item"><span>现价偏离成本</span><strong class="{'delta-up' if c['cost_diff_pct']>=0 else 'delta-down'}">{c['cost_diff_pct']:+.2f}%</strong></div>
          <div class="kv-item"><span>筹码主峰价</span><strong>{cs}{c['peak_price']:.3f}</strong></div>
          <div class="kv-item"><span>70%集中度</span><strong>{c['concentration_70_pct']:.2f}%</strong></div>
          <div class="kv-item kv-wide"><span>70% 成本区间</span><strong>{cs}{c['range_70'][0]:.3f} ~ {cs}{c['range_70'][1]:.3f}</strong></div>
          <div class="kv-item kv-wide"><span>90% 成本区间</span><strong>{cs}{c['range_90'][0]:.3f} ~ {cs}{c['range_90'][1]:.3f}</strong></div>
        </div>
        <div class="anchor-box">
          <div class="anchor-title">关键价位锚点（仅供复盘观察，非买卖建议）</div>
          <div class="anchor-row"><span>20日 / 60日支撑</span><strong>{fmt(t['support_20d'], '', 3)} / {fmt(t['support_60d'], '', 3)}</strong></div>
          <div class="anchor-row"><span>MA20 / 筹码成本</span><strong>{fmt(t['ma20'], '', 3)} / {c['avg_cost']:.3f}</strong></div>
          <div class="anchor-row"><span>20日 / 52周压力</span><strong>{fmt(t['resistance_20d'], '', 3)} / {fmt(t['high_52w'], '', 3)}</strong></div>
        </div>"""
    else:
        chip_html = '<div class="empty-tip">样本不足</div>'

    fin_rows_html = ""
    if fin.get("available") and fin.get("periods"):
        for p in fin["periods"]:
            rev_c = "delta-up" if (p.get("rev_yoy") or 0) > 0 else ("delta-down" if (p.get("rev_yoy") or 0) < 0 else "")
            np_c = "delta-up" if (p.get("np_yoy") or 0) > 0 else ("delta-down" if (p.get("np_yoy") or 0) < 0 else "")
            ocf_cell = (f"{fmt(p.get('ocf_yi'), '亿', 1)}<div class='sub-tiny'>净现比 {fmt(p.get('ocf_to_np'), 'x', 2)}</div>"
                        if p.get("ocf_yi") is not None else (f"每股{fmt(p.get('ocf_ps'), '', 2)}" if p.get("ocf_ps") is not None else "—"))
            fin_rows_html += f"""
            <tr>
              <td class="td-left"><strong>{html.escape(p['label'])}</strong><div class="sub-tiny">{p['period']}</div></td>
              <td>{fmt(p.get('rev_yi'), '亿', 1)}<div class="sub-tiny {rev_c}">{fmt_signed(p.get('rev_yoy'), '%', 1)}</div></td>
              <td>{fmt(p.get('np_yi'), '亿', 2)}<div class="sub-tiny {np_c}">{fmt_signed(p.get('np_yoy'), '%', 1)}</div></td>
              <td>{fmt(p.get('deduct_np_yi'), '亿', 2)}</td>
              <td>{ocf_cell}</td>
              <td>{fmt(p.get('roe'), '%', 2)}</td>
              <td>{fmt(p.get('gross_margin'), '%', 1)}<div class="sub-tiny">净 {fmt(p.get('net_margin'), '%', 1)}</div></td>
              <td>{fmt(p.get('debt_ratio'), '%', 1)}</td>
            </tr>"""
    else:
        fin_rows_html = '<tr><td colspan="8" class="empty-tip">暂无财报数据</td></tr>'

    if cons.get("available") and cons.get("summary"):
        cons_rows = "".join(
            f'<tr><td class="td-left"><strong>{x["year"]}E</strong><div class="sub-tiny">{x["inst_count"]}家机构</div></td><td><strong>{fmt(x["eps_avg"])}</strong><div class="sub-tiny">{fmt(x["eps_min"])}~{fmt(x["eps_max"])}</div></td><td class="{"delta-up" if (x.get("eps_yoy_pct") or 0)>0 else ""}">{fmt_signed(x.get("eps_yoy_pct"), "%", 1)}</td><td>{fmt(x["np_avg_yi"], "亿", 1)}</td><td><strong>{fmt(x["forward_pe"], "x", 1)}</strong></td></tr>'
            for x in cons["summary"]
        )
        cons_block = f'<table class="mini-table"><thead><tr><th class="td-left">预测年度</th><th>一致EPS(区间)</th><th>EPS增速</th><th>预测净利</th><th>前向PE</th></tr></thead><tbody>{cons_rows}</tbody></table><div class="cons-foot">2年复合增速 <strong>{fmt(cons.get("eps_2y_cagr_pct"), "%", 1)}</strong> · 当前前向 PEG <strong>{fmt(cons.get("peg"))}</strong>（同花顺一致预期）</div>'
    else:
        cons_block = '<div class="empty-tip">港股/当前标的暂未接入免费一致预期表</div>'

    if divs:
        max_div = max(d["display_val"] for d in divs) or 1.0
        div_bars = "".join(
            f'<div class="div-col" title="{html.escape(d["desc"])} | 除权/除净 {d["ex_date"]}"><span class="div-val">{d["display_val"]:.2f}</span><div class="div-track"><div class="div-fill" style="height:{d["display_val"]/max_div*100:.0f}%"></div></div><span class="div-yr">{d["report"][:4]}</span></div>'
            for d in divs
        )
        div_block = f'<div class="div-head">{html.escape(divs[0].get("unit_label","历年分红"))} · 最新除权/除净 {html.escape(divs[-1].get("ex_date",""))}</div><div class="div-chart">{div_bars}</div>'
    else:
        div_block = '<div class="empty-tip">暂无历史分红记录</div>'

    ann_title = "港股最新公告 / 持仓 / 卖空动态" if s["market"] == "hk" else "巨潮官方最新公告"
    ann_sub = "腾讯港股实时资讯" if s["market"] == "hk" else "点击标题直达官方 PDF"
    ann_items = "".join(
        f'<li class="doc-item {"doc-key" if a.get("is_key") else ""}"><span class="doc-date">{html.escape(a["date"])}</span><a href="{html.escape(a["url"])}" target="_blank" rel="noopener">{"🔥 " if a.get("is_key") else ""}{html.escape(a["title"])}</a></li>'
        for a in anns[:8]
    ) or '<li class="empty-tip">暂无最新公告</li>'

    rep_items = "".join(
        f'<li class="doc-item"><span class="doc-date">{html.escape(r["date"])}</span><a href="{html.escape(r["url"])}" target="_blank" rel="noopener">{html.escape(r["title"])}</a><span class="doc-inst">{html.escape(str(r.get("inst","")).replace("股份有限公司", ""))}</span></li>'
        for r in reports[:8]
    ) or '<li class="empty-tip">暂无最新研报</li>'

    hist_rows = "".join(
        f'<tr><td class="td-left">{html.escape(str(h["date"]))}</td><td><strong>{cs}{fmt(h.get("close"))}</strong></td><td class="{"delta-up" if (h.get("change_pct") or 0)>0 else ("delta-down" if (h.get("change_pct") or 0)<0 else "")}">{fmt_signed(h.get("change_pct"))}</td><td>{fmt(h.get("pe_ttm"))} ({fmt(h.get("pe_5y_pct"), "%", 1)})</td><td>{fmt(h.get("pb"))} ({fmt(h.get("pb_5y_pct"), "%", 1)})</td><td>{fmt(h.get("dy_pct"), "%", 2)}</td><td class="{"delta-up" if (h.get("main_net_wan") or 0)>0 else ("delta-down" if (h.get("main_net_wan") or 0)<0 else "")}">{fmt_wan(h.get("main_net_wan"))}</td><td>{fmt(h.get("profit_ratio_pct"), "%", 1)}</td><td><strong>{fmt(h.get("score"), "", 1)}</strong> · {html.escape(str(h.get("verdict") or "—"))}</td></tr>'
        for h in hist
    )

    return f"""
    <section class="stock-panel" id="stock-{sid}" style="{'display:none;' if idx > 0 else ''}">
      <div class="stock-hero">
        <div class="sh-left">
          <div class="sh-title-row">
            <h2 class="sh-name">{html.escape(q['name'])}</h2>
            {market_badge(s)}
            <span class="sh-code">{html.escape(q['symbol'].upper())}</span>
            {tags_html}
          </div>
          <div class="sh-price-row">
            <span class="sh-price {chg_cls}">{cs}{q['price']:.2f}</span>
            <span class="sh-chg {chg_cls}">{fmt_signed(q['change_amt'], '', 2)} ({fmt_signed(q['change_pct'])})</span>
            <span class="sh-meta">数据日 {q['quote_date']} {q['quote_time']} · 成交 {fmt(q.get('amount_yi'))}{unit_yi} · 换手 {fmt(q['turnover_pct'], '%')} · 量比 {fmt(q['vol_ratio'])}</span>
          </div>
          {ah_html}
          {f'<div class="sh-note"><strong>跟踪要点：</strong>{html.escape(s["note"])}</div>' if s.get("note") else ''}
          {f'<div class="sh-concepts"><strong>所属行业/概念：</strong>{html.escape(hk_ind_str)}{(" · " + concepts_html) if concepts_html else ""}</div>' if (hk_ind_str or concepts_html) else ''}
        </div>
        <div class="sh-right">
          <div class="score-card score-{sc['verdict_key']}">
            <div class="score-top"><span class="score-lbl">规则综合评分</span><span class="score-verdict">{html.escape(sc['verdict'])}</span></div>
            <div class="score-num">{sc['total']:.1f}<span>/100</span></div>
            <div class="bd-list">{bd_html}</div>
          </div>
          <button class="ai-copy-btn" onclick="copyStockPrompt('{sid}', this)">一键复制个股深度复盘 Prompt</button>
        </div>
      </div>

      <div class="kpi-strip">
        <div class="kpi-box"><div class="kpi-lbl">PE-TTM (5年分位)</div><div class="kpi-val">{fmt(q['pe_ttm'])}</div><div class="kpi-sub">{status_pill(v['pe']['status_label'], v['pe']['status_key'])} {fmt(v['pe'].get('pct'), '%', 1)}</div></div>
        <div class="kpi-box"><div class="kpi-lbl">PB (5年分位)</div><div class="kpi-val">{fmt(q['pb'])}</div><div class="kpi-sub">{status_pill(v['pb']['status_label'], v['pb']['status_key'])} {fmt(v['pb'].get('pct'), '%', 1)}</div></div>
        <div class="kpi-box"><div class="kpi-lbl">前向 PE (一致预期)</div><div class="kpi-val">{fwd_pe_str}</div><div class="kpi-sub">{html.escape(fwd_sub)}</div></div>
        <div class="kpi-box"><div class="kpi-lbl">股息率 (TTM)</div><div class="kpi-val">{fmt(q['dividend_yield_pct'], '%', 2)}</div><div class="kpi-sub">总市值 {q['total_mcap_yi']:,.0f}{unit_yi}</div></div>
        <div class="kpi-box"><div class="kpi-lbl">阶段涨跌幅</div><div class="kpi-val kpi-rets"><span class="{'delta-up' if (t['ret_5d_pct'] or 0)>=0 else 'delta-down'}">5日 {fmt_signed(t['ret_5d_pct'], '%', 1)}</span> · <span class="{'delta-up' if (t['ret_20d_pct'] or 0)>=0 else 'delta-down'}">20日 {fmt_signed(t['ret_20d_pct'], '%', 1)}</span></div><div class="kpi-sub">60日 {fmt_signed(t['ret_60d_pct'], '%', 1)} · 年内 {fmt_signed(t['ret_ytd_pct'], '%', 1)}</div></div>
        <div class="kpi-box"><div class="kpi-lbl">联动申万一级行业</div><div class="kpi-sw">{sw_badge_html}</div></div>
      </div>

      <div class="signal-grid">
        <div class="signal-card sig-ok"><div class="sig-title">偏正面信号 / 支撑逻辑</div><ul>{hl_html}</ul></div>
        <div class="signal-card sig-warn"><div class="sig-title">风险提示 / 关键变量</div><ul>{rk_html}</ul></div>
      </div>

      <div class="charts-grid">
        <div class="chart-card">
          <div class="card-head">
            <div><span class="card-title">近 120 日前复权 K 线 &amp; 均线</span><span class="card-sub">MA5(蓝) · MA20(橙) · MA60(紫)</span></div>
            <span class="tag-mini">{html.escape(t['ma_align'])}</span>
          </div>
          <div class="svg-host" id="kline-chart-{sid}"></div>
        </div>
        <div class="chart-card">
          <div class="card-head">
            <div><span class="card-title">近 5 年历史估值温度带</span><span class="card-sub" id="val-sub-{sid}">P20/P50/P80 参考线</span></div>
            <div class="mini-tabs">
              <button class="mt-btn active" onclick="switchValChart('{sid}', 'pe', this)">PE-TTM</button>
              <button class="mt-btn" onclick="switchValChart('{sid}', 'pb', this)">PB</button>
            </div>
          </div>
          <div class="val-gauge-row" id="val-gauge-{sid}">{gauge_bar_html(fmt(v['pe'].get('current')), v['pe'].get('pct'))}<span class="vg-meta">中位 {fmt(v['pe'].get('p50'))}</span></div>
          <div class="svg-host" id="val-chart-{sid}"></div>
        </div>
      </div>

      <div class="tri-grid">
        <div class="panel-card">
          <div class="card-head"><span class="card-title">技术指标与均线系统</span><span class="tag-mini">MACD {html.escape(t['macd_signal'])}</span></div>
          <div class="kv-grid">
            <div class="kv-item"><span>MA5</span><strong>{fmt(t['ma5'], '', 3)}</strong></div>
            <div class="kv-item"><span>MA10</span><strong>{fmt(t['ma10'], '', 3)}</strong></div>
            <div class="kv-item"><span>MA20 (偏离)</span><strong>{fmt(t['ma20'], '', 3)} <em class="{'delta-up' if (t['bias_ma20'] or 0)>=0 else 'delta-down'}">{fmt_signed(t['bias_ma20'], '%', 1)}</em></strong></div>
            <div class="kv-item"><span>MA60 (偏离)</span><strong>{fmt(t['ma60'], '', 3)} <em class="{'delta-up' if (t['bias_ma60'] or 0)>=0 else 'delta-down'}">{fmt_signed(t['bias_ma60'], '%', 1)}</em></strong></div>
            <div class="kv-item"><span>MA120</span><strong>{fmt(t['ma120'], '', 3)}</strong></div>
            <div class="kv-item"><span>MA250</span><strong>{fmt(t['ma250'], '', 3)}</strong></div>
            <div class="kv-item"><span>RSI (14)</span><strong>{fmt(t['rsi14'], '', 1)}</strong></div>
            <div class="kv-item"><span>ATR (14)</span><strong>{fmt(t['atr14'], '', 3)}</strong></div>
            <div class="kv-item"><span>KDJ</span><strong>{fmt(t['kdj_k'], '', 0)} / {fmt(t['kdj_d'], '', 0)} / {fmt(t['kdj_j'], '', 0)}</strong></div>
            <div class="kv-item"><span>BOLL %B</span><strong>{fmt(t['boll_pct_b'], '%', 1)}</strong></div>
            <div class="kv-item kv-wide"><span>BOLL 区间 (下/中/上)</span><strong>{fmt(t['boll_low'])} / {fmt(t['boll_mid'])} / {fmt(t['boll_up'])}</strong></div>
            <div class="kv-item kv-wide"><span>52周区间 (当前 {t['pos_52w_pct']}%)</span><strong>{fmt(t['low_52w'])} ~ {fmt(t['high_52w'])}</strong></div>
          </div>
          <div class="pos52-bar"><div class="pos52-dot" style="left:{max(2, min(98, t['pos_52w_pct']))}%"></div></div>
        </div>
        <div class="panel-card"><div class="card-head"><span class="card-title">筹码分布与关键价位</span><span class="tag-mini">120日估算</span></div>{chip_html}</div>
        <div class="panel-card"><div class="card-head"><span class="card-title">主力资金流向（腾讯口径）</span><span class="tag-mini">{'近20日' if ff.get('available') else 'A股专有'}</span></div>{ff_summary}</div>
      </div>

      <div class="fin-grid">
        <div class="panel-card">
          <div class="card-head"><span class="card-title">核心财报指标（近 6 期）</span><span class="card-sub">{html.escape(fin.get('source',''))} · 括号/下行为同比增速</span></div>
          <div class="tbl-scroll"><table class="mini-table"><thead><tr><th class="td-left">报告期</th><th>营收(同比)</th><th>归母净利(同比)</th><th>扣非净利</th><th>经营现金流</th><th>ROE</th><th>毛利/净利</th><th>负债率</th></tr></thead><tbody>{fin_rows_html}</tbody></table></div>
        </div>
        <div class="panel-card"><div class="card-head"><span class="card-title">机构一致预期与分红记录</span></div>{cons_block}<div class="div-divider"></div>{div_block}</div>
      </div>

      <div class="docs-grid">
        <div class="panel-card"><div class="card-head"><span class="card-title">{ann_title}</span><span class="card-sub">{ann_sub}</span></div><ul class="doc-list">{ann_items}</ul></div>
        <div class="panel-card"><div class="card-head"><span class="card-title">最新券商研报点评</span><span class="card-sub">{'腾讯港股研报' if s['market']=='hk' else '新浪财经研报'}</span></div><ul class="doc-list">{rep_items}</ul></div>
      </div>

      <div class="panel-card">
        <div class="card-head"><span class="card-title">每日跟踪轨迹快照</span><span class="card-sub">每个交易日自动追加沉淀</span></div>
        <div class="tbl-scroll"><table class="mini-table"><thead><tr><th class="td-left">日期</th><th>收盘价</th><th>涨跌</th><th>PE (5Y分位)</th><th>PB (5Y分位)</th><th>股息率</th><th>当日主力</th><th>获利盘</th><th>评分 / 结论</th></tr></thead><tbody>{hist_rows}</tbody></table></div>
      </div>

      <textarea id="prompt-{sid}" style="position:fixed;left:-9999px;top:-9999px;">{html.escape(build_stock_prompt(s, data_date))}</textarea>
    </section>"""


def build_stocks_html(data: dict) -> str:
    stocks = data.get("stocks", [])
    data_date = data.get("data_date", "")
    gen_at = data.get("generated_at", "")
    avg_score = round(sum(s["score"]["total"] for s in stocks) / max(1, len(stocks)), 1)

    switcher_html = "".join(
        f"""
        <button class="sw-card {'active' if i == 0 else ''}" id="btn-{s['id']}" onclick="selectStockById('{s['id']}')">
          <div class="swc-top"><strong>{html.escape(s['quote']['name'])}</strong>{market_badge(s)}</div>
          <div class="swc-mid">
            <span class="{'delta-up' if (s['quote']['change_pct'] or 0)>=0 else 'delta-down'}">{s['quote']['currency']}{s['quote']['price']:.2f}</span>
            <span class="{'delta-up' if (s['quote']['change_pct'] or 0)>=0 else 'delta-down'}">{fmt_signed(s['quote']['change_pct'])}</span>
            <span class="swc-score">{s['score']['total']:.1f}</span>
          </div>
        </button>"""
        for i, s in enumerate(stocks)
    )

    overview_html = render_overview_table(stocks)
    panels_html = "\n".join(render_stock_section(s, i, data_date) for i, s in enumerate(stocks))

    client_payload = {
        s["id"]: {
            "bars": s["chart_bars"],
            "val": {"pe": s["valuation"]["pe"], "pb": s["valuation"]["pb"]},
            "ff": (s["fund_flow"].get("series_20d") or []) if s["fund_flow"].get("available") else [],
        }
        for s in stocks
    }
    client_json = json.dumps(client_payload, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-title" content="A股复盘" />
<meta name="theme-color" content="#0f172a" />
<title>A股 &amp; 港股自选个股每日跟踪看板 · {data_date}</title>
<style>
  :root {{ --bg:#f3f5f9; --card:#fff; --text:#1e293b; --muted:#64748b; --border:#e5eaf2; --blue:#2563eb; --up:#dc2626; --down:#16a34a; }}
  * {{ box-sizing:border-box; margin:0; padding:0; -webkit-tap-highlight-color:transparent; }}
  html, body {{ max-width:100%; overflow-x:hidden; }}
  body {{ font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--text); font-size:13px; line-height:1.45; padding:14px 12px calc(28px + env(safe-area-inset-bottom)); }}
  .page {{ max-width:1180px; width:100%; margin:0 auto; display:flex; flex-direction:column; gap:13px; min-width:0; }}
  .page > * {{ min-width:0; max-width:100%; }}

  .site-nav {{ display:flex; justify-content:space-between; align-items:center; background:#0f172a; color:#e2e8f0; padding:8px 14px; border-radius:12px; flex-wrap:wrap; gap:8px; }}
  .nav-brand {{ font-weight:800; font-size:13.5px; color:#fff; display:flex; align-items:center; gap:8px; }}
  .nav-dot {{ width:9px; height:9px; border-radius:50%; background:#22c55e; }}
  .nav-tabs {{ display:flex; gap:6px; }}
  .nav-tab {{ color:#cbd5e1; text-decoration:none; font-size:12.5px; font-weight:700; padding:5px 13px; border-radius:8px; }}
  .nav-tab:hover {{ background:rgba(255,255,255,0.12); color:#fff; }}
  .nav-tab.active {{ background:#2563eb; color:#fff; }}
  .nav-meta {{ font-size:11.5px; color:#94a3b8; font-variant-numeric:tabular-nums; }}

  .mkt-badge {{ font-size:10px; font-weight:800; padding:1px 5px; border-radius:4px; vertical-align:middle; }}
  .mkt-a {{ background:#dbeafe; color:#1d4ed8; }}
  .mkt-hk {{ background:#f3e8ff; color:#7e22ce; }}
  .mkt-ah {{ background:#fef3c7; color:#b45309; }}

  .switcher-bar {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(150px, 1fr)); gap:8px; background:var(--card); border:1px solid var(--border); border-radius:12px; padding:10px 12px; }}
  .sw-card {{ border:1px solid #cbd5e1; background:#f8fafc; border-radius:9px; padding:7px 10px; cursor:pointer; text-align:left; font-variant-numeric:tabular-nums; transition:all 0.15s; }}
  .sw-card:hover {{ border-color:var(--blue); }}
  .sw-card.active {{ background:#eff6ff; border-color:var(--blue); box-shadow:0 0 0 2px rgba(37,99,235,0.13); }}
  .swc-top {{ display:flex; justify-content:space-between; align-items:center; gap:4px; font-size:12.5px; color:#0f172a; white-space:nowrap; overflow:hidden; }}
  .swc-top strong {{ overflow:hidden; text-overflow:ellipsis; }}
  .swc-mid {{ display:flex; gap:6px; align-items:baseline; margin-top:3px; font-size:11.5px; font-weight:700; }}
  .swc-score {{ margin-left:auto; background:#e2e8f0; color:#334155; font-size:10.5px; padding:0 5px; border-radius:999px; }}

  .ov-table tbody tr.ov-row {{ cursor:pointer; transition:background 0.12s; }}
  .ov-table tbody tr.ov-row:hover {{ background:#eff6ff; }}
  .ov-name {{ font-weight:700; color:#0f172a; font-size:12.5px; }}
  .ov-score {{ display:inline-block; font-weight:800; font-size:12px; padding:2px 8px; border-radius:999px; color:#fff; }}
  .score-bg-strong {{ background:#16a34a; }}
  .score-bg-neutral {{ background:#2563eb; }}
  .score-bg-caution {{ background:#d97706; }}
  .score-bg-weak {{ background:#dc2626; }}

  .stock-panel {{ display:flex; flex-direction:column; gap:13px; }}
  .stock-hero {{ background:linear-gradient(135deg,#fff 0%,#f8fafc 60%,#eff6ff 100%); border:1px solid var(--border); border-radius:14px; padding:18px 20px; display:grid; grid-template-columns:1fr 290px; gap:18px; box-shadow:0 2px 10px rgba(15,23,42,0.04); }}
  .sh-title-row {{ display:flex; align-items:center; gap:8px; flex-wrap:wrap; }}
  .sh-name {{ font-size:24px; font-weight:800; color:#0f172a; }}
  .sh-code {{ font-size:12.5px; font-weight:700; color:var(--muted); background:#f1f5f9; padding:2px 8px; border-radius:6px; }}
  .tag-chip {{ font-size:11px; font-weight:700; color:#1d4ed8; background:#dbeafe; padding:2px 8px; border-radius:999px; }}
  .sh-price-row {{ display:flex; align-items:baseline; gap:12px; flex-wrap:wrap; margin-top:8px; font-variant-numeric:tabular-nums; }}
  .sh-price {{ font-size:32px; font-weight:800; line-height:1.1; }}
  .sh-chg {{ font-size:16px; font-weight:800; }}
  .sh-meta {{ font-size:12px; color:var(--muted); }}
  .ah-pill {{ display:inline-block; margin-top:8px; font-size:12px; padding:4px 10px; border-radius:8px; font-variant-numeric:tabular-nums; }}
  .ah-high {{ background:#fef3c7; border:1px solid #fcd34d; color:#92400e; }}
  .ah-normal {{ background:#f1f5f9; border:1px solid #cbd5e1; color:#334155; }}
  .sh-note {{ margin-top:9px; font-size:12.3px; color:#334155; background:#fff; border-left:3px solid var(--blue); padding:6px 10px; border-radius:0 7px 7px 0; }}
  .sh-concepts {{ margin-top:7px; font-size:11.5px; color:var(--muted); }}

  .sh-right {{ display:flex; flex-direction:column; gap:8px; }}
  .score-card {{ background:#fff; border:1px solid var(--border); border-radius:12px; padding:12px 14px; border-top:4px solid #64748b; }}
  .score-strong {{ border-top-color:#16a34a; }}
  .score-neutral {{ border-top-color:#2563eb; }}
  .score-caution {{ border-top-color:#d97706; }}
  .score-weak {{ border-top-color:#dc2626; }}
  .score-top {{ display:flex; justify-content:space-between; align-items:center; }}
  .score-lbl {{ font-size:11.5px; color:var(--muted); font-weight:700; }}
  .score-verdict {{ font-size:11.5px; font-weight:800; padding:1px 8px; border-radius:999px; background:#f1f5f9; color:#0f172a; }}
  .score-num {{ font-size:28px; font-weight:800; color:#0f172a; font-variant-numeric:tabular-nums; margin:2px 0 8px; }}
  .score-num span {{ font-size:13px; color:var(--muted); font-weight:600; margin-left:2px; }}
  .bd-row {{ display:grid; grid-template-columns:74px 1fr 48px; align-items:center; gap:6px; margin-bottom:4px; font-size:11px; font-variant-numeric:tabular-nums; }}
  .bd-lbl {{ color:#475569; }}
  .bd-track {{ height:6px; background:#e2e8f0; border-radius:3px; overflow:hidden; }}
  .bd-fill {{ height:100%; background:linear-gradient(90deg,#3b82f6,#1d4ed8); border-radius:3px; }}
  .bd-val {{ text-align:right; color:#334155; font-weight:700; }}
  .ai-copy-btn {{ width:100%; border:1px solid #2563eb; background:#eff6ff; color:#1d4ed8; font-size:12px; font-weight:700; padding:7px 10px; border-radius:8px; cursor:pointer; }}
  .ai-copy-btn:hover {{ background:#2563eb; color:#fff; }}

  .kpi-strip {{ display:grid; grid-template-columns:repeat(6,1fr); gap:10px; }}
  .kpi-box {{ background:var(--card); border:1px solid var(--border); border-radius:11px; padding:10px 12px; font-variant-numeric:tabular-nums; }}
  .kpi-lbl {{ font-size:11px; color:var(--muted); font-weight:600; }}
  .kpi-val {{ font-size:18px; font-weight:800; color:#0f172a; margin:2px 0; }}
  .kpi-rets {{ font-size:12.5px; line-height:1.65; }}
  .kpi-sub {{ font-size:11px; color:var(--muted); display:flex; align-items:center; gap:5px; flex-wrap:wrap; }}
  .sw-link {{ text-decoration:none; color:#0f172a; font-weight:800; font-size:13px; display:flex; flex-direction:column; gap:3px; }}
  .sw-sub {{ font-size:11px; color:var(--muted); font-weight:500; }}

  .signal-grid {{ display:grid; grid-template-columns:1fr 1fr; gap:12px; }}
  .signal-card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:12px 15px; border-left:4px solid #16a34a; }}
  .signal-card.sig-warn {{ border-left-color:#d97706; }}
  .sig-title {{ font-size:13px; font-weight:800; color:#0f172a; margin-bottom:6px; }}
  .signal-card ul {{ list-style:none; display:flex; flex-direction:column; gap:4px; font-size:12px; color:#334155; }}
  .signal-card li {{ display:flex; align-items:flex-start; gap:7px; }}
  .li-dot {{ width:7px; height:7px; border-radius:50%; margin-top:5px; flex-shrink:0; }}
  .li-ok {{ background:#16a34a; }}
  .li-warn {{ background:#d97706; }}

  .charts-grid {{ display:grid; grid-template-columns:1.25fr 1fr; gap:12px; }}
  .tri-grid {{ display:grid; grid-template-columns:1fr 1fr 1.1fr; gap:12px; }}
  .fin-grid {{ display:grid; grid-template-columns:1.45fr 1fr; gap:12px; }}
  .docs-grid {{ display:grid; grid-template-columns:1fr 1fr; gap:12px; }}
  .chart-card,.panel-card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:13px 15px; box-shadow:0 1px 6px rgba(15,23,42,0.03); min-width:0; }}
  .card-head {{ display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:9px; flex-wrap:wrap; }}
  .card-title {{ font-size:13.8px; font-weight:800; color:#0f172a; }}
  .card-sub {{ font-size:11px; color:var(--muted); margin-left:6px; }}
  .tag-mini {{ font-size:11px; font-weight:700; background:#f1f5f9; color:#334155; padding:2px 8px; border-radius:999px; }}
  .mini-tabs {{ display:flex; gap:4px; }}
  .mt-btn {{ border:1px solid #cbd5e1; background:#fff; color:#475569; font-size:11px; font-weight:700; padding:2px 9px; border-radius:6px; cursor:pointer; }}
  .mt-btn.active {{ background:#0f172a; color:#fff; border-color:#0f172a; }}

  .svg-host {{ width:100%; min-height:230px; position:relative; }}
  .svg-host svg {{ width:100%; height:auto; display:block; }}
  .chart-tip {{ position:absolute; pointer-events:none; background:rgba(15,23,42,0.92); color:#fff; font-size:11px; padding:6px 9px; border-radius:7px; line-height:1.45; white-space:nowrap; z-index:10; display:none; font-variant-numeric:tabular-nums; }}

  .val-gauge-row {{ display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; margin-bottom:6px; }}
  .gauge-wrap {{ display:inline-flex; align-items:center; gap:8px; }}
  .gauge-val {{ font-weight:800; font-size:14px; color:#0f172a; min-width:42px; }}
  .gauge-track {{ position:relative; width:132px; height:10px; border-radius:5px; display:flex; background:#e2e8f0; }}
  .gauge-track .seg-1 {{ width:20%; background:#86efac; border-radius:5px 0 0 5px; }}
  .gauge-track .seg-2 {{ width:20%; background:#bbf7d0; }}
  .gauge-track .seg-3 {{ width:40%; background:#fde68a; }}
  .gauge-track .seg-4 {{ width:20%; background:#fca5a5; border-radius:0 5px 5px 0; }}
  .gauge-needle {{ position:absolute; top:-3px; width:3px; height:16px; background:#0f172a; border-radius:2px; transform:translateX(-50%); box-shadow:0 0 0 1.5px #fff; }}
  .gauge-pct {{ font-size:12px; font-weight:800; color:#334155; }}
  .vg-meta {{ font-size:11px; color:var(--muted); font-variant-numeric:tabular-nums; }}

  .status-pill {{ display:inline-block; font-size:10px; font-weight:700; padding:1px 6px; border-radius:999px; white-space:nowrap; }}
  .status-low {{ background:#dcfce7; color:#15803d; border:1px solid #86efac; }}
  .status-mid_low {{ background:#ecfdf5; color:#059669; border:1px solid #a7f3d0; }}
  .status-mid_high {{ background:#fef3c7; color:#b45309; border:1px solid #fcd34d; }}
  .status-high {{ background:#fee2e2; color:#b91c1c; border:1px solid #fca5a5; }}
  .status-unknown {{ background:#f1f5f9; color:#64748b; }}

  .delta-up {{ color:var(--up); font-weight:700; }}
  .delta-down {{ color:var(--down); font-weight:700; }}
  .delta-flat {{ color:var(--muted); }}

  .kv-grid {{ display:grid; grid-template-columns:1fr 1fr; gap:7px; font-variant-numeric:tabular-nums; }}
  .kv-item {{ background:#f8fafc; border-radius:7px; padding:6px 8px; display:flex; flex-direction:column; gap:1px; }}
  .kv-item span {{ font-size:10.8px; color:var(--muted); }}
  .kv-item strong {{ font-size:12.2px; color:#0f172a; }}
  .kv-item em {{ font-style:normal; font-size:10.8px; margin-left:3px; }}
  .kv-wide {{ grid-column:span 2; }}
  .pos52-bar {{ position:relative; height:7px; background:linear-gradient(90deg,#86efac,#fde68a,#fca5a5); border-radius:4px; margin-top:9px; }}
  .pos52-dot {{ position:absolute; top:-4px; width:15px; height:15px; border-radius:50%; background:#0f172a; border:2px solid #fff; transform:translateX(-50%); box-shadow:0 1px 4px rgba(0,0,0,0.25); }}

  .chip-profit-wrap {{ margin-bottom:10px; }}
  .chip-profit-head {{ display:flex; justify-content:space-between; font-size:12px; margin-bottom:5px; font-variant-numeric:tabular-nums; }}
  .chip-bar {{ height:10px; background:#e2e8f0; border-radius:5px; overflow:hidden; }}
  .chip-fill {{ height:100%; background:linear-gradient(90deg,#22c55e,#f59e0b,#ef4444); border-radius:5px; }}
  .anchor-box {{ margin-top:10px; background:#f8fafc; border:1px dashed #cbd5e1; border-radius:8px; padding:8px 10px; }}
  .anchor-title {{ font-size:11px; font-weight:700; color:#475569; margin-bottom:5px; }}
  .anchor-row {{ display:flex; justify-content:space-between; font-size:11.8px; margin-bottom:3px; font-variant-numeric:tabular-nums; }}

  .ff-kpis {{ display:grid; grid-template-columns:repeat(4,1fr); gap:6px; margin-bottom:9px; text-align:center; font-variant-numeric:tabular-nums; }}
  .ff-kpis > div {{ background:#f8fafc; border-radius:7px; padding:5px 4px; }}
  .mini-lbl {{ font-size:10.5px; color:var(--muted); }}
  .mini-val {{ font-size:12.2px; font-weight:800; }}
  .tier-row {{ display:grid; grid-template-columns:44px 1fr 56px; align-items:center; gap:6px; margin-bottom:4px; font-size:11.2px; font-variant-numeric:tabular-nums; }}
  .tier-track {{ height:7px; background:#f1f5f9; border-radius:4px; overflow:hidden; }}
  .tier-fill {{ height:100%; border-radius:4px; }}
  .bar-up {{ background:#ef4444; }}
  .bar-down {{ background:#16a34a; }}
  .tier-val {{ text-align:right; }}
  .ff-chart-box {{ margin-top:8px; min-height:92px; }}
  .ff-note {{ margin-top:6px; font-size:11px; color:var(--muted); line-height:1.45; }}

  .tbl-scroll {{ overflow-x:auto; -webkit-overflow-scrolling:touch; width:100%; max-width:100%; }}
  table.mini-table {{ width:100%; border-collapse:collapse; font-size:11.7px; font-variant-numeric:tabular-nums; }}
  table.mini-table th {{ background:#f8fafc; color:var(--muted); font-weight:700; padding:7px 7px; border-bottom:1px solid var(--border); text-align:right; white-space:nowrap; }}
  table.mini-table td {{ padding:6.5px 7px; border-bottom:1px solid #f1f5f9; text-align:right; white-space:nowrap; vertical-align:middle; }}
  table.mini-table .td-left {{ text-align:left; }}
  .ov-table th.td-left, .ov-table td.td-left {{ position:sticky; left:0; z-index:2; background:#fff; box-shadow:2px 0 6px -4px rgba(15,23,42,0.18); }}
  .ov-table thead th.td-left {{ background:#f8fafc; z-index:3; }}
  .ov-table tbody tr.ov-row:hover td.td-left {{ background:#eff6ff; }}
  .sub-tiny {{ font-size:10.2px; color:#94a3b8; }}
  .cons-foot {{ margin-top:7px; font-size:11.2px; color:var(--muted); }}
  .div-divider {{ height:1px; background:var(--border); margin:12px 0 9px; }}
  .div-head {{ font-size:11.5px; font-weight:700; color:#334155; margin-bottom:8px; }}
  .div-chart {{ display:flex; align-items:flex-end; gap:10px; height:96px; padding-top:12px; }}
  .div-col {{ flex:1; display:flex; flex-direction:column; align-items:center; height:100%; justify-content:flex-end; gap:3px; }}
  .div-val {{ font-size:10.5px; font-weight:700; color:#334155; font-variant-numeric:tabular-nums; }}
  .div-track {{ width:100%; max-width:34px; height:60px; display:flex; align-items:flex-end; background:#f1f5f9; border-radius:5px; overflow:hidden; }}
  .div-fill {{ width:100%; background:linear-gradient(180deg,#0d9488,#14b8a6); border-radius:5px 5px 0 0; }}
  .div-yr {{ font-size:10.5px; color:var(--muted); }}

  .doc-list {{ list-style:none; display:flex; flex-direction:column; gap:6px; }}
  .doc-item {{ display:flex; align-items:baseline; gap:8px; padding:5px 7px; border-radius:7px; background:#f8fafc; font-size:12px; }}
  .doc-key {{ background:#fff7ed; border:1px solid #fed7aa; }}
  .doc-date {{ font-size:11px; color:var(--muted); font-variant-numeric:tabular-nums; flex-shrink:0; }}
  .doc-item a {{ color:#1e293b; text-decoration:none; flex:1; line-height:1.4; }}
  .doc-item a:hover {{ color:var(--blue); text-decoration:underline; }}
  .doc-inst {{ font-size:10.8px; color:#64748b; background:#e2e8f0; padding:1px 6px; border-radius:4px; flex-shrink:0; }}
  .empty-tip {{ font-size:12px; color:var(--muted); text-align:center; padding:18px 12px; }}

  .footer {{ background:#fff; border:1px solid var(--border); border-radius:10px; padding:10px 16px; display:flex; justify-content:space-between; flex-wrap:wrap; gap:6px; font-size:11.5px; color:var(--muted); }}
  .scroll-hint {{ display:none; font-size:10.5px; color:#64748b; background:#f1f5f9; padding:2px 8px; border-radius:999px; }}
  body.export-mode .site-nav, body.export-mode .ai-copy-btn {{ display:none !important; }}
  @media (max-width: 960px) {{
    .stock-hero,.charts-grid,.tri-grid,.fin-grid,.docs-grid,.signal-grid {{ grid-template-columns:1fr !important; }}
    .kpi-strip {{ grid-template-columns:repeat(2,1fr) !important; }}
  }}
  @media (max-width: 680px) {{
    body {{ padding:8px 8px calc(24px + env(safe-area-inset-bottom)); font-size:12.5px; }}
    .page {{ gap:10px; }}
    .site-nav {{ position:sticky; top:6px; z-index:40; padding:8px 10px; gap:6px; box-shadow:0 4px 14px rgba(15,23,42,0.18); }}
    .nav-brand {{ font-size:12.5px; width:100%; justify-content:center; }}
    .nav-tabs {{ width:100%; display:grid; grid-template-columns:1fr 1fr; gap:6px; }}
    .nav-tab {{ text-align:center; padding:7px 8px; font-size:12.5px; }}
    .nav-meta {{ width:100%; font-size:10.5px; text-align:center; }}

    .panel-card, .chart-card {{ padding:11px 11px; border-radius:11px; }}
    .card-head {{ gap:5px; margin-bottom:7px; }}
    .card-title {{ font-size:13px; }}
    .card-sub {{ display:block; margin-left:0; margin-top:2px; font-size:10.5px; line-height:1.35; }}
    .scroll-hint {{ display:inline-block; }}

    .switcher-bar {{ display:flex; flex-wrap:nowrap; overflow-x:auto; -webkit-overflow-scrolling:touch; scroll-snap-type:x mandatory; gap:7px; padding:8px 10px; }}
    .sw-card {{ flex:0 0 142px; scroll-snap-align:start; padding:7px 9px; }}
    .swc-top {{ font-size:12px; }}

    .ov-table {{ font-size:11.2px; }}
    .ov-table th, .ov-table td {{ padding:6px 6px; }}
    .ov-table .td-left {{ min-width:128px; max-width:142px; white-space:normal; }}
    .ov-name {{ font-size:12px; line-height:1.25; }}

    .stock-hero {{ padding:13px 12px; gap:12px; border-radius:12px; }}
    .sh-left, .sh-right {{ min-width:0; max-width:100%; }}
    .sh-name {{ font-size:20px; }}
    .sh-code {{ font-size:11px; }}
    .tag-chip {{ font-size:10.2px; padding:1px 6px; }}
    .sh-price {{ font-size:28px; }}
    .sh-chg {{ font-size:14.5px; }}
    .sh-meta {{ font-size:11px; line-height:1.4; width:100%; word-break:break-word; }}
    .ah-pill {{ font-size:11px; padding:4px 8px; max-width:100%; word-break:break-word; line-height:1.4; }}
    .sh-note, .sh-concepts {{ font-size:11.2px; word-break:break-word; line-height:1.45; }}
    .ai-copy-btn {{ padding:10px 12px; font-size:12.5px; }}

    .kpi-strip {{ gap:7px; }}
    .kpi-box {{ padding:8px 9px; min-width:0; }}
    .kpi-val {{ font-size:16px; }}
    .kpi-rets {{ font-size:11.2px; }}
    .kpi-sub {{ font-size:10.2px; }}

    .svg-host {{ min-height:0; }}
    .val-gauge-row {{ gap:6px; }}
    .gauge-track {{ width:112px; }}
    .vg-meta {{ font-size:10.5px; }}

    .doc-item {{ flex-wrap:wrap; gap:3px 6px; font-size:11.5px; }}
    .doc-date {{ font-size:10.2px; }}
    .doc-item a {{ flex:1 1 100%; word-break:break-word; }}
    .div-chart {{ gap:5px; }}
    .footer {{ padding:9px 11px; font-size:10.5px; }}
  }}
</style>
</head>
<body>
<div class="page">

  <nav class="site-nav">
    <div class="nav-brand"><span class="nav-dot"></span>A股复盘监控台 · Antigravity-SIMI</div>
    <div class="nav-tabs">
      <a href="index.html" class="nav-tab">行业估值周报</a>
      <a href="stocks.html" class="nav-tab active">自选个股日报</a>
    </div>
    <div class="nav-meta">数据截面 {data_date} · 北京时间 {gen_at} 更新 · 均分 {avg_score}</div>
  </nav>

  {overview_html}

  <div class="switcher-bar">
    {switcher_html}
  </div>

  {panels_html}

  <div class="footer">
    <div><strong>A股 &amp; 港股自选个股每日跟踪看板</strong> · 100% 免费开源（腾讯 + 百度 + 新浪 + 同花顺 + 巨潮 + 东财港股缓存兜底，零付费 API Key）</div>
    <div>所有数据与规则评分仅供参考复盘，不构成任何投资建议</div>
  </div>

</div>

<script>
const STOCK_DATA = {client_json};
if (window.location.search.includes('export=1')) document.body.classList.add('export-mode');

function selectStockById(sid, shouldScroll) {{
  document.querySelectorAll('.stock-panel').forEach(p => p.style.display = 'none');
  const target = document.getElementById('stock-' + sid);
  if (target) target.style.display = 'flex';
  document.querySelectorAll('.sw-card').forEach(b => b.classList.remove('active'));
  const btn = document.getElementById('btn-' + sid);
  if (btn) {{
    btn.classList.add('active');
    if (btn.scrollIntoView) btn.scrollIntoView({{ behavior:'smooth', inline:'center', block:'nearest' }});
  }}
  if (shouldScroll && target && window.innerWidth <= 768) {{
    target.scrollIntoView({{ behavior:'smooth', block:'start' }});
  }}
}}

function copyStockPrompt(sid, btn) {{
  const ta = document.getElementById('prompt-' + sid);
  if (!ta) return;
  const done = () => {{ const old = btn.textContent; btn.textContent = '已复制！直接粘贴到 Gemini / WorkBuddy'; setTimeout(() => btn.textContent = old, 2500); }};
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(ta.value).then(done);
  else {{ ta.select(); document.execCommand('copy'); done(); }}
}}

function renderKlineChart(sid) {{
  const host = document.getElementById('kline-chart-' + sid);
  const bars = (STOCK_DATA[sid] || {{}}).bars || [];
  if (!host || bars.length < 5) return;
  const W = 620, H = 250, PL = 44, PR = 12, PT = 14, PV = 180, VB = 232;
  const lo = Math.min(...bars.map(b => b.l)), hi = Math.max(...bars.map(b => b.h));
  const pad = (hi - lo) * 0.08 || 0.1, minP = lo - pad, maxP = hi + pad;
  const maxV = Math.max(...bars.map(b => b.v)) || 1;
  const xAt = i => PL + (i + 0.5) / bars.length * (W - PL - PR);
  const yP = p => PT + (maxP - p) / (maxP - minP) * (PV - PT);
  const bw = Math.max(1.8, (W - PL - PR) / bars.length * 0.65);

  let grid = '';
  for (let i = 0; i <= 4; i++) {{
    const p = minP + (maxP - minP) * (i / 4), y = yP(p);
    grid += `<line x1="${{PL}}" y1="${{y}}" x2="${{W-PR}}" y2="${{y}}" stroke="#eef2f7" stroke-dasharray="3,3"/>`;
    grid += `<text x="${{PL-5}}" y="${{y+3}}" text-anchor="end" font-size="9.5" fill="#94a3b8">${{p.toFixed(2)}}</text>`;
  }}
  let candles = '', vols = '';
  bars.forEach((b, i) => {{
    const x = xAt(i), col = b.c >= b.o ? '#dc2626' : '#16a34a';
    const yo = yP(b.o), yc = yP(b.c);
    candles += `<line x1="${{x}}" y1="${{yP(b.h)}}" x2="${{x}}" y2="${{yP(b.l)}}" stroke="${{col}}" stroke-width="1"/>`;
    candles += `<rect x="${{x-bw/2}}" y="${{Math.min(yo,yc)}}" width="${{bw}}" height="${{Math.max(1.2, Math.abs(yo-yc))}}" fill="${{col}}"/>`;
    const vh = (b.v / maxV) * (VB - PV - 8);
    vols += `<rect x="${{x-bw/2}}" y="${{VB - vh}}" width="${{bw}}" height="${{vh}}" fill="${{col}}" opacity="0.45"/>`;
  }});
  const maPath = (k, col) => {{
    let d = '';
    bars.forEach((b, i) => {{ if (b[k] != null) d += (d ? ' L ' : 'M ') + xAt(i).toFixed(1) + ' ' + yP(b[k]).toFixed(1); }});
    return d ? `<path d="${{d}}" fill="none" stroke="${{col}}" stroke-width="1.35"/>` : '';
  }};
  const dLabels = [0, Math.floor(bars.length/2), bars.length-1].map(i =>
    `<text x="${{xAt(i)}}" y="${{H-3}}" text-anchor="${{i===0?'start':(i===bars.length-1?'end':'middle')}}" font-size="9.5" fill="#94a3b8">${{bars[i].d}}</text>`
  ).join('');

  host.innerHTML = `<svg viewBox="0 0 ${{W}} ${{H}}">${{grid}}<line x1="${{PL}}" y1="${{PV}}" x2="${{W-PR}}" y2="${{PV}}" stroke="#e2e8f0" stroke-width="1"/>${{candles}}${{vols}}${{maPath('m5','#2563eb')}}${{maPath('m20','#d97706')}}${{maPath('m60','#7c3aed')}}${{dLabels}}<line id="kl-cx-${{sid}}" y1="${{PT}}" y2="${{VB}}" stroke="#64748b" stroke-dasharray="3,2" visibility="hidden"/></svg><div class="chart-tip" id="kl-tip-${{sid}}"></div>`;
  const svg = host.querySelector('svg'), tip = document.getElementById('kl-tip-' + sid), cx = document.getElementById('kl-cx-' + sid);
  const showTipAt = clientX => {{
    const rect = svg.getBoundingClientRect(), mx = (clientX - rect.left) / rect.width * W;
    const idx = Math.max(0, Math.min(bars.length - 1, Math.floor((mx - PL) / (W - PL - PR) * bars.length))), b = bars[idx];
    cx.setAttribute('x1', xAt(idx)); cx.setAttribute('x2', xAt(idx)); cx.setAttribute('visibility', 'visible');
    tip.style.display = 'block'; tip.innerHTML = `<b>${{b.d}}</b><br>开 ${{b.o}} 高 ${{b.h}}<br>低 ${{b.l}} 收 ${{b.c}}<br>MA20: ${{b.m20 ?? '—'}}`;
    const lp = (xAt(idx) / W) * 100; tip.style.left = lp > 58 ? `calc(${{lp}}% - 125px)` : `calc(${{lp}}% + 8px)`; tip.style.top = '10px';
  }};
  svg.addEventListener('mousemove', e => showTipAt(e.clientX));
  svg.addEventListener('touchstart', e => {{ if (e.touches[0]) showTipAt(e.touches[0].clientX); }}, {{ passive:true }});
  svg.addEventListener('touchmove', e => {{ if (e.touches[0]) showTipAt(e.touches[0].clientX); }}, {{ passive:true }});
  svg.addEventListener('mouseleave', () => {{ tip.style.display = 'none'; cx.setAttribute('visibility', 'hidden'); }});
}}

function renderValChart(sid, mode) {{
  const info = ((STOCK_DATA[sid] || {{}}).val || {{}})[mode];
  const host = document.getElementById('val-chart-' + sid), gauge = document.getElementById('val-gauge-' + sid), sub = document.getElementById('val-sub-' + sid);
  if (!host || !info || !info.series || info.series.length < 3) {{ if (host) host.innerHTML = '<div class="empty-tip">暂无足够历史估值序列</div>'; return; }}
  const pos = info.pct == null ? 50 : Math.max(1.5, Math.min(98.5, info.pct));
  if (gauge) gauge.innerHTML = `<div class="gauge-wrap"><span class="gauge-val">${{info.current}}</span><div class="gauge-track"><div class="seg seg-1"></div><div class="seg seg-2"></div><div class="seg seg-3"></div><div class="seg seg-4"></div><div class="gauge-needle" style="left:${{pos}}%"></div></div><span class="gauge-pct">${{info.pct}}%</span></div><span class="vg-meta">中位 ${{info.p50}} · 区间 ${{info.min}}~${{info.max}}</span>`;
  if (sub) sub.textContent = `${{info.start_date}} ~ ${{info.end_date}} (${{info.samples}}日)`;

  const ser = info.series, W = 480, H = 205, PL = 38, PR = 62, PT = 14, PB = 24;
  const ys = ser.map(p => p.v).concat([info.p20, info.p50, info.p80]);
  const minY = Math.min(...ys) * 0.94, maxY = Math.max(...ys) * 1.05;
  const xAt = i => PL + i / (ser.length - 1) * (W - PL - PR), yAt = v => PT + (maxY - v) / (maxY - minY) * (H - PT - PB);
  const path = ser.map((p, i) => `${{i===0?'M':'L'}} ${{xAt(i).toFixed(1)}} ${{yAt(p.v).toFixed(1)}}`).join(' ');
  const area = path + ` L ${{xAt(ser.length-1).toFixed(1)}} ${{H-PB}} L ${{xAt(0).toFixed(1)}} ${{H-PB}} Z`, last = ser[ser.length - 1];
  const band = (v, lbl, col) => {{ const y = yAt(v); return `<line x1="${{PL}}" y1="${{y}}" x2="${{W-PR}}" y2="${{y}}" stroke="${{col}}" stroke-dasharray="4,3" stroke-width="1"/><text x="${{PL-4}}" y="${{y+3}}" text-anchor="end" font-size="9" fill="${{col}}">${{v}}</text><text x="${{W-PR+5}}" y="${{y+3}}" text-anchor="start" font-size="8.8" font-weight="600" fill="${{col}}">${{lbl}}</text>`; }};
  host.innerHTML = `<svg viewBox="0 0 ${{W}} ${{H}}"><defs><linearGradient id="vg-${{sid}}" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#2563eb" stop-opacity="0.22"/><stop offset="100%" stop-color="#2563eb" stop-opacity="0.02"/></linearGradient></defs>${{band(info.p80,'P80高估线','#dc2626')}}${{band(info.p50,'P50中位','#d97706')}}${{band(info.p20,'P20低估线','#16a34a')}}<path d="${{area}}" fill="url(#vg-${{sid}})"/><path d="${{path}}" fill="none" stroke="#2563eb" stroke-width="2"/><circle cx="${{xAt(ser.length-1)}}" cy="${{yAt(last.v)}}" r="4" fill="#dc2626" stroke="#fff" stroke-width="1.5"/><text x="${{PL}}" y="${{H-6}}" font-size="9.5" fill="#94a3b8">${{ser[0].d}}</text><text x="${{W-PR}}" y="${{H-6}}" text-anchor="end" font-size="9.5" fill="#94a3b8">${{last.d}}</text></svg>`;
}}

function switchValChart(sid, mode, btn) {{ btn.parentElement.querySelectorAll('.mt-btn').forEach(b => b.classList.remove('active')); btn.classList.add('active'); renderValChart(sid, mode); }}

function renderFundFlowChart(sid) {{
  const host = document.getElementById('ff-chart-' + sid), ser = (STOCK_DATA[sid] || {{}}).ff || [];
  if (!host || ser.length < 2) return;
  const W = 320, H = 96, PT = 8, PB = 16, maxAbs = Math.max(...ser.map(x => Math.abs(x.main_net_wan)), 1), midY = PT + (H - PT - PB) / 2, halfH = (H - PT - PB) / 2 - 2, step = (W - 8) / ser.length, bw = Math.max(4, step * 0.65);
  const bars = ser.map((x, i) => {{ const v = x.main_net_wan, h = Math.max(1.5, Math.abs(v) / maxAbs * halfH); return `<rect x="${{4 + i*step + (step-bw)/2}}" y="${{v>=0?midY-h:midY}}" width="${{bw}}" height="${{h}}" fill="${{v>=0?'#ef4444':'#16a34a'}}" rx="1.5"><title>${{x.date}}: ${{v>0?'+':''}}${{v}}万</title></rect>`; }}).join('');
  host.innerHTML = `<svg viewBox="0 0 ${{W}} ${{H}}"><line x1="2" y1="${{midY}}" x2="${{W-2}}" y2="${{midY}}" stroke="#cbd5e1" stroke-width="1"/>${{bars}}<text x="4" y="${{H-3}}" font-size="8.5" fill="#94a3b8">${{ser[0].date.slice(5)}}</text><text x="${{W-4}}" y="${{H-3}}" text-anchor="end" font-size="8.5" fill="#94a3b8">${{ser[ser.length-1].date.slice(5)}}</text></svg>`;
}}

Object.keys(STOCK_DATA).forEach(sid => {{ renderKlineChart(sid); renderValChart(sid, 'pe'); renderFundFlowChart(sid); }});
</script>
</body>
</html>
"""


def run_generate_stocks():
    with open(IN_JSON, "r", encoding="utf-8") as f:
        data = json.load(f)
    with open(OUT_HTML, "w", encoding="utf-8") as f:
        f.write(build_stocks_html(data))
    print(f"✅ 自选股看板网页已生成: {OUT_HTML} (共 {len(data.get('stocks', []))} 只)")
    prompts = [build_stock_prompt(s, data["data_date"]) for s in data.get("stocks", [])]
    with open(OUT_PROMPT, "w", encoding="utf-8") as f:
        f.write("\n\n---\n\n".join(prompts))
    print(f"✅ 自选股复盘底稿已生成: {OUT_PROMPT}")


if __name__ == "__main__":
    run_generate_stocks()
