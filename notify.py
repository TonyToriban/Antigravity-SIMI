#!/usr/bin/env python3
"""
零成本消息推送模块（可选启用，全部密钥走 GitHub Secrets，不配则静默跳过）
支持渠道：
- FEISHU_WEBHOOK_URL: 飞书自定义机器人 Webhook
- WECHAT_WEBHOOK_URL: 企业微信群机器人 Webhook
- BARK_URL: iPhone Bark 推送地址（例如 https://api.day.app/<你的key>）
- EMAIL_SENDER + EMAIL_PASSWORD + EMAIL_TO (+ 可选 EMAIL_SMTP, EMAIL_PORT): 免费邮箱 SMTP 推送
"""

import os
import sys
import json
import smtplib
import urllib.parse
from email.mime.text import MIMEText
from email.header import Header

import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
SITE_URL = os.environ.get("SITE_URL", "https://tonytoriban.github.io/Antigravity-SIMI")


def build_daily_message() -> tuple[str, str]:
    path = os.path.join(DATA_DIR, "stocks_daily_data.json")
    if not os.path.exists(path):
        return "", ""
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)

    date_s = d.get("data_date", "")
    stocks = sorted(d.get("stocks", []), key=lambda x: x["score"]["total"], reverse=True)
    anomalies = d.get("anomalies", [])

    title = f"A股&港股自选日报 · {date_s}"
    lines = [f"📊 自选池速报（截面 {date_s}，共 {len(stocks)} 只）", ""]
    for s in stocks:
        q, sc = s["quote"], s["score"]
        sd = (s.get("delta") or {}).get("score_delta")
        sd_s = f"({sd:+.1f})" if (sd is not None and abs(sd) >= 0.1) else ""
        chg = q.get("change_pct") or 0.0
        lines.append(f"• {q['name']} {q['currency']}{q['price']:.2f} ({chg:+.2f}%) | 评分 {sc['total']:.1f}{sd_s} [{sc['verdict']}]")

    if anomalies:
        lines.append("")
        lines.append(f"🔔 今日异动与预警（{len(anomalies)}条）：")
        for a in anomalies[:6]:
            lines.append(f"- {a['name']}：{a['text']}")

    lines.append("")
    lines.append(f"🔗 手机直达看板：{SITE_URL}/stocks.html")
    return title, "\n".join(lines)


def build_weekly_message() -> tuple[str, str]:
    path = os.path.join(DATA_DIR, "latest_valuation_data.json")
    if not os.path.exists(path):
        return "", ""
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)

    date_s = d.get("data_date", "")
    ms = d.get("market_summary", {})
    dist = ms.get("dist", {})
    sw_all = d.get("sw_all", [])
    triple_low = [r for r in sw_all if (r.get("primary_pct") or 99) < 20 and (r.get("weight_pct") or 99) < 20][:6]

    title = f"A股行业估值周报 · {date_s}"
    lines = [
        f"📈 全A 31行业中位估值分位：{ms.get('median_pct')}%（{ms.get('status_label')}）",
        f"分布：低估 {dist.get('low',0)} | 偏低 {dist.get('mid_low',0)} | 偏高 {dist.get('mid_high',0)} | 高估 {dist.get('high',0)}",
        "",
    ]
    if triple_low:
        lines.append("🎯 估值<20% 且 权重分位<20%（双重低位）：")
        for r in triple_low:
            lines.append(f"- {r['name']}：主分位 {r['primary_pct']}% · 权分位 {r['weight_pct']}% · 股息 {r['dy']}%")
        lines.append("")
    lines.append(f"🔗 行业周报：{SITE_URL}/")
    lines.append(f"🔗 个股日报：{SITE_URL}/stocks.html")
    return title, "\n".join(lines)


def push_feishu(url: str, title: str, body: str):
    payload = {"msg_type": "text", "content": {"text": f"{title}\n\n{body}"}}
    r = requests.post(url, json=payload, timeout=12)
    print(f"   [飞书] HTTP {r.status_code}: {r.text[:120]}")


def push_wechat(url: str, title: str, body: str):
    payload = {"msgtype": "text", "text": {"content": f"{title}\n\n{body}"}}
    r = requests.post(url, json=payload, timeout=12)
    print(f"   [企微] HTTP {r.status_code}: {r.text[:120]}")


def push_bark(base_url: str, title: str, body: str, jump_url: str):
    url = base_url.rstrip("/")
    payload = {"title": title, "body": body[:1500], "url": jump_url, "group": "A股复盘"}
    r = requests.post(url, json=payload, timeout=12)
    print(f"   [Bark] HTTP {r.status_code}: {r.text[:120]}")


def push_email(title: str, body: str):
    sender = os.environ.get("EMAIL_SENDER", "").strip()
    pwd = os.environ.get("EMAIL_PASSWORD", "").strip()
    to_addr = os.environ.get("EMAIL_TO", sender).strip()
    smtp_host = os.environ.get("EMAIL_SMTP", "smtp.qq.com").strip()
    smtp_port = int(os.environ.get("EMAIL_PORT", "465"))
    if not (sender and pwd and to_addr):
        return
    msg = MIMEText(body, "plain", "utf-8")
    msg["From"] = sender
    msg["To"] = to_addr
    msg["Subject"] = Header(title, "utf-8")
    with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as server:
        server.login(sender, pwd)
        server.sendmail(sender, [x.strip() for x in to_addr.split(",") if x.strip()], msg.as_string())
    print(f"   [邮件] 已发送至 {to_addr}")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "daily"
    title, body = build_weekly_message() if mode == "weekly" else build_daily_message()
    if not body:
        print("无推送内容，跳过")
        return

    feishu = os.environ.get("FEISHU_WEBHOOK_URL", "").strip()
    wechat = os.environ.get("WECHAT_WEBHOOK_URL", "").strip()
    bark = os.environ.get("BARK_URL", "").strip()
    has_email = bool(os.environ.get("EMAIL_SENDER", "").strip() and os.environ.get("EMAIL_PASSWORD", "").strip())

    if not any([feishu, wechat, bark, has_email]):
        print("ℹ️ 未配置任何推送 Secret（FEISHU / WECHAT / BARK / EMAIL），已静默跳过。")
        return

    jump = f"{SITE_URL}/" if mode == "weekly" else f"{SITE_URL}/stocks.html"
    print(f"=== 开始推送 [{mode}] {title} ===")
    for name, fn in (
        ("飞书", (lambda: push_feishu(feishu, title, body)) if feishu else None),
        ("企微", (lambda: push_wechat(wechat, title, body)) if wechat else None),
        ("Bark", (lambda: push_bark(bark, title, body, jump)) if bark else None),
        ("邮件", (lambda: push_email(title, body)) if has_email else None),
    ):
        if fn:
            try:
                fn()
            except Exception as e:
                print(f"   [WARN] {name}推送失败（不影响部署）: {e}")


if __name__ == "__main__":
    main()
