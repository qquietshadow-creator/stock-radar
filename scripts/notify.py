"""
多通道手机推送脚本（读取 docs/data/latest.json，格式化为清爽的每周选股简报）。
支持渠道（在环境变量或 GitHub Secrets 中配置任意一个或多个即可自动触发）：
  - PUSHPLUS_TOKEN   : PushPlus 微信推送（推荐，免费）
  - SERVERCHAN_KEY   : Server酱 微信推送
  - WECOM_WEBHOOK    : 企业微信群机器人 Webhook
  - FEISHU_WEBHOOK   : 飞书群机器人 Webhook
  - DINGTALK_WEBHOOK : 钉钉群机器人 Webhook
  - SMTP_HOST / SMTP_USER / SMTP_PASS / SMTP_TO : 邮箱推送
可选环境变量：
  - DASHBOARD_URL    : 你的 GitHub Pages 手机看板链接（推送末尾附带直达入口）
"""
import os
import json
import smtplib
from email.mime.text import MIMEText
import requests

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_JSON = os.path.join(BASE_DIR, "docs", "data", "latest.json")


def build_messages(data):
    updated = data["updated_at"]
    sm = data["summary"]
    dash_url = os.environ.get("DASHBOARD_URL", "").strip()

    # 近 7 天优先候选（未过热、非券商扎堆拥挤），不足则放宽至 14 天
    clean_7d = [x for x in data["stocks"] if x["days_ago"] <= 7 and not x["overheated"] and not x["crowded_warning"]]
    if len(clean_7d) < 5:
        clean_pick = [x for x in data["stocks"] if x["days_ago"] <= 14 and not x["overheated"] and not x["crowded_warning"]][:12]
        pick_label = "近 14 天优选进攻池（已过滤近20日涨超30%与券商扎堆）"
    else:
        clean_pick = clean_7d[:12]
        pick_label = "近 7 天优选进攻池（已过滤近20日涨超30%与券商扎堆）"

    top10_cb = data["cbs"][:10]
    title = f"A股周度选股清单 ({updated[:10]}) | 优选{len(clean_pick)}只 + 转债均价{sm['cb_top20_avg_price']}元"

    lines = [
        f"### 每周选股与低价转债清单（{updated}）",
        "",
        f"- **近7天干净信号**：{sm['stocks_clean_7d']} 只 ｜ **多信号共振**：{sm['stocks_resonance']} 只",
        f"- **可转债低价 Top20 均价**：{sm['cb_top20_avg_price']} 元（在市池 {sm['active_cb_pool']} 只）",
        "",
        f"#### 一、{pick_label}",
    ]
    if not clean_pick:
        lines.append("- 本期暂无满足防追高过滤条件的硬公告标的，建议耐心空仓等待。")
    else:
        for i, s in enumerate(clean_pick, 1):
            res_tag = "【共振】" if s["is_resonance"] else ""
            types_str = "/".join(s["signal_types"])
            chg20 = f"{s['chg_20d']:+.1f}%" if s.get("chg_20d") is not None else "-"
            rr = f" | 回购占市值 {s['rep_ratio_pct']:.2f}%" if s.get("rep_ratio_pct") else ""
            detail = s["signals"][0]["detail"] if s.get("signals") else ""
            lines.append(
                f"{i}. {res_tag}**{s['name']}({s['code']})** `{types_str}`{rr} | 现价 {s['price']} | 20日 {chg20} | {detail} ({s['latest_sig_date']})"
            )

    lines.extend([
        "",
        "#### 二、可转债低价底仓（展示前 10，完整 Top20 见网页）",
    ])
    for cb in top10_cb:
        prem = f"{cb['premium_pct']:+.1f}%" if cb.get("premium_pct") is not None else "-"
        lines.append(
            f"{cb['rank']}. **{cb['name']}({cb['code']})** 现价 {cb['price']} 元 | 溢价率 {prem} | 评级 {cb['rating']} | 正股 {cb['stock_name']}"
        )

    lines.extend([
        "",
        "#### 三、执行纪律提醒",
        "- 股票：公告次日/周一开盘分批买（单只≤10%），开盘高开>6%或一字涨停直接放弃；拿 1~3 个月，勿因第一周波动割肉。",
        "- 转债：每月第 1 个交易日换一次仓，其余时间不动。",
    ])
    if dash_url:
        lines.extend(["", f"👉 **打开手机完整看板与持仓提醒**：{dash_url}"])

    md_text = "\n".join(lines)
    plain_text = md_text.replace("**", "").replace("#### ", "").replace("### ", "").replace("`", "")
    return title, md_text, plain_text


def send_pushplus(token, title, md_text):
    r = requests.post(
        "https://www.pushplus.plus/send",
        json={"token": token, "title": title, "content": md_text, "template": "markdown"},
        timeout=15,
    )
    print("[PushPlus]", r.status_code, r.text[:120])


def send_serverchan(key, title, md_text):
    r = requests.post(
        f"https://sctapi.ftqq.com/{key}.send",
        data={"title": title, "desp": md_text},
        timeout=15,
    )
    print("[ServerChan]", r.status_code, r.text[:120])


def send_wecom(webhook, md_text):
    r = requests.post(webhook, json={"msgtype": "markdown", "markdown": {"content": md_text}}, timeout=15)
    print("[WeCom]", r.status_code, r.text[:120])


def send_feishu(webhook, title, plain_text):
    r = requests.post(
        webhook,
        json={"msg_type": "text", "content": {"text": f"{title}\n\n{plain_text}"}},
        timeout=15,
    )
    print("[Feishu]", r.status_code, r.text[:120])


def send_dingtalk(webhook, title, md_text):
    r = requests.post(
        webhook,
        json={"msgtype": "markdown", "markdown": {"title": title, "text": md_text}},
        timeout=15,
    )
    print("[DingTalk]", r.status_code, r.text[:120])


def send_email(title, plain_text):
    host = os.environ.get("SMTP_HOST")
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ.get("SMTP_USER")
    pwd = os.environ.get("SMTP_PASS")
    to_addr = os.environ.get("SMTP_TO") or user
    if not (host and user and pwd and to_addr):
        return False
    msg = MIMEText(plain_text, "plain", "utf-8")
    msg["Subject"] = title
    msg["From"] = user
    msg["To"] = to_addr
    with smtplib.SMTP_SSL(host, port, timeout=15) as server:
        server.login(user, pwd)
        server.sendmail(user, [to_addr], msg.as_string())
    print(f"[Email] Sent to {to_addr}")
    return True


def main():
    with open(DATA_JSON, encoding="utf-8") as f:
        data = json.load(f)
    title, md_text, plain_text = build_messages(data)

    sent_any = False
    if os.environ.get("PUSHPLUS_TOKEN"):
        send_pushplus(os.environ["PUSHPLUS_TOKEN"], title, md_text)
        sent_any = True
    if os.environ.get("SERVERCHAN_KEY"):
        send_serverchan(os.environ["SERVERCHAN_KEY"], title, md_text)
        sent_any = True
    if os.environ.get("WECOM_WEBHOOK"):
        send_wecom(os.environ["WECOM_WEBHOOK"], md_text)
        sent_any = True
    if os.environ.get("FEISHU_WEBHOOK"):
        send_feishu(os.environ["FEISHU_WEBHOOK"], title, plain_text)
        sent_any = True
    if os.environ.get("DINGTALK_WEBHOOK"):
        send_dingtalk(os.environ["DINGTALK_WEBHOOK"], title, md_text)
        sent_any = True
    if os.environ.get("SMTP_HOST"):
        if send_email(title, plain_text):
            sent_any = True

    if not sent_any:
        print("No push channel env var configured. Previewing message below:\n")
        print("=" * 60)
        print(title)
        print("=" * 60)
        print(plain_text)


if __name__ == "__main__":
    main()
