#!/usr/bin/env python3
"""
A股行业与指数估值周报 - 免费开源数据采集与历史百分位/权重计算模块
数据源（100% 免费、无需 API Key）：
1. 申万宏源研究 (via AKShare): 申万一级31行业周报/月报历史数据（PE、PB、股息率、流通市值、成交额占比、涨跌幅）
2. 雪球蛋卷基金公开估值接口: 宽基指数、行业主题、红利策略指数的 PE/PB/股息率/ROE 及历史百分位
"""

import os
import json
import time
import warnings
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import requests
import akshare as ak

warnings.filterwarnings("ignore")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)

SW_HISTORY_CSV = os.path.join(DATA_DIR, "sw_l1_history.csv")
PROCESSED_JSON = os.path.join(DATA_DIR, "latest_valuation_data.json")

# 申万一级行业估值方法映射：重资产/强周期/金融地产偏向 PB 估值法，消费/科技/制造偏向 PE 估值法
PB_METHOD_INDUSTRIES = {
    "银行", "非银金融", "房地产", "煤炭", "石油石化", "钢铁",
    "有色金属", "建筑装饰", "建筑材料", "交通运输", "基础化工",
    "公用事业", "环保", "农林牧渔"
}


def fetch_sw_monthly_one(date_str: str) -> pd.DataFrame | None:
    """抓取单个月末申万一级行业快照"""
    for attempt in range(3):
        try:
            df = ak.index_analysis_monthly_sw(symbol="一级行业", date=date_str)
            if df is not None and len(df) > 0:
                df = df.copy()
                df["query_date"] = date_str
                return df
        except Exception:
            time.sleep(0.5 * (attempt + 1))
    return None


def fetch_sw_weekly_one(date_str: str) -> pd.DataFrame | None:
    """抓取单个周末申万一级行业快照"""
    for attempt in range(3):
        try:
            df = ak.index_analysis_weekly_sw(symbol="一级行业", date=date_str)
            if df is not None and len(df) > 0:
                df = df.copy()
                df["query_date"] = date_str
                return df
        except Exception:
            time.sleep(0.5 * (attempt + 1))
    return None


def update_sw_history(years: int = 10) -> pd.DataFrame:
    """
    构建并增量更新申万一级行业近 N 年历史数据库（月频基准 + 最新周频）。
    首次运行抓取近10年约120个月度快照（并发约10-15秒）并缓存到本地 CSV；
    后续每周运行仅增量补充新增月份和最新一周数据（<2秒）。
    """
    print("[1/3] 获取申万一级行业可用日期序列...")
    month_dates_df = ak.index_analysis_week_month_sw(symbol="month")
    week_dates_df = ak.index_analysis_week_month_sw(symbol="week")

    latest_week_date = pd.to_datetime(week_dates_df["date"]).max()
    cutoff_date = latest_week_date - timedelta(days=365 * years)

    target_month_dates = (
        pd.to_datetime(month_dates_df["date"])
        .loc[lambda s: s >= cutoff_date]
        .dt.strftime("%Y%m%d")
        .tolist()
    )
    latest_week_str = latest_week_date.strftime("%Y%m%d")

    existing_df = pd.DataFrame()
    existing_dates = set()
    if os.path.exists(SW_HISTORY_CSV):
        existing_df = pd.read_csv(SW_HISTORY_CSV, dtype={"指数代码": str, "query_date": str})
        existing_dates = set(existing_df["query_date"].unique())
        print(f"      已加载本地缓存: {len(existing_df)} 条记录, {len(existing_dates)} 个历史截面")

    missing_months = [d for d in target_month_dates if d not in existing_dates]
    new_frames = []

    if missing_months:
        print(f"      需要增量抓取 {len(missing_months)} 个月度截面（并发加速中）...")
        with ThreadPoolExecutor(max_workers=6) as executor:
            futures = {executor.submit(fetch_sw_monthly_one, d): d for d in missing_months}
            done_cnt = 0
            for fut in as_completed(futures):
                res = fut.result()
                done_cnt += 1
                if res is not None:
                    new_frames.append(res)
                if done_cnt % 25 == 0 or done_cnt == len(missing_months):
                    print(f"      进度: {done_cnt}/{len(missing_months)}")

    # 总是获取最新一周的数据（覆盖或追加）
    print(f"      抓取最新一周 ({latest_week_str}) 申万一级行业全量数据...")
    latest_week_df = fetch_sw_weekly_one(latest_week_str)
    if latest_week_df is None or len(latest_week_df) == 0:
        raise RuntimeError(f"无法获取最新一周 ({latest_week_str}) 申万一级行业数据")

    # 合并并去重
    frames = [f for f in [existing_df, *new_frames] if f is not None and len(f) > 0]
    if frames:
        hist_df = pd.concat(frames, ignore_index=True)
    else:
        hist_df = pd.DataFrame()

    # 去掉旧的同日期记录再追加最新周
    if len(hist_df) > 0:
        hist_df = hist_df[hist_df["query_date"] != latest_week_str]
    hist_df = pd.concat([hist_df, latest_week_df], ignore_index=True)

    # 统一字段类型
    num_cols = ["收盘指数", "成交量", "涨跌幅", "换手率", "市盈率", "市净率", "均价", "成交额占比", "流通市值", "平均流通市值", "股息率"]
    for col in num_cols:
        if col in hist_df.columns:
            hist_df[col] = pd.to_numeric(hist_df[col], errors="coerce")

    hist_df["指数代码"] = hist_df["指数代码"].astype(str).str.strip()
    hist_df["指数名称"] = hist_df["指数名称"].astype(str).str.strip()
    hist_df["发布日期"] = pd.to_datetime(hist_df["发布日期"]).dt.strftime("%Y-%m-%d")

    # 去重并排序
    hist_df = hist_df.drop_duplicates(subset=["指数代码", "发布日期"], keep="last")
    hist_df = hist_df.sort_values(["发布日期", "指数代码"]).reset_index(drop=True)

    # 计算每个截面的全行业流通市值权重 (%)
    total_mcap = hist_df.groupby("发布日期")["流通市值"].transform("sum")
    hist_df["市值权重"] = np.where(total_mcap > 0, hist_df["流通市值"] / total_mcap * 100.0, np.nan)

    hist_df.to_csv(SW_HISTORY_CSV, index=False, encoding="utf-8-sig")
    print(f"      申万历史库已更新并保存: {len(hist_df)} 条记录, 覆盖 {hist_df['发布日期'].min()} ~ {hist_df['发布日期'].max()}")
    return hist_df


def classify_status(pct: float) -> tuple[str, str]:
    """
    将百分位 (0~100) 映射为四档估值状态（与参考图一致）：
    - [0, 20): 低估 (low)
    - [20, 40): 合理偏低 (mid_low)
    - [40, 80): 合理偏高 (mid_high)
    - [80, 100]: 高估 (high)
    """
    if pd.isna(pct):
        return "暂无", "unknown"
    if pct < 20:
        return "低估", "low"
    elif pct < 40:
        return "合理偏低", "mid_low"
    elif pct < 80:
        return "合理偏高", "mid_high"
    else:
        return "高估", "high"


def calc_percentile(series: pd.Series, current_val: float, filter_positive: bool = True) -> float:
    s = series.dropna()
    if filter_positive:
        s = s[s > 0]
    if len(s) < 5 or pd.isna(current_val) or (filter_positive and current_val <= 0):
        return np.nan
    return float((s <= current_val).mean() * 100.0)


def build_sw_summary(hist_df: pd.DataFrame) -> tuple[list[dict], dict]:
    """计算全部31个申万一级行业的估值百分位、历史权重变化与统计摘要"""
    print("[2/3] 计算申万31个一级行业估值百分位与历史权重...")
    latest_date = hist_df["发布日期"].max()
    latest_df = hist_df[hist_df["发布日期"] == latest_date].copy()

    # 寻找约1年前、3年前、5年前的历史截面日期用于权重对比
    all_dates = sorted(hist_df["发布日期"].unique())
    latest_dt = pd.to_datetime(latest_date)

    def nearest_date(years_ago: int) -> str | None:
        target = latest_dt - timedelta(days=365 * years_ago)
        diffs = [(abs((pd.to_datetime(d) - target).days), d) for d in all_dates]
        best_diff, best_d = min(diffs, key=lambda x: x[0])
        return best_d if best_diff <= 90 else None

    d_1y = nearest_date(1)
    d_3y = nearest_date(3)
    d_5y = nearest_date(5)

    w_1y_map = hist_df[hist_df["发布日期"] == d_1y].set_index("指数代码")["市值权重"].to_dict() if d_1y else {}
    w_3y_map = hist_df[hist_df["发布日期"] == d_3y].set_index("指数代码")["市值权重"].to_dict() if d_3y else {}
    w_5y_map = hist_df[hist_df["发布日期"] == d_5y].set_index("指数代码")["市值权重"].to_dict() if d_5y else {}

    rows = []
    for _, r in latest_df.iterrows():
        code = r["指数代码"]
        name = r["指数名称"]
        sub = hist_df[hist_df["指数代码"] == code]

        pe = float(r["市盈率"]) if pd.notna(r["市盈率"]) else np.nan
        pb = float(r["市净率"]) if pd.notna(r["市净率"]) else np.nan
        dy = float(r["股息率"]) if pd.notna(r["股息率"]) else np.nan
        weight_now = float(r["市值权重"]) if pd.notna(r["市值权重"]) else np.nan

        pe_pct = calc_percentile(sub["市盈率"], pe, filter_positive=True)
        pb_pct = calc_percentile(sub["市净率"], pb, filter_positive=True)
        # 股息率越高越便宜，所以股息率“便宜分位”或普通历史分位：保留标准历史分位（越高代表股息率高于历史多少时间）
        dy_pct = calc_percentile(sub["股息率"], dy, filter_positive=True)
        weight_pct = calc_percentile(sub["市值权重"], weight_now, filter_positive=True)

        pe_valid = sub["市盈率"].dropna()
        pe_valid = pe_valid[pe_valid > 0]
        pb_valid = sub["市净率"].dropna()
        pb_valid = pb_valid[pb_valid > 0]
        w_valid = sub["市值权重"].dropna()

        method = "PB" if name in PB_METHOD_INDUSTRIES else "PE"
        if method == "PB" or pd.isna(pe_pct):
            primary_metric = pb
            primary_pct = pb_pct
            primary_median = float(pb_valid.median()) if len(pb_valid) else np.nan
            primary_min = float(pb_valid.min()) if len(pb_valid) else np.nan
            primary_max = float(pb_valid.max()) if len(pb_valid) else np.nan
            method_used = "PB"
        else:
            primary_metric = pe
            primary_pct = pe_pct
            primary_median = float(pe_valid.median()) if len(pe_valid) else np.nan
            primary_min = float(pe_valid.min()) if len(pe_valid) else np.nan
            primary_max = float(pe_valid.max()) if len(pe_valid) else np.nan
            method_used = "PE"

        status_label, status_key = classify_status(primary_pct)

        w_avg_hist = float(w_valid.mean()) if len(w_valid) else np.nan
        w_1y = float(w_1y_map.get(code, np.nan))
        w_3y = float(w_3y_map.get(code, np.nan))
        w_5y = float(w_5y_map.get(code, np.nan))
        w_diff_hist = (weight_now - w_avg_hist) if pd.notna(weight_now) and pd.notna(w_avg_hist) else np.nan

        rows.append({
            "code": code,
            "name": name,
            "method": method_used,
            "primary_value": round(primary_metric, 2) if pd.notna(primary_metric) else None,
            "primary_pct": round(primary_pct, 1) if pd.notna(primary_pct) else None,
            "primary_median": round(primary_median, 2) if pd.notna(primary_median) else None,
            "primary_min": round(primary_min, 2) if pd.notna(primary_min) else None,
            "primary_max": round(primary_max, 2) if pd.notna(primary_max) else None,
            "status_label": status_label,
            "status_key": status_key,
            "pe": round(pe, 2) if pd.notna(pe) else None,
            "pe_pct": round(pe_pct, 1) if pd.notna(pe_pct) else None,
            "pb": round(pb, 2) if pd.notna(pb) else None,
            "pb_pct": round(pb_pct, 1) if pd.notna(pb_pct) else None,
            "dy": round(dy, 2) if pd.notna(dy) else None,
            "dy_pct": round(dy_pct, 1) if pd.notna(dy_pct) else None,
            "close": round(float(r["收盘指数"]), 2) if pd.notna(r["收盘指数"]) else None,
            "chg_pct": round(float(r["涨跌幅"]), 2) if pd.notna(r["涨跌幅"]) else None,
            "turnover_share": round(float(r["成交额占比"]), 2) if pd.notna(r["成交额占比"]) else None,
            "float_mcap_yi": round(float(r["流通市值"]), 1) if pd.notna(r["流通市值"]) else None,
            "weight_now": round(weight_now, 2) if pd.notna(weight_now) else None,
            "weight_avg_10y": round(w_avg_hist, 2) if pd.notna(w_avg_hist) else None,
            "weight_diff_10y": round(w_diff_hist, 2) if pd.notna(w_diff_hist) else None,
            "weight_1y": round(w_1y, 2) if pd.notna(w_1y) else None,
            "weight_3y": round(w_3y, 2) if pd.notna(w_3y) else None,
            "weight_5y": round(w_5y, 2) if pd.notna(w_5y) else None,
            "weight_pct": round(weight_pct, 1) if pd.notna(weight_pct) else None,
            "sample_count": int(len(sub)),
            "start_date": sub["发布日期"].min(),
        })

    # 默认按主估值百分位升序排列（最便宜的在最前，方便找低估机会）
    rows.sort(key=lambda x: (x["primary_pct"] is None, x["primary_pct"] if x["primary_pct"] is not None else 999))

    meta = {
        "latest_date": latest_date,
        "history_start": hist_df["发布日期"].min(),
        "total_snapshots": len(all_dates),
        "total_float_mcap_yi": round(float(latest_df["流通市值"].sum()), 1),
        "ref_dates": {"1y": d_1y, "3y": d_3y, "5y": d_5y},
    }
    return rows, meta


def fetch_danjuan_indices() -> tuple[list[dict], str]:
    """抓取雪球蛋卷免费公开指数估值表（宽基、红利策略、主题指数）"""
    print("[3/3] 抓取宽基指数与红利策略免费估值数据 (Danjuan API)...")
    url = "https://danjuanfunds.com/djapi/index_eva/dj"
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    r.raise_for_status()
    items = r.json().get("data", {}).get("items", [])

    # 分组：宽基指数 (ttype=1)、红利与策略指数 (ttype=2)、重点主题指数 (ttype=3)
    parsed = []
    latest_dt_str = ""
    for it in items:
        ts = it.get("ts")
        if ts and not latest_dt_str:
            latest_dt_str = datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d")

        pe = float(it.get("pe") or 0)
        pb = float(it.get("pb") or 0)
        pe_pct = float(it.get("pe_percentile") or 0) * 100.0
        pb_pct = float(it.get("pb_percentile") or 0) * 100.0
        dy = float(it.get("yeild") or 0) * 100.0
        roe = float(it.get("roe") or 0) * 100.0
        pb_flag = bool(it.get("pb_flag", False))
        ttype = str(it.get("ttype", "1"))
        name = it.get("name", "")
        code = it.get("index_code", "")

        # 确定估值方法
        if ttype == "2" and ("红利" in name or dy >= 3.8):
            method = "股息率"
            primary_val = dy
            # 仍用 PE 百分位作为综合贵贱温度（高百分位=贵），展示股息率数值
            primary_pct = pe_pct if pe > 0 else pb_pct
        elif pb_flag or pe <= 0:
            method = "PB"
            primary_val = pb
            primary_pct = pb_pct
        else:
            method = "PE"
            primary_val = pe
            primary_pct = pe_pct

        # 盈利收益率 E/P (%)
        ey = (100.0 / pe) if pe > 0 else None

        status_label, status_key = classify_status(primary_pct)

        category = {
            "1": "broad",      # 宽基指数
            "2": "strategy",   # 红利/策略指数
            "3": "theme",      # 细分主题指数
        }.get(ttype, "broad")

        parsed.append({
            "code": code,
            "name": name,
            "category": category,
            "method": method,
            "primary_value": round(primary_val, 2),
            "primary_pct": round(primary_pct, 1),
            "status_label": status_label,
            "status_key": status_key,
            "pe": round(pe, 2) if pe > 0 else None,
            "pe_pct": round(pe_pct, 1) if pe > 0 else None,
            "pb": round(pb, 2) if pb > 0 else None,
            "pb_pct": round(pb_pct, 1) if pb > 0 else None,
            "dy": round(dy, 2),
            "roe": round(roe, 1) if roe > 0 else None,
            "ey": round(ey, 2) if ey is not None else None,
            "dj_eva": it.get("eva_type", ""),
        })

    parsed.sort(key=lambda x: x["primary_pct"])
    print(f"      已获取 {len(parsed)} 个宽基/策略/主题指数 (数据日期: {latest_dt_str})")
    return parsed, latest_dt_str


def run_fetch() -> dict:
    hist_df = update_sw_history(years=10)
    sw_rows, sw_meta = build_sw_summary(hist_df)
    dj_rows, dj_date = fetch_danjuan_indices()

    # 汇总全市场估值分布（基于31个申万一级行业 + 核心宽基）
    sw_pe_rows = [r for r in sw_rows if r["method"] == "PE"]
    sw_pb_rows = [r for r in sw_rows if r["method"] == "PB"]
    broad_rows = [r for r in dj_rows if r["category"] == "broad"]
    strategy_rows = [r for r in dj_rows if r["category"] == "strategy"]
    theme_rows = [r for r in dj_rows if r["category"] == "theme"]

    # 统计全部申万31行业四档分布
    dist = {"low": 0, "mid_low": 0, "mid_high": 0, "high": 0}
    all_pcts = []
    for r in sw_rows:
        if r["status_key"] in dist:
            dist[r["status_key"]] += 1
        if r["primary_pct"] is not None:
            all_pcts.append(r["primary_pct"])

    market_median_pct = round(float(np.median(all_pcts)), 1) if all_pcts else 50.0
    market_mean_pct = round(float(np.mean(all_pcts)), 1) if all_pcts else 50.0
    market_status_label, market_status_key = classify_status(market_median_pct)

    # 核心大盘基准
    bench_codes = ["SH000300", "SH000905", "SH000852", "SZ399006", "SH000688", "SZ399317"]
    benchmarks = [r for r in broad_rows if r["code"] in bench_codes]

    payload = {
        "generated_at": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S"),
        "data_date": sw_meta["latest_date"],
        "danjuan_date": dj_date,
        "sw_meta": sw_meta,
        "market_summary": {
            "total_industries": len(sw_rows),
            "dist": dist,
            "median_pct": market_median_pct,
            "mean_pct": market_mean_pct,
            "status_label": market_status_label,
            "status_key": market_status_key,
        },
        "sections": {
            "broad_indices": broad_rows,
            "sw_pe_industries": sw_pe_rows,
            "sw_pb_industries": sw_pb_rows,
            "strategy_indices": strategy_rows,
            "theme_indices": theme_rows,
        },
        "sw_all": sw_rows,
        "benchmarks": benchmarks,
    }

    with open(PROCESSED_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"\n数据汇总完成！已写入 {PROCESSED_JSON}")
    print(f"全A 31个申万一级行业估值中位百分位: {market_median_pct}% ({market_status_label})")
    print(f"分布: 低估 {dist['low']} | 合理偏低 {dist['mid_low']} | 合理偏高 {dist['mid_high']} | 高估 {dist['high']}")
    return payload


if __name__ == "__main__":
    run_fetch()
