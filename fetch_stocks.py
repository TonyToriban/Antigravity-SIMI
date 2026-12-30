#!/usr/bin/env python3
"""
A股 & 港股自选个股每日跟踪看板 - 高可靠、低频智能缓存、公平归一化评分引擎
升级特性：
1. 单股容错隔离：任意 1 只抓取超时/失败不拖垮全局，自动回退上一日快照并标「数据延迟」。
2. 非空缓存保护：研报/公告/财报/一致预期/分红支持重试 + gb18030 解码 + 非空才覆盖，杜绝上游偶发空页清空数据。
3. 低频数据 5 天智能缓存：5 年历史估值/财报/分红超过 5 天或首次/强制时重拉，日常仅增量追加当日腾讯 PE/PB，提速 3-5 倍。
4. 公平归一化评分 + 风格权重：按实际可用维度折算 100 分（消除港股无资金流/净现比的打分偏差），支持 dividend / growth / cyclical 风格权重。
5. 今日异动与预警雷达：对比上一交易日计算 Δ评分、均线多空切换、MACD 金叉/死叉、近2日重点公告及自定义观察价/估值分位预警。
6. 节假日静默保护 & --refresh-industry-only 模式：与周报联动无缝同步。
"""

import os
import re
import sys
import json
import time
import math
import argparse
import warnings
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import requests
from bs4 import BeautifulSoup
import akshare as ak

warnings.filterwarnings("ignore")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
VAL_CACHE_DIR = os.path.join(DATA_DIR, "stocks_val_cache")
CACHE_META_PATH = os.path.join(VAL_CACHE_DIR, "cache_meta.json")
CONFIG_PATH = os.path.join(BASE_DIR, "stocks_config.json")
SW_DATA_JSON = os.path.join(DATA_DIR, "latest_valuation_data.json")
OUT_JSON = os.path.join(DATA_DIR, "stocks_daily_data.json")
HIST_CSV = os.path.join(DATA_DIR, "stocks_history.csv")

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(VAL_CACHE_DIR, exist_ok=True)

BJ_TZ = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"

LOW_FREQ_TTL_DAYS = 5

CATALYST_KEYWORDS = [
    "赎回", "转债", "分红", "派息", "股息", "回购", "增持", "减持", "好仓", "业绩",
    "快报", "预告", "核准", "投产", "并网", "电量", "中标", "重大", "季报", "年报",
    "重组", "收购", "订单", "卖空", "盈喜", "盈警", "配售", "供股",
]

# 投资风格权重配置（总计 100 分，缺失维度时自动按有效满分归一化）
STYLE_WEIGHTS = {
    "dividend": {"label": "红利防御", "val": 36.0, "tech": 18.0, "fin": 24.0, "ff": 12.0, "ind": 10.0},
    "growth":   {"label": "成长趋势", "val": 24.0, "tech": 28.0, "fin": 24.0, "ff": 14.0, "ind": 10.0},
    "cyclical": {"label": "周期装备", "val": 30.0, "tech": 24.0, "fin": 18.0, "ff": 14.0, "ind": 14.0},
    "balanced": {"label": "均衡配置", "val": 30.0, "tech": 25.0, "fin": 20.0, "ff": 15.0, "ind": 10.0},
}


def bj_now() -> datetime:
    return datetime.now(BJ_TZ)


def norm_code(raw: str, market: str = "a") -> str:
    digits = re.sub(r"\D", "", str(raw))
    if market == "hk":
        return digits.zfill(5)
    if len(digits) != 6:
        raise ValueError(f"无法识别的 A 股代码: {raw}")
    return digits


def detect_market(entry: dict) -> str:
    m = str(entry.get("market", "")).lower().strip()
    if m in ("hk", "a"):
        return m
    raw = str(entry.get("code", "")).lower().strip()
    if raw.startswith("hk") or raw.endswith(".hk"):
        return "hk"
    digits = re.sub(r"\D", "", raw)
    return "hk" if len(digits) <= 5 else "a"


def tencent_prefix(code: str, market: str = "a") -> str:
    if market == "hk":
        return "hk"
    c = norm_code(code, "a")
    if c.startswith("92"):
        return "bj"
    if c.startswith(("5", "6", "9")):
        return "sh"
    if c.startswith(("4", "8")):
        return "bj"
    return "sz"


def safe_float(val, default=None):
    if val is None or val == "" or val == "--" or val == "-":
        return default
    try:
        v = float(val)
        return default if (math.isnan(v) or math.isinf(v)) else v
    except Exception:
        return default


def classify_status(pct: float | None) -> tuple[str, str]:
    if pct is None or pd.isna(pct):
        return "暂无", "unknown"
    if pct < 20:
        return "低估", "low"
    if pct < 40:
        return "合理偏低", "mid_low"
    if pct < 80:
        return "合理偏高", "mid_high"
    return "高估", "high"


def load_cache_meta() -> dict:
    if os.path.exists(CACHE_META_PATH):
        try:
            with open(CACHE_META_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_cache_meta(meta: dict):
    with open(CACHE_META_PATH, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


def is_cache_fresh(meta: dict, key: str, ttl_days: int = LOW_FREQ_TTL_DAYS) -> bool:
    ts = meta.get(key)
    if not ts:
        return False
    try:
        last_dt = datetime.strptime(ts, "%Y-%m-%d").replace(tzinfo=BJ_TZ)
        return (bj_now() - last_dt).days < ttl_days
    except Exception:
        return False


def fetch_hkdcny() -> float:
    for url, mode in (
        ("https://qt.gtimg.cn/q=whHKDCNY", "tx"),
        ("https://hq.sinajs.cn/list=fx_shkdcny", "sina"),
    ):
        try:
            headers = {"User-Agent": UA}
            if mode == "sina":
                headers["Referer"] = "https://finance.sina.com.cn"
            r = requests.get(url, headers=headers, timeout=10)
            if mode == "tx":
                r.encoding = "gbk"
                rate = safe_float(r.text.split('"')[1].split("~")[3])
            else:
                rate = safe_float(r.text.split('"')[1].split(",")[1])
            if rate and 0.6 < rate < 1.3:
                return round(rate, 4)
        except Exception:
            pass
    return 0.86


def fetch_tencent_quote_a(code: str, hk_code: str | None = None) -> dict:
    c = norm_code(code, "a")
    sym = tencent_prefix(c, "a") + c
    query_syms = [sym]
    hk_sym = f"hk{norm_code(hk_code, 'hk')}" if hk_code else None
    if hk_sym:
        query_syms.append(hk_sym)

    last_err = None
    for attempt in range(3):
        try:
            r = requests.get(f"https://qt.gtimg.cn/q={','.join(query_syms)}", headers={"User-Agent": UA}, timeout=12)
            r.encoding = "gbk"
            parsed = {}
            for line in r.text.strip().split(";"):
                if "=" not in line or '"' not in line:
                    continue
                k = line.split("=")[0].split("_")[-1].strip()
                vals = line.split('"')[1].split("~")
                if len(vals) >= 53:
                    parsed[k] = vals
            if sym in parsed:
                break
        except Exception as e:
            last_err = e
            time.sleep(0.8 * (attempt + 1))
    else:
        raise RuntimeError(f"腾讯行情未返回 {sym}: {last_err}")

    v = parsed[sym]
    ts_raw = v[30] if len(v) > 30 else ""
    quote_date = f"{ts_raw[:4]}-{ts_raw[4:6]}-{ts_raw[6:8]}" if len(ts_raw) >= 8 else bj_now().strftime("%Y-%m-%d")
    quote_time = f"{ts_raw[8:10]}:{ts_raw[10:12]}:{ts_raw[12:14]}" if len(ts_raw) >= 14 else ""

    q = {
        "code": c,
        "market": "a",
        "symbol": sym,
        "currency": "¥",
        "unit_yi": "亿",
        "name": v[1].strip(),
        "price": safe_float(v[3], 0.0),
        "last_close": safe_float(v[4], 0.0),
        "open": safe_float(v[5], 0.0),
        "change_amt": safe_float(v[31], 0.0),
        "change_pct": safe_float(v[32], 0.0),
        "high": safe_float(v[33], 0.0),
        "low": safe_float(v[34], 0.0),
        "amount_yi": round(safe_float(v[37], 0.0) / 10000.0, 2),
        "turnover_pct": safe_float(v[38], 0.0),
        "pe_ttm": safe_float(v[39]),
        "amplitude_pct": safe_float(v[43], 0.0),
        "float_mcap_yi": safe_float(v[44], 0.0),
        "total_mcap_yi": safe_float(v[45], 0.0),
        "pb": safe_float(v[46]),
        "vol_ratio": safe_float(v[49]),
        "pe_static": safe_float(v[52]),
        "dividend_yield_pct": safe_float(v[64]) if len(v) > 64 else None,
        "high_52w": safe_float(v[67]) if len(v) > 67 else None,
        "low_52w": safe_float(v[68]) if len(v) > 68 else None,
        "quote_date": quote_date,
        "quote_time": quote_time,
        "is_stale": (safe_float(v[37], 0.0) == 0 and safe_float(v[3], 0.0) == safe_float(v[4], 0.0) and safe_float(v[3], 0.0) > 0),
    }

    ah_info = None
    if hk_sym and hk_sym in parsed:
        hv = parsed[hk_sym]
        hk_price = safe_float(hv[3])
        hk_chg = safe_float(hv[32])
        hk_pe = safe_float(hv[39])
        fx = fetch_hkdcny()
        if hk_price and hk_price > 0 and q["price"] and q["price"] > 0:
            hk_cny = hk_price * fx
            ah_info = {
                "hk_code": hk_sym[2:],
                "hk_name": hv[1].strip(),
                "hk_price_hkd": round(hk_price, 3),
                "hk_change_pct": round(hk_chg, 2) if hk_chg is not None else None,
                "hk_pe_ttm": round(hk_pe, 2) if hk_pe is not None else None,
                "hkdcny": fx,
                "hk_price_cny": round(hk_cny, 3),
                "ah_premium_pct": round((q["price"] / hk_cny - 1.0) * 100.0, 2),
            }
    q["ah_info"] = ah_info
    return q


def fetch_tencent_quote_hk(code: str) -> dict:
    c = norm_code(code, "hk")
    sym = f"hk{c}"
    last_err = None
    v = None
    for attempt in range(3):
        try:
            r = requests.get(f"https://qt.gtimg.cn/q={sym}", headers={"User-Agent": UA}, timeout=12)
            r.encoding = "gbk"
            if '"' in r.text:
                parts = r.text.split('"')[1].split("~")
                if len(parts) >= 60:
                    v = parts
                    break
        except Exception as e:
            last_err = e
            time.sleep(0.8 * (attempt + 1))
    if not v:
        raise RuntimeError(f"腾讯港股行情未返回 {sym}: {last_err}")

    ts_raw = v[30].strip()
    m_dt = re.match(r"(\d{4})/(\d{2})/(\d{2})\s+(\d{2}:\d{2}:\d{2})", ts_raw)
    quote_date = f"{m_dt.group(1)}-{m_dt.group(2)}-{m_dt.group(3)}" if m_dt else bj_now().strftime("%Y-%m-%d")
    quote_time = m_dt.group(4) if m_dt else ""

    return {
        "code": c,
        "market": "hk",
        "symbol": sym,
        "currency": "HK$",
        "unit_yi": "亿港元",
        "name": v[1].strip(),
        "price": safe_float(v[3], 0.0),
        "last_close": safe_float(v[4], 0.0),
        "open": safe_float(v[5], 0.0),
        "change_amt": safe_float(v[31], 0.0),
        "change_pct": safe_float(v[32], 0.0),
        "high": safe_float(v[33], 0.0),
        "low": safe_float(v[34], 0.0),
        "amount_yi": round(safe_float(v[37], 0.0) / 1e8, 2),
        "turnover_pct": safe_float(v[59], 0.0),
        "pe_ttm": safe_float(v[39]),
        "amplitude_pct": safe_float(v[43], 0.0),
        "float_mcap_yi": safe_float(v[44], 0.0),
        "total_mcap_yi": safe_float(v[45], 0.0),
        "pb": safe_float(v[58]),
        "vol_ratio": safe_float(v[50]),
        "pe_static": None,
        "dividend_yield_pct": safe_float(v[47]),
        "high_52w": safe_float(v[48]),
        "low_52w": safe_float(v[49]),
        "quote_date": quote_date,
        "quote_time": quote_time,
        "is_stale": (safe_float(v[37], 0.0) == 0 and safe_float(v[3], 0.0) == safe_float(v[4], 0.0) and safe_float(v[3], 0.0) > 0),
        "ah_info": None,
    }


def calc_chip_distribution(df: pd.DataFrame, lookback: int = 120) -> dict:
    sub = df.tail(lookback).copy().reset_index(drop=True)
    if len(sub) < 20:
        return {}
    low_min, high_max = float(sub["low"].min()), float(sub["high"].max())
    if high_max <= low_min:
        return {}

    bins = 150
    prices = np.linspace(low_min, high_max, bins)
    step = (high_max - low_min) / (bins - 1)
    chips = np.zeros(bins, dtype=float)
    vol_mean = float(sub["volume"].mean()) or 1.0

    for _, row in sub.iterrows():
        lo, hi, cl, vol = float(row["low"]), float(row["high"]), float(row["close"]), float(row["volume"])
        if vol <= 0:
            continue
        est_turn = min(0.25, max(0.002, (vol / vol_mean) * 0.012))
        avg_p = (lo + hi + 2 * cl) / 4.0
        chips *= (1.0 - est_turn)
        if hi <= lo:
            chips[int(np.clip(round((cl - low_min) / step), 0, bins - 1))] += est_turn
        else:
            dist = np.zeros(bins, dtype=float)
            mask = (prices >= lo) & (prices <= hi)
            if not mask.any():
                dist[int(np.clip(round((avg_p - low_min) / step), 0, bins - 1))] = 1.0
            else:
                left = (prices[mask] - lo) / max(1e-6, avg_p - lo)
                right = (hi - prices[mask]) / max(1e-6, hi - avg_p)
                tri = np.clip(np.where(prices[mask] <= avg_p, left, right), 0.0, None)
                s = tri.sum()
                dist[mask] = tri / s if s > 0 else 1.0 / mask.sum()
            chips += dist * est_turn

    total = chips.sum()
    if total <= 0:
        return {}
    chips /= total

    cur_price = float(sub["close"].iloc[-1])
    cdf = np.cumsum(chips)
    avg_cost = float(np.sum(prices * chips))
    q_p = lambda q: float(prices[min(int(np.searchsorted(cdf, q)), bins - 1)])
    p05, p95, p15, p85 = q_p(0.05), q_p(0.95), q_p(0.15), q_p(0.85)
    return {
        "profit_ratio_pct": round(float(chips[prices <= cur_price].sum() * 100.0), 1),
        "avg_cost": round(avg_cost, 3),
        "cost_diff_pct": round((cur_price / avg_cost - 1.0) * 100.0, 2),
        "peak_price": round(float(prices[int(np.argmax(chips))]), 3),
        "range_90": [round(p05, 3), round(p95, 3)],
        "range_70": [round(p15, 3), round(p85, 3)],
        "concentration_90_pct": round((p95 - p05) / max(1e-6, p95 + p05) * 100.0, 2),
        "concentration_70_pct": round((p85 - p15) / max(1e-6, p85 + p15) * 100.0, 2),
    }


def fetch_tencent_kline_and_technicals(code: str, market: str = "a", count: int = 320) -> tuple[dict, list[dict], dict]:
    c = norm_code(code, market)
    sym = tencent_prefix(c, market) + c
    endpoint = "hkfqkline" if market == "hk" else "fqkline"
    url = f"https://web.ifzq.gtimg.cn/appstock/app/{endpoint}/get?param={sym},day,,,{count},qfq"

    bars = []
    for attempt in range(3):
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=15)
            node = (r.json().get("data") or {}).get(sym) or {}
            bars = node.get("qfqday") or node.get("day") or []
            if len(bars) >= 30:
                break
        except Exception:
            time.sleep(0.8 * (attempt + 1))
    if len(bars) < 30:
        raise RuntimeError(f"腾讯 K 线数据不足: {sym} ({len(bars)} 条)")

    df = pd.DataFrame([
        {"date": b[0], "open": float(b[1]), "close": float(b[2]), "high": float(b[3]), "low": float(b[4]), "volume": float(b[5])}
        for b in bars if len(b) >= 6
    ]).sort_values("date").drop_duplicates("date").reset_index(drop=True)

    for n in (5, 10, 20, 60, 120, 250):
        df[f"ma{n}"] = df["close"].rolling(n).mean()

    ema12 = df["close"].ewm(span=12, adjust=False).mean()
    ema26 = df["close"].ewm(span=26, adjust=False).mean()
    df["dif"] = ema12 - ema26
    df["dea"] = df["dif"].ewm(span=9, adjust=False).mean()
    df["macd"] = (df["dif"] - df["dea"]) * 2.0

    delta = df["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    df["rsi14"] = 100.0 - (100.0 / (1.0 + gain / loss.replace(0, np.nan)))

    low9, high9 = df["low"].rolling(9).min(), df["high"].rolling(9).max()
    rsv = (df["close"] - low9) / (high9 - low9).replace(0, np.nan) * 100.0
    df["k"] = rsv.ewm(com=2, adjust=False).mean()
    df["d"] = df["k"].ewm(com=2, adjust=False).mean()
    df["j"] = 3.0 * df["k"] - 2.0 * df["d"]

    df["boll_mid"] = df["close"].rolling(20).mean()
    std20 = df["close"].rolling(20).std()
    df["boll_up"] = df["boll_mid"] + 2.0 * std20
    df["boll_low"] = df["boll_mid"] - 2.0 * std20

    prev_close = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()], axis=1).max(axis=1)
    df["atr14"] = tr.rolling(14).mean()

    last, prev = df.iloc[-1], df.iloc[-2]
    cur = float(last["close"])

    def pct_ret(n_bars: int):
        if len(df) > n_bars:
            base = float(df["close"].iloc[-1 - n_bars])
            return round((cur / base - 1.0) * 100.0, 2) if base > 0 else None
        return None

    cur_year = last["date"][:4]
    prev_year_rows = df[df["date"] < f"{cur_year}-01-01"]
    ytd_pct = round((cur / float(prev_year_rows["close"].iloc[-1]) - 1.0) * 100.0, 2) if len(prev_year_rows) > 0 else None

    w52 = df.tail(250)
    hi_52, lo_52 = float(w52["high"].max()), float(w52["low"].min())
    pos_52 = round((cur - lo_52) / max(1e-6, hi_52 - lo_52) * 100.0, 1)

    ma5, ma10, ma20, ma60 = last["ma5"], last["ma10"], last["ma20"], last["ma60"]
    if all(pd.notna([ma5, ma10, ma20, ma60])):
        if ma5 > ma10 > ma20 > ma60:
            ma_align, ma_align_key = "多头排列", "bull"
        elif ma5 < ma10 < ma20 < ma60:
            ma_align, ma_align_key = "空头排列", "bear"
        elif cur >= ma20 and ma20 >= ma60:
            ma_align, ma_align_key = "偏多震荡", "mid_bull"
        elif cur < ma20 and cur < ma60:
            ma_align, ma_align_key = "偏弱调整", "mid_bear"
        else:
            ma_align, ma_align_key = "均线交织", "neutral"
    else:
        ma_align, ma_align_key = "样本不足", "neutral"

    dif, dea, macd_val = float(last["dif"]), float(last["dea"]), float(last["macd"])
    prev_dif, prev_dea = float(prev["dif"]), float(prev["dea"])
    if prev_dif <= prev_dea and dif > dea:
        macd_signal = "刚刚金叉"
    elif prev_dif >= prev_dea and dif < dea:
        macd_signal = "刚刚死叉"
    elif dif > dea and dif > 0:
        macd_signal = "水上多头"
    elif dif > dea:
        macd_signal = "水下金叉"
    elif dif < dea and dif < 0:
        macd_signal = "水下空头"
    else:
        macd_signal = "高位死叉"

    r3 = lambda x: round(float(x), 3) if pd.notna(x) else None
    r2 = lambda x: round(float(x), 2) if pd.notna(x) else None
    bias = lambda m: round((cur / float(m) - 1.0) * 100.0, 2) if pd.notna(m) and float(m) > 0 else None

    boll_pct_b = None
    if pd.notna(last["boll_up"]) and pd.notna(last["boll_low"]) and (last["boll_up"] - last["boll_low"]) > 0:
        boll_pct_b = round(float((cur - last["boll_low"]) / (last["boll_up"] - last["boll_low"]) * 100.0), 1)

    tech = {
        "kline_last_date": str(last["date"]),
        "ret_5d_pct": pct_ret(5), "ret_10d_pct": pct_ret(10), "ret_20d_pct": pct_ret(20),
        "ret_60d_pct": pct_ret(60), "ret_ytd_pct": ytd_pct,
        "high_52w": r3(hi_52), "low_52w": r3(lo_52), "pos_52w_pct": pos_52,
        "ma5": r3(last["ma5"]), "ma10": r3(last["ma10"]), "ma20": r3(last["ma20"]),
        "ma60": r3(last["ma60"]), "ma120": r3(last["ma120"]), "ma250": r3(last["ma250"]),
        "bias_ma5": bias(last["ma5"]), "bias_ma20": bias(last["ma20"]), "bias_ma60": bias(last["ma60"]),
        "ma_align": ma_align, "ma_align_key": ma_align_key,
        "dif": round(dif, 4), "dea": round(dea, 4), "macd": round(macd_val, 4), "macd_signal": macd_signal,
        "rsi14": r2(last["rsi14"]), "kdj_k": r2(last["k"]), "kdj_d": r2(last["d"]), "kdj_j": r2(last["j"]),
        "boll_up": r3(last["boll_up"]), "boll_mid": r3(last["boll_mid"]), "boll_low": r3(last["boll_low"]), "boll_pct_b": boll_pct_b,
        "atr14": r3(last["atr14"]),
        "support_20d": r3(df.tail(20)["low"].min()), "resistance_20d": r3(df.tail(20)["high"].max()),
        "support_60d": r3(df.tail(60)["low"].min()), "resistance_60d": r3(df.tail(60)["high"].max()),
        "vol_5v20_ratio": round(float(df["volume"].tail(5).mean()) / max(1e-6, float(df["volume"].tail(20).mean())), 2),
        "vol_unit": "股" if (market == "hk" or c.startswith(("688", "689"))) else "手",
    }
    chart_bars = [
        {"d": row["date"], "o": round(float(row["open"]), 3), "h": round(float(row["high"]), 3), "l": round(float(row["low"]), 3),
         "c": round(float(row["close"]), 3), "v": round(float(row["volume"]), 0),
         "m5": r3(row["ma5"]), "m20": r3(row["ma20"]), "m60": r3(row["ma60"])}
        for _, row in df.tail(120).iterrows()
    ]
    return tech, chart_bars, calc_chip_distribution(df, lookback=120)


def fetch_tencent_fund_flow(code: str, market: str = "a", days: int = 30) -> dict:
    if market == "hk":
        return {"available": False, "reason": "港股暂不提供腾讯口径逐日主力四档资金流"}
    c = norm_code(code, "a")
    if tencent_prefix(c, "a") == "bj":
        return {"available": False, "reason": "腾讯资金流暂不含北交所"}
    sym = tencent_prefix(c, "a") + c
    for attempt in range(2):
        try:
            r = requests.get(
                "https://proxy.finance.qq.com/cgi/cgi-bin/fundflow/hsfundtab",
                params={"code": sym, "type": "historyFundFlow,todayFundFlow,fiveDayFundFlow", "klineNeedDay": days},
                headers={"User-Agent": UA, "Referer": "https://gu.qq.com/"}, timeout=12,
            )
            data = (r.json() or {}).get("data") or {}
            hist = (data.get("historyFundFlow") or {}).get("oneDayKlineList") or []
            today = data.get("todayFundFlow") or {}
            if not hist:
                continue
            series = [{"date": it.get("date"), "main_net_wan": round(safe_float(it.get("mainNetIn"), 0.0) / 1e4, 1), "price": safe_float(it.get("price"))} for it in hist]
            streak = 0
            last_sign = 1 if series[-1]["main_net_wan"] >= 0 else -1
            for s in reversed(series):
                if (1 if s["main_net_wan"] >= 0 else -1) == last_sign:
                    streak += last_sign
                else:
                    break
            sum_last = lambda n: round(sum(x["main_net_wan"] for x in series[-n:]), 1)
            return {
                "available": True,
                "last_date": series[-1]["date"],
                "today_main_wan": round(safe_float(today.get("mainNetIn"), series[-1]["main_net_wan"] * 1e4) / 1e4, 1),
                "today_super_wan": round(safe_float(today.get("superFlow"), 0.0) / 1e4, 1),
                "today_big_wan": round(safe_float(today.get("bigFlow"), 0.0) / 1e4, 1),
                "today_normal_wan": round(safe_float(today.get("normalFlow"), 0.0) / 1e4, 1),
                "today_small_wan": round(safe_float(today.get("smallFlow"), 0.0) / 1e4, 1),
                "sum_5d_wan": sum_last(5), "sum_10d_wan": sum_last(10), "sum_20d_wan": sum_last(20),
                "streak_days": streak,
                "summary_text": ((today.get("summary") or {}).get("s0") or ""),
                "series_20d": series[-20:],
            }
        except Exception:
            time.sleep(0.5)
    return {"available": False, "reason": "暂无资金流数据"}


def fetch_tencent_boards(code: str, market: str = "a") -> dict:
    c = norm_code(code, market)
    if market == "a" and tencent_prefix(c, "a") == "bj":
        return {"industries": [], "concepts": [], "area": ""}
    sym = tencent_prefix(c, market) + c
    try:
        r = requests.get(
            "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/stockinfo/plateNew",
            params={"code": sym, "app": "wzq", "zdf": "1"},
            headers={"User-Agent": UA, "Referer": "https://gu.qq.com/"}, timeout=10,
        )
        data = (r.json() or {}).get("data") or {}
        if "name" in data and not isinstance(data.get("industry"), list):
            return {"industries": [{"name": data["name"], "chg_pct": safe_float(data.get("zdf"))}], "concepts": [], "area": "香港/港股"}
        industries = [{"name": x.get("name"), "chg_pct": safe_float(x.get("zdf"))} for x in (data.get("industry") or data.get("plate") or []) if x.get("name")]
        concepts = [{"name": x.get("name"), "chg_pct": safe_float(x.get("zdf"))} for x in (data.get("concept") or [])[:12] if x.get("name")]
        areas = [x.get("name") for x in (data.get("area") or []) if x.get("name")]
        return {"industries": industries, "concepts": concepts, "area": areas[0] if areas else ""}
    except Exception:
        return {"industries": [], "concepts": [], "area": ""}


def _load_or_update_val_series(code: str, market: str, indicator: str, quote_date: str, cur_val: float | None, cache_meta: dict, force_full: bool = False) -> pd.DataFrame:
    c = norm_code(code, market)
    tag = "pe" if "市盈率" in indicator else "pb"
    prefix = "hk_" if market == "hk" else ""
    cache_file = os.path.join(VAL_CACHE_DIR, f"{prefix}{c}_{tag}_5y.csv")
    meta_key = f"val_{prefix}{c}_{tag}"

    old_df = pd.DataFrame(columns=["date", "value"])
    if os.path.exists(cache_file):
        try:
            old_df = pd.read_csv(cache_file)
            old_df["date"] = pd.to_datetime(old_df["date"]).dt.strftime("%Y-%m-%d")
            old_df["value"] = pd.to_numeric(old_df["value"], errors="coerce")
        except Exception:
            old_df = pd.DataFrame(columns=["date", "value"])

    need_remote = force_full or len(old_df) < 100 or not is_cache_fresh(cache_meta, meta_key)
    new_df = pd.DataFrame(columns=["date", "value"])
    if need_remote:
        fn = ak.stock_hk_valuation_baidu if market == "hk" else ak.stock_zh_valuation_baidu
        for attempt in range(3):
            try:
                df = fn(symbol=c, indicator=indicator, period="近五年")
                if df is not None and len(df) > 0:
                    new_df = pd.DataFrame({
                        "date": pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d"),
                        "value": pd.to_numeric(df["value"], errors="coerce"),
                    }).dropna()
                    cache_meta[meta_key] = bj_now().strftime("%Y-%m-%d")
                    break
            except Exception as e:
                if attempt == 2:
                    print(f"      [WARN] 百度估值({market}/{tag})拉取失败，复用本地缓存: {e}")
                else:
                    time.sleep(0.8 * (attempt + 1))

    frames = [f for f in [old_df, new_df] if len(f) > 0]
    merged = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["date", "value"])
    if cur_val is not None and cur_val > 0 and quote_date:
        if len(merged) == 0 or quote_date >= str(merged["date"].max()):
            merged = pd.concat([merged, pd.DataFrame([{"date": quote_date, "value": float(cur_val)}])], ignore_index=True)

    if len(merged) > 0:
        merged = merged.dropna().drop_duplicates("date", keep="last").sort_values("date")
        cutoff = (bj_now() - timedelta(days=int(365 * 5.2))).strftime("%Y-%m-%d")
        merged = merged[merged["date"] >= cutoff].reset_index(drop=True)
        merged.to_csv(cache_file, index=False)
    return merged


def _summarize_val_series(df: pd.DataFrame, cur_val: float | None) -> dict:
    if len(df) < 5:
        return {"pct": None, "status_label": "暂无", "status_key": "unknown", "series": []}
    pos_df = df[df["value"] > 0].copy()
    if len(pos_df) < 5:
        return {"pct": None, "status_label": "暂无", "status_key": "unknown", "series": []}
    val_now = float(cur_val) if (cur_val is not None and cur_val > 0) else float(pos_df["value"].iloc[-1])
    pct = round(float((pos_df["value"] <= val_now).mean() * 100.0), 1)
    status_label, status_key = classify_status(pct)

    step = max(1, len(pos_df) // 120)
    sampled = pos_df.iloc[::step].copy()
    if sampled["date"].iloc[-1] != pos_df["date"].iloc[-1]:
        sampled = pd.concat([sampled, pos_df.tail(1)], ignore_index=True)

    return {
        "current": round(val_now, 2),
        "pct": pct, "status_label": status_label, "status_key": status_key,
        "p20": round(float(pos_df["value"].quantile(0.20)), 2),
        "p50": round(float(pos_df["value"].quantile(0.50)), 2),
        "p80": round(float(pos_df["value"].quantile(0.80)), 2),
        "min": round(float(pos_df["value"].min()), 2),
        "max": round(float(pos_df["value"].max()), 2),
        "start_date": str(pos_df["date"].iloc[0]),
        "end_date": str(pos_df["date"].iloc[-1]),
        "samples": int(len(pos_df)),
        "series": [{"d": r["date"], "v": round(float(r["value"]), 2)} for _, r in sampled.iterrows()],
    }


def fetch_valuation_5y(code: str, market: str, quote: dict, cache_meta: dict, force_full: bool = False) -> dict:
    pe_df = _load_or_update_val_series(code, market, "市盈率(TTM)", quote["quote_date"], quote.get("pe_ttm"), cache_meta, force_full)
    pb_df = _load_or_update_val_series(code, market, "市净率", quote["quote_date"], quote.get("pb"), cache_meta, force_full)
    return {"pe": _summarize_val_series(pe_df, quote.get("pe_ttm")), "pb": _summarize_val_series(pb_df, quote.get("pb"))}


def fetch_ths_consensus(code: str, market: str, cur_price: float) -> dict:
    if market == "hk" or tencent_prefix(code, "a") == "bj":
        return {"available": False}
    for attempt in range(2):
        try:
            r = requests.get(f"https://basic.10jqka.com.cn/{norm_code(code, 'a')}/worth.html", headers={"User-Agent": UA}, timeout=12)
            r.encoding = "gb18030"
            soup = BeautifulSoup(r.text, "lxml")
            eps_rows, np_rows, inst_rows = [], [], []
            for tbl in soup.find_all("table"):
                trs = tbl.find_all("tr")
                if len(trs) < 2:
                    continue
                head = " ".join(c.get_text(strip=True) for c in trs[0].find_all(["th", "td"]))
                if "年度" in head and "预测机构数" in head and "均值" in head:
                    parsed_rows = []
                    for tr in trs[1:]:
                        tds = [td.get_text(strip=True) for td in tr.find_all(["th", "td"])]
                        if len(tds) >= 5 and re.fullmatch(r"20\d{2}", tds[0]):
                            parsed_rows.append({"year": tds[0], "count": int(safe_float(tds[1], 0)), "min": safe_float(tds[2]), "avg": safe_float(tds[3]), "max": safe_float(tds[4])})
                    if not eps_rows and parsed_rows and (parsed_rows[0]["avg"] or 0) < 30:
                        eps_rows = parsed_rows
                    elif not np_rows and parsed_rows:
                        np_rows = parsed_rows
                elif "机构名称" in head and "研究员" in head and not inst_rows:
                    for tr in trs[2:8]:
                        tds = [td.get_text(strip=True) for td in tr.find_all(["th", "td"])]
                        if len(tds) >= 8:
                            inst_rows.append({"inst": tds[0], "analyst": tds[1], "eps": [tds[2], tds[3], tds[4]], "np": [tds[5], tds[6], tds[7]], "date": tds[8] if len(tds) > 8 else ""})
            if not eps_rows:
                continue
            np_map = {x["year"]: x for x in np_rows}
            summary = []
            for idx, er in enumerate(eps_rows):
                f_pe = round(cur_price / er["avg"], 2) if (er["avg"] and er["avg"] > 0 and cur_price > 0) else None
                yoy = round((er["avg"] / eps_rows[idx - 1]["avg"] - 1.0) * 100.0, 1) if (idx > 0 and eps_rows[idx - 1]["avg"] and eps_rows[idx - 1]["avg"] > 0 and er["avg"]) else None
                summary.append({"year": er["year"], "inst_count": er["count"], "eps_min": er["min"], "eps_avg": er["avg"], "eps_max": er["max"], "eps_yoy_pct": yoy, "forward_pe": f_pe, "np_avg_yi": np_map.get(er["year"], {}).get("avg")})
            cagr, peg = None, None
            if len(summary) >= 3 and summary[0]["eps_avg"] and summary[2]["eps_avg"] and summary[0]["eps_avg"] > 0:
                cagr = round(((summary[2]["eps_avg"] / summary[0]["eps_avg"]) ** 0.5 - 1.0) * 100.0, 1)
                if cagr > 0 and summary[0]["forward_pe"]:
                    peg = round(summary[0]["forward_pe"] / cagr, 2)
            return {"available": True, "summary": summary, "eps_2y_cagr_pct": cagr, "peg": peg, "institutions": inst_rows}
        except Exception:
            time.sleep(0.6)
    return {"available": False}


def fetch_sina_financials_cached(code: str, cache_meta: dict, force_full: bool = False) -> dict:
    c = norm_code(code, "a")
    cache_file = os.path.join(VAL_CACHE_DIR, f"a_{c}_fin.json")
    meta_key = f"fin_a_{c}"
    if not force_full and os.path.exists(cache_file) and is_cache_fresh(cache_meta, meta_key):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("available") and cached.get("periods"):
                return cached
        except Exception:
            pass

    for attempt in range(2):
        try:
            df = ak.stock_financial_abstract(symbol=c)
            if df is None or len(df) == 0:
                continue
            date_cols = sorted([col for col in df.columns if re.fullmatch(r"\d{8}", str(col))], reverse=True)
            recent_cols = date_cols[:4]
            for col in date_cols[4:]:
                if len(recent_cols) >= 6:
                    break
                if col.endswith("1231") and col not in recent_cols:
                    recent_cols.append(col)
            recent_cols = sorted(set(recent_cols), reverse=True)[:6]

            def get_row(keyword_exact: str, section: str | None = None):
                sub = df[df["指标"] == keyword_exact]
                if section:
                    s2 = sub[sub["选项"] == section]
                    if len(s2) > 0:
                        sub = s2
                return sub.iloc[0] if len(sub) > 0 else None

            metrics_def = [
                ("rev_yi", "营业总收入", "常用指标", 1e8), ("rev_yoy", "营业总收入增长率", "成长能力", 1.0),
                ("np_yi", "归母净利润", "常用指标", 1e8), ("np_yoy", "归属母公司净利润增长率", "成长能力", 1.0),
                ("deduct_np_yi", "扣非净利润", "常用指标", 1e8), ("ocf_yi", "经营现金流量净额", "常用指标", 1e8),
                ("roe", "净资产收益率(ROE)", "常用指标", 1.0), ("gross_margin", "毛利率", "常用指标", 1.0),
                ("net_margin", "销售净利率", "常用指标", 1.0), ("debt_ratio", "资产负债率", "常用指标", 1.0),
                ("eps", "基本每股收益", "常用指标", 1.0), ("bvps", "每股净资产", "常用指标", 1.0),
                ("ocf_to_np", "经营活动净现金/归属母公司的净利润", "收益质量", 1.0),
            ]
            row_map = {k: get_row(name, sec) for k, name, sec, _ in metrics_def}
            periods = []
            for dc in recent_cols:
                label = f"{dc[:4]}" + ("年报" if dc.endswith("1231") else ("Q3" if dc.endswith("0930") else ("中报" if dc.endswith("0630") else "Q1")))
                rec = {"period": f"{dc[:4]}-{dc[4:6]}-{dc[6:]}", "label": label}
                for k, _, _, div in metrics_def:
                    r_obj = row_map.get(k)
                    val = safe_float(r_obj[dc]) if r_obj is not None else None
                    rec[k] = round(val / div, 2) if val is not None else None
                periods.append(rec)
            res = {"available": True, "source": "新浪财经", "periods": periods}
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=2)
            cache_meta[meta_key] = bj_now().strftime("%Y-%m-%d")
            return res
        except Exception:
            time.sleep(0.6)

    if os.path.exists(cache_file):
        with open(cache_file, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"available": False}


def fetch_hk_financials_cached(code: str, cache_meta: dict, force_full: bool = False) -> dict:
    c = norm_code(code, "hk")
    cache_file = os.path.join(VAL_CACHE_DIR, f"hk_{c}_fin.json")
    meta_key = f"fin_hk_{c}"
    if not force_full and os.path.exists(cache_file) and is_cache_fresh(cache_meta, meta_key):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("available") and cached.get("periods"):
                return cached
        except Exception:
            pass

    for attempt in range(2):
        try:
            df = ak.stock_financial_hk_analysis_indicator_em(symbol=c, indicator="报告期")
            if df is not None and len(df) > 0:
                periods = []
                for _, r in df.head(6).iterrows():
                    dt_s = str(r.get("REPORT_DATE", ""))[:10]
                    label = f"{dt_s[:4]}" + ("年报" if dt_s.endswith("12-31") else ("中报" if dt_s.endswith("06-30") else ("Q3" if dt_s.endswith("09-30") else "Q1")))
                    rev, np_v, ocf_ps = safe_float(r.get("OPERATE_INCOME")), safe_float(r.get("HOLDER_PROFIT")), safe_float(r.get("PER_NETCASH_OPERATE"))
                    periods.append({
                        "period": dt_s, "label": label,
                        "rev_yi": round(rev / 1e8, 2) if rev is not None else None,
                        "rev_yoy": round(safe_float(r.get("OPERATE_INCOME_YOY")), 2) if safe_float(r.get("OPERATE_INCOME_YOY")) is not None else None,
                        "np_yi": round(np_v / 1e8, 2) if np_v is not None else None,
                        "np_yoy": round(safe_float(r.get("HOLDER_PROFIT_YOY")), 2) if safe_float(r.get("HOLDER_PROFIT_YOY")) is not None else None,
                        "deduct_np_yi": None, "ocf_yi": None,
                        "ocf_ps": round(ocf_ps, 2) if ocf_ps is not None else None,
                        "roe": round(safe_float(r.get("ROE_AVG")), 2) if safe_float(r.get("ROE_AVG")) is not None else None,
                        "gross_margin": round(safe_float(r.get("GROSS_PROFIT_RATIO")), 2) if safe_float(r.get("GROSS_PROFIT_RATIO")) is not None else None,
                        "net_margin": round(safe_float(r.get("NET_PROFIT_RATIO")), 2) if safe_float(r.get("NET_PROFIT_RATIO")) is not None else None,
                        "debt_ratio": round(safe_float(r.get("DEBT_ASSET_RATIO")), 2) if safe_float(r.get("DEBT_ASSET_RATIO")) is not None else None,
                        "eps": round(safe_float(r.get("BASIC_EPS")), 3) if safe_float(r.get("BASIC_EPS")) is not None else None,
                        "bvps": round(safe_float(r.get("BPS")), 2) if safe_float(r.get("BPS")) is not None else None,
                        "ocf_to_np": None,
                    })
                res = {"available": True, "source": "东方财富(港股)", "periods": periods}
                with open(cache_file, "w", encoding="utf-8") as f:
                    json.dump(res, f, ensure_ascii=False, indent=2)
                cache_meta[meta_key] = bj_now().strftime("%Y-%m-%d")
                return res
        except Exception as e:
            if attempt == 1:
                print(f"      [WARN] 港股财报拉取失败，复用本地缓存: {e}")
            time.sleep(0.6)

    if os.path.exists(cache_file):
        with open(cache_file, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"available": False}


def fetch_cninfo_dividends_cached(code: str, cache_meta: dict, force_full: bool = False) -> list[dict]:
    c = norm_code(code, "a")
    cache_file = os.path.join(VAL_CACHE_DIR, f"a_{c}_div.json")
    meta_key = f"div_a_{c}"
    if not force_full and os.path.exists(cache_file) and is_cache_fresh(cache_meta, meta_key):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached:
                return cached
        except Exception:
            pass

    for attempt in range(2):
        try:
            df = ak.stock_dividend_cninfo(symbol=c)
            if df is not None and len(df) > 0:
                df = df.sort_values("报告时间", ascending=True).tail(8)
                out = []
                for _, r in df.iterrows():
                    per_10 = safe_float(r.get("派息比例"))
                    if per_10 is None or per_10 <= 0:
                        continue
                    out.append({"report": str(r.get("报告时间", "")), "display_val": round(per_10, 2), "unit_label": "历年每10股现金分红（元，含税）", "ex_date": str(r.get("除权日", "")), "desc": str(r.get("实施方案分红说明", ""))})
                if out:
                    with open(cache_file, "w", encoding="utf-8") as f:
                        json.dump(out, f, ensure_ascii=False, indent=2)
                    cache_meta[meta_key] = bj_now().strftime("%Y-%m-%d")
                    return out
        except Exception:
            time.sleep(0.5)

    if os.path.exists(cache_file):
        with open(cache_file, "r", encoding="utf-8") as f:
            return json.load(f)
    return []


def fetch_hk_dividends_cached(code: str, cache_meta: dict, force_full: bool = False) -> list[dict]:
    c = norm_code(code, "hk")
    cache_file = os.path.join(VAL_CACHE_DIR, f"hk_{c}_div.json")
    meta_key = f"div_hk_{c}"
    if not force_full and os.path.exists(cache_file) and is_cache_fresh(cache_meta, meta_key):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached:
                return cached
        except Exception:
            pass

    for attempt in range(2):
        try:
            df = ak.stock_hk_dividend_payout_em(symbol=c)
            if df is not None and len(df) > 0:
                by_yr = {}
                for _, r in df.iterrows():
                    yr = str(r.get("财政年度", "")).strip()
                    plan = str(r.get("分红方案", ""))
                    if not re.fullmatch(r"\d{4}", yr) or "派" not in plan:
                        continue
                    m_hk = re.search(r"港币([\d.]+)元", plan)
                    m_rmb = re.search(r"人民币([\d.]+)元", plan)
                    amt = float(m_hk.group(1)) if m_hk else (float(m_rmb.group(1)) if m_rmb else 0.0)
                    if amt <= 0:
                        continue
                    if yr not in by_yr:
                        by_yr[yr] = {"amt": 0.0, "ex_date": str(r.get("除净日", "")), "desc": plan, "has_hkd": bool(m_hk)}
                    by_yr[yr]["amt"] += amt
                if by_yr:
                    years = sorted(by_yr.keys())[-8:]
                    out = [
                        {"report": f"{y}财年", "display_val": round(by_yr[y]["amt"], 3),
                         "unit_label": "历年每股累计派息（港元）" if by_yr[y]["has_hkd"] else "历年每股累计派息（元）",
                         "ex_date": by_yr[y]["ex_date"], "desc": by_yr[y]["desc"]}
                        for y in years
                    ]
                    with open(cache_file, "w", encoding="utf-8") as f:
                        json.dump(out, f, ensure_ascii=False, indent=2)
                    cache_meta[meta_key] = bj_now().strftime("%Y-%m-%d")
                    return out
        except Exception as e:
            if attempt == 1:
                print(f"      [WARN] 港股分红拉取失败，复用本地缓存: {e}")
            time.sleep(0.5)

    if os.path.exists(cache_file):
        with open(cache_file, "r", encoding="utf-8") as f:
            return json.load(f)
    return []


def fetch_sina_reports(code: str, limit: int = 8) -> list[dict]:
    """抓取新浪券商研报（3次重试 + gb18030 防生僻字解码失败）"""
    c = norm_code(code, "a")
    url = f"https://stock.finance.sina.com.cn/stock/go.php/vReport_List/kind/search/index.phtml?symbol={c}&t1=all"
    for attempt in range(3):
        try:
            r = requests.get(url, headers={"User-Agent": UA, "Referer": "https://stock.finance.sina.com.cn/"}, timeout=12)
            text = r.content.decode("gb18030", errors="ignore")
            soup = BeautifulSoup(text, "lxml")
            out = []
            for tr in soup.select("table tr")[2:]:
                tds = [td.get_text(strip=True) for td in tr.find_all("td")]
                if len(tds) < 5 or not tds[0].isdigit():
                    continue
                a = tr.find("a", href=True)
                href = a["href"] if a else ""
                if href.startswith("//"):
                    href = "https:" + href
                out.append({"title": (a.get("title") or tds[1]).strip() if a else tds[1], "type": tds[2], "date": tds[3], "inst": tds[4], "url": href})
                if len(out) >= limit:
                    break
            if out:
                return out
        except Exception:
            pass
        time.sleep(0.7 * (attempt + 1))
    return []


def fetch_tencent_hk_docs(code: str, doc_type: int = 1, limit: int = 8) -> list[dict]:
    sym = f"hk{norm_code(code, 'hk')}"
    for attempt in range(2):
        try:
            r = requests.get(
                "https://proxy.finance.qq.com/ifzqgtimg/appstock/news/info/search",
                params={"symbol": sym, "type": doc_type, "page": 1, "n": limit},
                headers={"User-Agent": UA, "Referer": "https://gu.qq.com/"}, timeout=10,
            )
            items = ((r.json() or {}).get("data") or {}).get("data") or []
            if items:
                out = []
                for it in items[:limit]:
                    title = str(it.get("title", "")).strip()
                    is_key = any(kw in title for kw in CATALYST_KEYWORDS) and ("每日卖空追踪" not in title)
                    out.append({
                        "title": title, "date": str(it.get("time", ""))[:10],
                        "inst": str(it.get("src", "") or ""), "url": str(it.get("url", "")).replace("http://", "https://"),
                        "is_key": is_key,
                    })
                return out
        except Exception:
            time.sleep(0.5)
    return []


def fetch_cninfo_announcements(code: str, limit: int = 10) -> list[dict]:
    c = norm_code(code, "a")
    col = "sse" if c.startswith(("6", "9")) else ("bj" if c.startswith(("4", "8", "92")) else "szse")
    plate = "sh" if c.startswith(("6", "9")) else ("bj" if c.startswith(("4", "8", "92")) else "sz")
    for attempt in range(2):
        try:
            r_org = requests.post("https://www.cninfo.com.cn/new/information/topSearch/query", data={"keyWord": c, "maxNum": 5}, headers={"User-Agent": UA}, timeout=10)
            items = r_org.json() or []
            org = next((x for x in items if x.get("code") == c), items[0] if items else None)
            if not org:
                continue
            r_ann = requests.post(
                "https://www.cninfo.com.cn/new/hisAnnouncement/query",
                data={"stock": f"{org['code']},{org['orgId']}", "tabName": "fulltext", "pageSize": limit, "pageNum": 1, "column": col, "plate": plate, "isHLtitle": "false"},
                headers={"User-Agent": UA}, timeout=12,
            )
            anns = (r_ann.json() or {}).get("announcements") or []
            if anns:
                return [
                    {
                        "title": re.sub(r"<[^>]+>", "", str(a.get("announcementTitle", ""))).strip(),
                        "date": datetime.fromtimestamp(a["announcementTime"] / 1000, tz=BJ_TZ).strftime("%Y-%m-%d") if a.get("announcementTime") else "",
                        "url": f"https://static.cninfo.com.cn/{a.get('adjunctUrl', '')}" if a.get("adjunctUrl") else "",
                        "is_key": any(kw in str(a.get("announcementTitle", "")) for kw in CATALYST_KEYWORDS),
                    }
                    for a in anns
                ]
        except Exception:
            time.sleep(0.6)
    return []


def load_sw_industry_map() -> tuple[dict, str]:
    if not os.path.exists(SW_DATA_JSON):
        return {}, ""
    try:
        with open(SW_DATA_JSON, "r", encoding="utf-8") as f:
            d = json.load(f)
        return {r["name"]: r for r in d.get("sw_all", [])}, d.get("data_date", "")
    except Exception:
        return {}, ""


def match_sw_industry(hint: str | None, boards: dict, sw_map: dict) -> dict | None:
    if hint and hint in sw_map:
        return sw_map[hint]
    for ind in boards.get("industries", []):
        nm = ind.get("name", "")
        if nm in sw_map:
            return sw_map[nm]
        for k in sw_map:
            if k in nm or nm in k:
                return sw_map[k]
    return None


def compute_score_and_signals(stock: dict) -> dict:
    """
    公平归一化 100 分制 + 风格权重评分：
    - 仅计入当前标的实际可用的维度满分，并归一化到 100 分（消除港股无主力资金流导致的打分偏差）
    - 支持 dividend / growth / cyclical / balanced 风格权重
    """
    q, tech, chip, ff = stock["quote"], stock["tech"], stock["chip"], stock["fund_flow"]
    val, cons, fin, sw = stock["valuation"], stock["consensus"], stock["financials"], stock.get("sw_industry")
    style = stock.get("style", "balanced")
    w = STYLE_WEIGHTS.get(style, STYLE_WEIGHTS["balanced"])

    # 1. 估值安全垫 (raw 0~1.0)
    pe_pct, pb_pct = val["pe"].get("pct"), val["pb"].get("pct")
    dy = q.get("dividend_yield_pct") or 0.0
    if pe_pct is not None and pb_pct is not None:
        avg_vp = (pe_pct * 0.45 + pb_pct * 0.55) if style in ("dividend", "cyclical") else (pe_pct * 0.65 + pb_pct * 0.35)
    else:
        avg_vp = pe_pct if pe_pct is not None else (pb_pct if pb_pct is not None else 50.0)

    if style == "dividend":
        val_ratio = (0.72 * (1.0 - avg_vp / 100.0)) + min(0.28, (dy / 5.0) * 0.28)
    elif style == "growth":
        peg_bonus = 0.16 if (cons.get("peg") and 0 < cons["peg"] <= 1.2) else (0.08 if (cons.get("peg") and cons["peg"] <= 2.0) else 0.0)
        val_ratio = (0.74 * (1.0 - avg_vp / 100.0)) + min(0.10, dy * 0.04) + peg_bonus
    else:
        val_ratio = (0.78 * (1.0 - avg_vp / 100.0)) + min(0.18, (dy / 4.0) * 0.18) + (0.04 if (cons.get("peg") and 0 < cons["peg"] <= 1.5) else 0.0)
    val_ratio = min(1.0, max(0.05, val_ratio))
    s_val = round(val_ratio * w["val"], 1)

    # 2. 趋势与技术 (raw 0~1.0)
    align_pts = {"bull": 0.40, "mid_bull": 0.30, "neutral": 0.20, "mid_bear": 0.12, "bear": 0.04}
    tr = align_pts.get(tech.get("ma_align_key"), 0.20)
    ms = tech.get("macd_signal", "")
    tr += 0.20 if ("金叉" in ms or "水上多头" in ms) else (0.10 if "高位死叉" in ms else 0.06)
    rsi = tech.get("rsi14") or 50.0
    tr += 0.20 if 38 <= rsi <= 62 else (0.18 if rsi < 30 else (0.06 if rsi > 75 else 0.14))
    bias20 = tech.get("bias_ma20")
    if bias20 is not None:
        tr += 0.20 if -3.0 <= bias20 <= 4.0 else (0.14 if bias20 < -6.0 else (0.06 if bias20 > 8.0 else 0.12))
    else:
        tr += 0.10
    s_tech = round(min(1.0, max(0.0, tr)) * w["tech"], 1)

    # 3. 基本面与质量 (按实际可用财务子项动态归一化)
    fin_avail = bool(fin.get("available") and fin.get("periods"))
    s_fin = round(w["fin"] * 0.5, 1)
    if fin_avail:
        lp = fin["periods"][0]
        got, cap = 0.0, 0.0
        np_yoy, rev_yoy, roe, ocf_np = lp.get("np_yoy"), lp.get("rev_yoy"), lp.get("roe"), lp.get("ocf_to_np")
        if np_yoy is not None:
            cap += 0.35
            got += 0.35 if np_yoy >= 12 else (0.26 if np_yoy > 0 else (0.14 if np_yoy > -10 else 0.04))
        if rev_yoy is not None:
            cap += 0.20
            got += 0.20 if rev_yoy >= 8 else (0.14 if rev_yoy >= 0 else 0.06)
        if roe is not None:
            cap += 0.25
            ann_factor = 1.0 if lp["label"].endswith("年报") else (4 / 3 if lp["label"].endswith("Q3") else (2.0 if lp["label"].endswith("中报") else 4.0))
            roe_ann = roe * ann_factor
            got += 0.25 if roe_ann >= 12 else (0.18 if roe_ann >= 8 else 0.09)
        if ocf_np is not None:
            cap += 0.20
            got += 0.20 if ocf_np >= 1.2 else (0.13 if ocf_np >= 0.8 else 0.05)
        if cap > 0:
            s_fin = round((got / cap) * w["fin"], 1)

    # 4. 主力资金流（港股不可用时标记 available=False，不给固定伪中性分！）
    ff_avail = bool(ff.get("available"))
    s_ff = 0.0
    if ff_avail:
        fr = 0.50 + (0.17 if ff["today_main_wan"] > 0 else -0.14) + (0.17 if ff["sum_5d_wan"] > 0 else -0.14) + (0.16 if ff["sum_20d_wan"] > 0 else -0.10)
        s_ff = round(min(1.0, max(0.0, fr)) * w["ff"], 1)

    # 5. 所属申万行业位置
    ind_avail = bool(sw and sw.get("primary_pct") is not None)
    s_ind = 0.0
    if ind_avail:
        ir = 0.90 - (float(sw["primary_pct"]) / 100.0) * 0.65 + (0.10 if (sw.get("chg_pct") or 0) > 0 else 0.0)
        s_ind = round(min(1.0, max(0.0, ir)) * w["ind"], 1)

    breakdown = [
        {"label": "估值安全垫", "score": s_val, "max": w["val"], "available": True},
        {"label": "趋势与技术", "score": s_tech, "max": w["tech"], "available": True},
        {"label": "基本面与质量", "score": s_fin, "max": w["fin"], "available": fin_avail},
        {"label": "主力资金流", "score": s_ff, "max": w["ff"], "available": ff_avail},
        {"label": "行业位置", "score": s_ind, "max": w["ind"], "available": ind_avail},
    ]

    avail_score = sum(b["score"] for b in breakdown if b["available"])
    avail_max = sum(b["max"] for b in breakdown if b["available"])
    total = round(avail_score / avail_max * 100.0, 1) if avail_max > 0 else 50.0

    if total >= 72:
        verdict, v_key = "偏强关注", "strong"
    elif total >= 58:
        verdict, v_key = "中性持有/观察", "neutral"
    elif total >= 45:
        verdict, v_key = "谨慎观望", "caution"
    else:
        verdict, v_key = "偏弱防守", "weak"

    cur_sym = q["currency"]
    highlights, risks = [], []
    if tech.get("ma_align_key") in ("bull", "mid_bull"):
        highlights.append(f"均线呈「{tech['ma_align']}」，中期趋势保持向上")
    elif tech.get("ma_align_key") in ("bear", "mid_bear"):
        risks.append(f"均线呈「{tech['ma_align']}」，短期上方均线压制明显")

    if chip.get("avg_cost") and q["price"] >= chip["avg_cost"]:
        highlights.append(f"股价站上120日筹码平均成本 ({cur_sym}{chip['avg_cost']})，获利盘 {chip['profit_ratio_pct']}%")
    elif chip.get("avg_cost"):
        risks.append(f"股价低于120日筹码平均成本 ({cur_sym}{chip['avg_cost']})，上方套牢盘待消化")

    if dy >= 3.0:
        highlights.append(f"股息率 {dy:.2f}%，具备较厚红利安全垫")

    if ff_avail:
        st = ff.get("streak_days", 0)
        st_txt = f"连续{abs(st)}日净{'流入' if st > 0 else '流出'}" if st != 0 else "持平"
        if ff["sum_5d_wan"] > 0:
            highlights.append(f"近5日主力累计净流入 {ff['sum_5d_wan']:+.0f} 万元（{st_txt}）")
        else:
            risks.append(f"近5日主力累计净流出 {ff['sum_5d_wan']:.0f} 万元（{st_txt}）")

    key_anns = [a for a in stock.get("announcements", []) if a.get("is_key")]
    if key_anns:
        risks.insert(0, f"重点动态/公告：《{key_anns[0]['title'][:36]}》({key_anns[0]['date']})")

    if avg_vp >= 75:
        risks.append(f"近5年估值综合分位偏高（约 {avg_vp:.0f}%），追高安全垫偏薄")
    elif avg_vp <= 25:
        highlights.append(f"近5年估值综合分位处于底部区（约 {avg_vp:.0f}%）")

    if q.get("ah_info") and q["ah_info"]["ah_premium_pct"] > 20:
        risks.append(f"A股较H股溢价 {q['ah_info']['ah_premium_pct']:.1f}%（港股 {q['ah_info']['hk_price_hkd']} HKD）")

    if fin_avail:
        lp = fin["periods"][0]
        if lp.get("np_yoy") is not None and lp["np_yoy"] >= 10:
            highlights.append(f"最新 {lp['label']} 归母净利润同比 {lp['np_yoy']:+.1f}%")
        elif lp.get("np_yoy") is not None and lp["np_yoy"] <= -10:
            risks.append(f"最新 {lp['label']} 归母净利润同比 {lp['np_yoy']:+.1f}%，关注盈利拐点")
        if lp.get("debt_ratio") is not None and lp["debt_ratio"] >= 65:
            risks.append(f"资产负债率 {lp['debt_ratio']:.1f}%（重资产行业关注利率变化）")

    return {
        "total": total,
        "raw_total": round(avail_score, 1),
        "raw_max": round(avail_max, 1),
        "normalized": avail_max < 99.9,
        "style": style,
        "style_label": w["label"],
        "verdict": verdict,
        "verdict_key": v_key,
        "breakdown": breakdown,
        "highlights": highlights[:5],
        "risks": risks[:5],
    }


def detect_deltas_and_anomalies(item: dict, hist_df: pd.DataFrame) -> dict:
    """对比历史上一交易日，计算 Δ评分 / ΔPE分位 / 今日异动事件与自定义价格/估值预警"""
    q, t, v, sc = item["quote"], item["tech"], item["valuation"], item["score"]
    alerts_cfg = item.get("alerts") or {}
    cur_date = q["quote_date"]
    sub = hist_df[(hist_df["code"] == item["code"]) & (hist_df["market"] == item["market"]) & (hist_df["date"] < cur_date)].sort_values("date", ascending=False)

    score_delta = None
    pe_pct_delta = None
    prev_ma = None
    anomalies = []

    if len(sub) > 0:
        prev_r = sub.iloc[0]
        prev_sc = safe_float(prev_r.get("score"))
        if prev_sc is not None:
            score_delta = round(sc["total"] - prev_sc, 1)
            if abs(score_delta) >= 5.0:
                anomalies.append({
                    "kind": "score_up" if score_delta > 0 else "score_down",
                    "level": "ok" if score_delta > 0 else "warn",
                    "text": f"评分单日{'大幅上升' if score_delta > 0 else '明显回落'} {score_delta:+.1f}（{prev_sc:.1f} → {sc['total']:.1f}）",
                })
        prev_pe_p = safe_float(prev_r.get("pe_5y_pct"))
        if prev_pe_p is not None and v["pe"].get("pct") is not None:
            pe_pct_delta = round(v["pe"]["pct"] - prev_pe_p, 1)
        prev_ma = str(prev_r.get("ma_align") or "")
        if prev_ma and prev_ma != t.get("ma_align"):
            anomalies.append({
                "kind": "ma_flip",
                "level": "ok" if t.get("ma_align_key") in ("bull", "mid_bull") else "warn",
                "text": f"均线形态切换：{prev_ma} → {t['ma_align']}",
            })

    # MACD 刚金叉/死叉
    if t.get("macd_signal") in ("刚刚金叉", "刚刚死叉"):
        anomalies.append({
            "kind": "macd_cross",
            "level": "ok" if "金叉" in t["macd_signal"] else "warn",
            "text": f"技术信号：MACD {t['macd_signal']}",
        })

    # 自定义观察价格线触发
    px = q["price"]
    cs = q["currency"]
    buy_px = safe_float(alerts_cfg.get("buy_price"))
    sell_px = safe_float(alerts_cfg.get("sell_price"))
    if buy_px and px <= buy_px:
        anomalies.append({"kind": "price_buy", "level": "ok", "text": f"触及观察低吸价：现价 {cs}{px} ≤ 目标 {cs}{buy_px}"})
    if sell_px and px >= sell_px:
        anomalies.append({"kind": "price_sell", "level": "danger", "text": f"触及观察止盈价：现价 {cs}{px} ≥ 目标 {cs}{sell_px}"})

    # 估值分位阈值触发
    pe_pct = v["pe"].get("pct")
    buy_pe_pct = safe_float(alerts_cfg.get("buy_pe_pct"))
    sell_pe_pct = safe_float(alerts_cfg.get("sell_pe_pct"))
    if pe_pct is not None and buy_pe_pct is not None and pe_pct <= buy_pe_pct:
        anomalies.append({"kind": "val_low", "level": "ok", "text": f"5年PE低估预警：{pe_pct:.1f}% ≤ {buy_pe_pct:.0f}%"})
    if pe_pct is not None and sell_pe_pct is not None and pe_pct >= sell_pe_pct:
        anomalies.append({"kind": "val_high", "level": "danger", "text": f"5年PE高估预警：{pe_pct:.1f}% ≥ {sell_pe_pct:.0f}%"})

    # 近 2 天内新发重点公告
    try:
        cur_dt = datetime.strptime(cur_date, "%Y-%m-%d")
        for a in item.get("announcements", []):
            if a.get("is_key") and a.get("date"):
                ad = datetime.strptime(a["date"][:10], "%Y-%m-%d")
                if 0 <= (cur_dt - ad).days <= 2:
                    anomalies.append({"kind": "new_ann", "level": "warn", "text": f"新重点动态({a['date'][5:]})：{a['title'][:26]}"})
                    break
    except Exception:
        pass

    return {
        "score_delta": score_delta,
        "pe_pct_delta": pe_pct_delta,
        "prev_ma_align": prev_ma,
        "anomalies": anomalies,
    }


def append_history_snapshot(stocks: list[dict]) -> pd.DataFrame:
    rows = []
    for s in stocks:
        if s.get("is_delayed"):
            continue
        q, ff, val, sc = s["quote"], s["fund_flow"], s["valuation"], s["score"]
        rows.append({
            "date": q["quote_date"], "market": q["market"], "code": q["code"], "name": q["name"],
            "close": q["price"], "change_pct": q["change_pct"], "turnover_pct": q["turnover_pct"],
            "pe_ttm": q["pe_ttm"], "pe_5y_pct": val["pe"].get("pct"),
            "pb": q["pb"], "pb_5y_pct": val["pb"].get("pct"), "dy_pct": q["dividend_yield_pct"],
            "main_net_wan": ff.get("today_main_wan") if ff.get("available") else None,
            "sum_5d_wan": ff.get("sum_5d_wan") if ff.get("available") else None,
            "profit_ratio_pct": s["chip"].get("profit_ratio_pct"),
            "ma_align": s["tech"].get("ma_align"),
            "score": sc["total"], "verdict": sc["verdict"],
        })

    new_df = pd.DataFrame(rows)
    if os.path.exists(HIST_CSV):
        old_df = pd.read_csv(HIST_CSV, dtype={"code": str})
        if "market" not in old_df.columns:
            old_df["market"] = "a"
        merged = pd.concat([old_df, new_df], ignore_index=True) if len(new_df) else old_df
    else:
        merged = new_df
    if len(merged) > 0:
        merged["code"] = merged.apply(lambda r: str(r["code"]).zfill(5 if str(r.get("market")) == "hk" else 6), axis=1)
        merged = merged.drop_duplicates(subset=["date", "market", "code"], keep="last").sort_values(["date", "market", "code"], ascending=[False, True, True])
        merged.to_csv(HIST_CSV, index=False, encoding="utf-8-sig")
    return merged


def load_prev_daily_map() -> tuple[dict, dict]:
    if not os.path.exists(OUT_JSON):
        return {}, {}
    try:
        with open(OUT_JSON, "r", encoding="utf-8") as f:
            prev_payload = json.load(f)
        return {s["id"]: s for s in prev_payload.get("stocks", [])}, prev_payload
    except Exception:
        return {}, {}


def refresh_industry_only() -> dict:
    """周报更新后秒级同步 stocks_daily_data.json 里的申万行业分位与重新评分"""
    if not os.path.exists(OUT_JSON):
        print("未找到 stocks_daily_data.json，跳过行业联动同步")
        return {}
    with open(OUT_JSON, "r", encoding="utf-8") as f:
        payload = json.load(f)
    sw_map, sw_date = load_sw_industry_map()
    if not sw_map:
        return payload

    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg_map = {f"{detect_market(e)}_{norm_code(e['code'], detect_market(e))}": e for e in json.load(f).get("stocks", [])}

    for item in payload.get("stocks", []):
        entry = cfg_map.get(item["id"], {})
        item["sw_industry"] = match_sw_industry(entry.get("sw_l1"), item.get("boards", {}), sw_map)
        item["sw_date"] = sw_date
        item["score"] = compute_score_and_signals(item)

    payload["sw_date"] = sw_date
    payload["generated_at"] = bj_now().strftime("%Y-%m-%d %H:%M:%S")
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"✅ 已同步最新申万行业分位 ({sw_date}) 至 {OUT_JSON}")
    return payload


def run_fetch_stocks(force_full: bool = False, skip_if_unchanged: bool = False) -> dict:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    sw_map, sw_date = load_sw_industry_map()
    prev_map, prev_payload = load_prev_daily_map()
    cache_meta = load_cache_meta()
    stock_entries = cfg.get("stocks", [])

    # 休市日极速预检：1 次批量行情请求即可判断是否全部未变，无需空跑 50+ 次网络抓取
    if skip_if_unchanged and not force_full and prev_payload.get("stocks") and prev_payload.get("sw_date") == sw_date:
        try:
            cfg_meta = {
                f"{detect_market(e)}_{norm_code(e['code'], detect_market(e))}": (
                    tencent_prefix(norm_code(e["code"], detect_market(e)), detect_market(e)) + norm_code(e["code"], detect_market(e)),
                    detect_market(e),
                    e.get("style", "balanced"),
                    e.get("alerts", {}),
                )
                for e in stock_entries
            }
            if set(cfg_meta.keys()) == set(prev_map.keys()):
                syms = [v[0] for v in cfg_meta.values()]
                r = requests.get(f"https://qt.gtimg.cn/q={','.join(syms)}", headers={"User-Agent": UA}, timeout=10)
                r.encoding = "gbk"
                parsed = {}
                for line in r.text.strip().split(";"):
                    if "=" not in line or '"' not in line:
                        continue
                    k = line.split("=")[0].split("_")[-1].strip()
                    vals = line.split('"')[1].split("~")
                    if len(vals) >= 35:
                        parsed[k] = vals
                all_same = True
                for sid, (sym, mkt, style, alerts_cfg) in cfg_meta.items():
                    pv = prev_map[sid]
                    if pv.get("is_delayed") or pv.get("style", "balanced") != style or (pv.get("alerts") or {}) != (alerts_cfg or {}):
                        all_same = False
                        break
                    vals = parsed.get(sym)
                    if not vals:
                        all_same = False
                        break
                    px = safe_float(vals[3])
                    ts_raw = vals[30].strip()
                    if mkt == "hk":
                        m_dt = re.match(r"(\d{4})/(\d{2})/(\d{2})", ts_raw)
                        qdate = f"{m_dt.group(1)}-{m_dt.group(2)}-{m_dt.group(3)}" if m_dt else ""
                    else:
                        qdate = f"{ts_raw[:4]}-{ts_raw[4:6]}-{ts_raw[6:8]}" if len(ts_raw) >= 8 else ""
                    if not qdate or px is None or qdate != pv["quote"].get("quote_date") or abs(px - (pv["quote"].get("price") or 0.0)) > 1e-6:
                        all_same = False
                        break
                if all_same:
                    print(f"ℹ️ 休市/无新收盘数据极速预检命中（{len(cfg_meta)} 只行情与配置均未变化），1 秒内静默跳过。")
                    return prev_payload
        except Exception:
            pass

    results = []
    success_cnt = 0

    print(f"=== 开始抓取 {len(stock_entries)} 只自选个股（force_full={force_full}，北京时间 {bj_now().strftime('%Y-%m-%d %H:%M:%S')}）===")
    for i, entry in enumerate(stock_entries, 1):
        market = detect_market(entry)
        code = norm_code(entry["code"], market)
        sid = f"{market}_{code}"
        prev_item = prev_map.get(sid) or {}
        print(f"\n[{i}/{len(stock_entries)}] [{'HK' if market=='hk' else 'A'}] {entry.get('name', code)} ({code})")

        try:
            quote = fetch_tencent_quote_hk(code) if market == "hk" else fetch_tencent_quote_a(code, entry.get("hk_code"))
            print(f"   行情: {quote['name']} {quote['currency']}{quote['price']} ({quote['change_pct']:+.2f}%) | 日期 {quote['quote_date']} | PE={quote['pe_ttm']} | PB={quote['pb']} | DY={quote['dividend_yield_pct']}%")

            tech, chart_bars, chip = fetch_tencent_kline_and_technicals(code, market)
            print(f"   技术: {tech['ma_align']} | MACD {tech['macd_signal']} | RSI14={tech['rsi14']} | 获利盘={chip.get('profit_ratio_pct')}%")

            ff = fetch_tencent_fund_flow(code, market)
            if not ff.get("available") and market == "a" and prev_item.get("fund_flow", {}).get("available"):
                ff = prev_item["fund_flow"]

            boards = fetch_tencent_boards(code, market)
            if not boards.get("industries") and prev_item.get("boards", {}).get("industries"):
                boards = prev_item["boards"]

            sw_info = match_sw_industry(entry.get("sw_l1"), boards, sw_map)
            val = fetch_valuation_5y(code, market, quote, cache_meta, force_full=force_full)
            print(f"   5Y估值: PE分位={val['pe'].get('pct')}% ({val['pe'].get('status_label')}) | PB分位={val['pb'].get('pct')}% ({val['pb'].get('status_label')})")

            cons = fetch_ths_consensus(code, market, quote["price"])
            if not cons.get("available") and prev_item.get("consensus", {}).get("available"):
                cons = prev_item["consensus"]

            if market == "hk":
                fin = fetch_hk_financials_cached(code, cache_meta, force_full=force_full)
                divs = fetch_hk_dividends_cached(code, cache_meta, force_full=force_full)
                reports = fetch_tencent_hk_docs(code, doc_type=1, limit=8)
                anns = fetch_tencent_hk_docs(code, doc_type=2, limit=8)
            else:
                fin = fetch_sina_financials_cached(code, cache_meta, force_full=force_full)
                divs = fetch_cninfo_dividends_cached(code, cache_meta, force_full=force_full)
                reports = fetch_sina_reports(code, limit=8)
                anns = fetch_cninfo_announcements(code, limit=10)

            # 非空缓存保护：上游偶发返回空列表时保留上一日有效数据，避免清空页面
            if not reports and prev_item.get("reports"):
                reports = prev_item["reports"]
                print("   [CACHE] 研报上游偶发为空，已保留上一日缓存")
            if not anns and prev_item.get("announcements"):
                anns = prev_item["announcements"]
                print("   [CACHE] 公告上游偶发为空，已保留上一日缓存")
            if not fin.get("available") and prev_item.get("financials", {}).get("available"):
                fin = prev_item["financials"]
            if not divs and prev_item.get("dividends"):
                divs = prev_item["dividends"]

            print(f"   财报 {len(fin.get('periods', []))} 期 | 分红 {len(divs)} 年 | 研报 {len(reports)} 篇 | 公告/动态 {len(anns)} 条")

            item = {
                "id": sid, "code": code, "market": market,
                "style": entry.get("style", "balanced"),
                "tags": entry.get("tags", []),
                "alerts": entry.get("alerts", {}),
                "note": entry.get("note", ""),
                "is_delayed": False, "delay_reason": "",
                "quote": quote, "tech": tech, "chart_bars": chart_bars, "chip": chip,
                "fund_flow": ff, "boards": boards, "sw_industry": sw_info, "sw_date": sw_date,
                "valuation": val, "consensus": cons, "financials": fin,
                "dividends": divs, "reports": reports, "announcements": anns,
            }
            item["score"] = compute_score_and_signals(item)
            print(f"   规则综合评分: {item['score']['total']} / 100 ({item['score']['style_label']} · {item['score']['verdict']})")
            results.append(item)
            success_cnt += 1
        except Exception as e:
            print(f"   [ERROR] 单股抓取失败 ({sid}): {e}")
            if prev_item:
                fallback = dict(prev_item)
                fallback["is_delayed"] = True
                fallback["delay_reason"] = str(e)[:120]
                fallback["style"] = entry.get("style", fallback.get("style", "balanced"))
                fallback["alerts"] = entry.get("alerts", fallback.get("alerts", {}))
                fallback["tags"] = entry.get("tags", fallback.get("tags", []))
                fallback["note"] = entry.get("note", fallback.get("note", ""))
                results.append(fallback)
                print(f"   [FALLBACK] 已回退保留 {sid} 上一日快照，不影响其余标的")
            else:
                print(f"   [SKIP] 无历史快照可回退，跳过 {sid}")

        if i < len(stock_entries):
            time.sleep(0.5)

    if success_cnt == 0 and not results:
        raise RuntimeError("全部标的抓取失败且无本地缓存")

    save_cache_meta(cache_meta)

    # 检测是否与上一日行情完全一致（节假日跳过空提交保护）
    cur_sig = {(x["id"], x["quote"]["quote_date"], x["quote"]["price"]) for x in results}
    prev_sig = {(x["id"], x["quote"]["quote_date"], x["quote"]["price"]) for x in prev_payload.get("stocks", [])}
    has_new_market_data = (cur_sig != prev_sig) or (prev_payload.get("sw_date") != sw_date)

    if skip_if_unchanged and not has_new_market_data:
        print("\nℹ️ 全部标的行情日期与收盘价均未变化（可能为休市日），按 --skip-if-unchanged 跳过覆盖。")
        return prev_payload

    hist_df = append_history_snapshot(results)
    global_anomalies = []
    for item in results:
        delta_info = detect_deltas_and_anomalies(item, hist_df)
        item["delta"] = delta_info
        for a in delta_info["anomalies"]:
            global_anomalies.append({
                "id": item["id"], "name": item["quote"]["name"], "market": item["market"],
                "level": a["level"], "text": a["text"],
            })
        sub_h = hist_df[(hist_df["code"] == item["code"]) & (hist_df["market"] == item["market"])].head(30)
        item["history_snapshots"] = [{k: (None if pd.isna(v) else v) for k, v in rec.items()} for rec in sub_h.to_dict(orient="records")]

    data_date = max((x["quote"]["quote_date"] for x in results), default=bj_now().strftime("%Y-%m-%d"))
    payload = {
        "generated_at": bj_now().strftime("%Y-%m-%d %H:%M:%S"),
        "timezone": "Asia/Shanghai (北京时间)",
        "data_date": data_date,
        "sw_date": sw_date,
        "stock_count": len(results),
        "has_new_market_data": has_new_market_data,
        "anomalies": global_anomalies,
        "stocks": results,
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"\n✅ 全部 {len(results)} 只自选个股已写入: {OUT_JSON} (截面 {data_date} | 异动/预警 {len(global_anomalies)} 条)")
    return payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--force-full", action="store_true", help="忽略5天缓存，全量重拉低频财报/分红/5Y估值")
    parser.add_argument("--skip-if-unchanged", action="store_true", help="休市日全部行情未变时跳过覆盖")
    parser.add_argument("--refresh-industry-only", action="store_true", help="仅同步最新申万行业估值并重算评分")
    args = parser.parse_args()
    if args.refresh_industry_only:
        refresh_industry_only()
    else:
        run_fetch_stocks(force_full=args.force_full, skip_if_unchanged=args.skip_if_unchanged)
