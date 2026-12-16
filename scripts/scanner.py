"""
A股硬公告进攻池 + 可转债低价底仓 实时扫描器
输出标准 JSON 至 docs/data/latest.json，供手机端 PWA 看板与每周推送使用。
数据源：东方财富公开数据中心 + 腾讯财经行情接口（零付费 API、零密钥依赖）。
"""
import os
import json
import time
import math
import datetime as dt
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_JSON = os.path.join(BASE_DIR, "docs", "data", "latest.json")
os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://data.eastmoney.com/",
}

LOOKBACK_DAYS = 30  # 扫描近 30 个自然日信号（前端支持一键切 7/14/30 天）


def beijing_now():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))


def clean_a_code(s):
    s = str(s).strip().split(".")[0].zfill(6)
    return s if s.startswith(("60", "68", "00", "30")) and len(s) == 6 else None


def code_to_tx(code, secucode=None):
    if secucode:
        mkt = "sh" if str(secucode).endswith(".SH") else "sz"
        return f"{mkt}{code}"
    mkt = "sh" if code.startswith(("6", "5", "9", "11")) else "sz"
    return f"{mkt}{code}"


def get_json(url, params, retries=3, timeout=15):
    for i in range(retries):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except Exception:
            if i == retries - 1:
                raise
            time.sleep(0.6 * (i + 1))


def fetch_datacenter_all(report_name, sort_col, flt="", columns="ALL", page_size=500):
    url = "https://datacenter-web.eastmoney.com/api/data/v1/get"
    params = {
        "reportName": report_name,
        "columns": columns,
        "pageSize": str(page_size),
        "sortColumns": sort_col,
        "sortTypes": "-1",
    }
    if flt:
        params["filter"] = flt
    first = get_json(url, {**params, "pageNumber": "1"})
    res = first.get("result") or {}
    pages = int(res.get("pages") or 0)
    rows = list(res.get("data") or [])
    for p in range(2, pages + 1):
        d = get_json(url, {**params, "pageNumber": str(p)})
        rows.extend((d.get("result") or {}).get("data") or [])
    return rows


def fetch_tx_batch_quotes(tx_syms):
    """Batch fetch real-time/latest quotes from qt.gtimg.cn (returns dict: tx_sym -> {name, price, prev_close, pct, mcap_yi})."""
    quotes = {}
    batch_size = 60
    for i in range(0, len(tx_syms), batch_size):
        chunk = tx_syms[i:i + batch_size]
        url = "https://qt.gtimg.cn/q=" + ",".join(chunk)
        for attempt in range(3):
            try:
                r = requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=12)
                r.encoding = "gbk"
                for line in r.text.strip().splitlines():
                    if "=" not in line:
                        continue
                    left, right = line.split("=", 1)
                    sym = left.replace("v_", "").strip()
                    parts = right.strip().strip('";').split("~")
                    if len(parts) > 45:
                        try:
                            price = float(parts[3]) if parts[3] else 0.0
                            prev_c = float(parts[4]) if parts[4] else 0.0
                            pct = float(parts[32]) if parts[32] else 0.0
                            mcap = float(parts[45]) if parts[45] else None  # 总市值（亿元）
                            quotes[sym] = {
                                "name": parts[1],
                                "price": price,
                                "prev_close": prev_c,
                                "pct": pct,
                                "mcap_yi": round(mcap, 1) if mcap else None,
                            }
                        except ValueError:
                            pass
                break
            except Exception:
                time.sleep(0.5 * (attempt + 1))
    return quotes


def fetch_stock_kline_metrics(session, code, sig_date, beg_str, end_str):
    """Fetch last ~50 trading days qfq K-line to compute latest price, 20d return, and post-signal return."""
    sym = code_to_tx(code)
    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    for attempt in range(3):
        try:
            r = session.get(url, params={"param": f"{sym},day,{beg_str},{end_str},80,qfq"}, timeout=10)
            r.raise_for_status()
            d = r.json().get("data", {}).get(sym, {})
            kl = d.get("qfqday") or d.get("day") or []
            if not kl:
                return None
            # [date, open, close, high, low, vol]
            closes = [float(x[2]) for x in kl]
            dates = [x[0] for x in kl]
            latest_price = closes[-1]
            latest_date = dates[-1]
            # 20-trading-day return up to latest
            ref_idx = max(0, len(closes) - 21)
            chg_20d = round((latest_price / closes[ref_idx] - 1.0) * 100, 2) if closes[ref_idx] > 0 else None

            # Return prior to signal_date (20 trading days ending on/before sig_date) -> anti-chasing check
            pre_idx = None
            for idx, dstr in enumerate(dates):
                if dstr <= sig_date:
                    pre_idx = idx
            pre_chg_20d = None
            if pre_idx is not None and pre_idx >= 1:
                base_i = max(0, pre_idx - 20)
                if closes[base_i] > 0:
                    pre_chg_20d = round((closes[pre_idx] / closes[base_i] - 1.0) * 100, 2)

            # Post-signal return (from T+1 open if available)
            post_chg = None
            for idx, dstr in enumerate(dates):
                if dstr > sig_date:
                    ent_open = float(kl[idx][1])
                    if ent_open > 0:
                        post_chg = round((latest_price / ent_open - 1.0) * 100, 2)
                    break

            return {
                "latest_price": round(latest_price, 2),
                "latest_date": latest_date,
                "chg_20d": chg_20d,
                "pre_chg_20d": pre_chg_20d,
                "post_chg": post_chg,
            }
        except Exception:
            time.sleep(0.4 * (attempt + 1))
    return None


def scan_stock_signals(start_str, end_str):
    signals_by_code = {}

    def add_sig(code, name, sig_type, sig_date, detail, strength=1.0):
        if not code:
            return
        if name and ("ST" in name.upper() or "退" in name):
            return
        entry = signals_by_code.setdefault(code, {
            "code": code,
            "name": name or code,
            "signals": [],
            "signal_types": set(),
            "latest_sig_date": sig_date,
            "crowded_warning": False,
        })
        if name:
            entry["name"] = name
        if sig_date > entry["latest_sig_date"]:
            entry["latest_sig_date"] = sig_date
        entry["signal_types"].add(sig_type)
        entry["signals"].append({
            "type": sig_type,
            "date": sig_date,
            "detail": detail,
            "strength": strength,
        })

    # 1. 大额股份回购 (REPURAMOUNTLOWER >= 5000万, by DIM_DATE)
    print("Scanning share repurchases...")
    hg_rows = fetch_datacenter_all(
        "RPTA_WEB_GETHGLIST_NEW", "DIM_DATE",
        flt=f"(DIM_DATE>='{start_str}')(DIM_DATE<='{end_str}')",
        columns="DIM_SCODE,SECURITYSHORTNAME,DIM_DATE,REPURAMOUNTLOWER,REPURAMOUNTLIMIT,REPURPRICECAP",
    )
    for r in hg_rows:
        code = clean_a_code(r.get("DIM_SCODE"))
        amt_lo = r.get("REPURAMOUNTLOWER")
        amt_hi = r.get("REPURAMOUNTLIMIT")
        dstr = str(r.get("DIM_DATE") or "")[:10]
        if code and amt_lo and float(amt_lo) >= 5e7:
            lo_yi = float(amt_lo) / 1e8
            hi_yi = float(amt_hi) / 1e8 if amt_hi else lo_yi
            cap = r.get("REPURPRICECAP")
            cap_txt = f"，上限价 {cap} 元" if cap else ""
            add_sig(
                code, r.get("SECURITYSHORTNAME"), "大额回购", dstr,
                f"回购 {lo_yi:.2f}~{hi_yi:.2f} 亿元{cap_txt}",
                strength=min(3.0, lo_yi),
            )

    # 2. 业绩翻倍预增 (预增/扭亏 & INCREASEL >= 100%, by NOTICE_DATE)
    print("Scanning earnings pre-announcements...")
    prd_rows = fetch_datacenter_all(
        "RPT_PUBLIC_OP_PREDICT", "NOTICE_DATE",
        flt=f"(NOTICE_DATE>='{start_str}')(NOTICE_DATE<='{end_str}')",
        columns="SECURITY_CODE,SECURITY_NAME_ABBR,NOTICE_DATE,REPORTDATE,FORECASTTYPE,INCREASEL,INCREASET",
    )
    seen_prd = set()
    for r in prd_rows:
        code = clean_a_code(r.get("SECURITY_CODE"))
        ftype = str(r.get("FORECASTTYPE") or "")
        inc_l = r.get("INCREASEL")
        inc_t = r.get("INCREASET")
        dstr = str(r.get("NOTICE_DATE") or "")[:10]
        if code and ftype in ("预增", "扭亏") and inc_l is not None and float(inc_l) >= 100.0:
            key = (code, dstr)
            if key in seen_prd:
                continue
            seen_prd.add(key)
            hi_txt = f"~{float(inc_t):.0f}%" if (inc_t is not None and float(inc_t) > float(inc_l)) else "%"
            rpt = str(r.get("REPORTDATE") or "")[:10]
            add_sig(
                code, r.get("SECURITY_NAME_ABBR"), "业绩翻倍", dstr,
                f"{ftype} {float(inc_l):.0f}{hi_txt}（报告期 {rpt}）",
                strength=min(3.0, float(inc_l) / 100.0),
            )

    # 3. 券商首次覆盖/上调买入 + 扎堆拥挤预警检测
    print("Scanning broker first-coverage / upgrades...")
    rep_url = "https://reportapi.eastmoney.com/report/list"
    all_rep = []
    page_size = 100
    base_p = {
        "industryCode": "*", "pageSize": str(page_size), "industry": "*",
        "rating": "", "ratingChange": "", "beginTime": start_str, "endTime": end_str,
        "fields": "", "qType": "0",
    }
    first = get_json(rep_url, {**base_p, "pageNo": "1"})
    hits = int(first.get("hits") or 0)
    all_rep.extend(first.get("data") or [])
    for p in range(2, math.ceil(hits / page_size) + 1):
        d = get_json(rep_url, {**base_p, "pageNo": str(p)})
        all_rep.extend(d.get("data") or [])

    # Count distinct brokers with 买入 in last 10 days to flag crowded recommendations
    ten_days_ago = (dt.date.fromisoformat(end_str) - dt.timedelta(days=10)).isoformat()
    recent_buy_orgs = {}
    for r in all_rep:
        c = clean_a_code(r.get("stockCode"))
        dstr = str(r.get("publishDate") or "")[:10]
        if c and r.get("emRatingName") == "买入" and dstr >= ten_days_ago:
            recent_buy_orgs.setdefault(c, set()).add(str(r.get("orgSName") or ""))

    seen_rep = set()
    for r in all_rep:
        code = clean_a_code(r.get("stockCode"))
        rc = str(r.get("ratingChange"))
        rating = str(r.get("emRatingName") or "")
        dstr = str(r.get("publishDate") or "")[:10]
        if code and rc in ("0", "2") and rating == "买入":
            key = (code, dstr, r.get("orgSName"))
            if key in seen_rep:
                continue
            seen_rep.add(key)
            tag = "评级调高" if rc == "0" else "首次覆盖"
            org = r.get("orgSName") or "券商"
            title = (r.get("title") or "")[:28]
            add_sig(
                code, r.get("stockName"), "首次覆盖", dstr,
                f"{org}·{tag}买入：{title}",
                strength=1.5 if rc == "0" else 1.0,
            )

    # Mark crowded stocks (>=3 distinct brokers in last 10 days)
    for code, item in signals_by_code.items():
        if len(recent_buy_orgs.get(code, set())) >= 3:
            item["crowded_warning"] = True
            item["crowded_broker_cnt"] = len(recent_buy_orgs[code])
        else:
            item["crowded_broker_cnt"] = len(recent_buy_orgs.get(code, set()))

    # Enrich with latest quotes (mcap) & K-line 20d return (anti-chasing)
    codes = sorted(signals_by_code.keys())
    print(f"Enriching {len(codes)} candidate stocks with quotes & 20d K-line...")
    tx_syms = [code_to_tx(c) for c in codes]
    quotes = fetch_tx_batch_quotes(tx_syms)

    session = requests.Session()
    session.headers.update({"User-Agent": HEADERS["User-Agent"]})
    kline_beg = (dt.date.fromisoformat(end_str) - dt.timedelta(days=80)).isoformat()
    kline_map = {}
    with ThreadPoolExecutor(max_workers=12) as ex:
        fut_map = {
            ex.submit(fetch_stock_kline_metrics, session, c, signals_by_code[c]["latest_sig_date"], kline_beg, end_str): c
            for c in codes
        }
        for fut in as_completed(fut_map):
            c = fut_map[fut]
            kline_map[c] = fut.result()

    output_list = []
    today_dt = dt.date.fromisoformat(end_str)
    for c in codes:
        item = signals_by_code[c]
        q = quotes.get(code_to_tx(c), {})
        km = kline_map.get(c) or {}
        name = q.get("name") or item["name"]
        if "ST" in name.upper() or "退" in name:
            continue

        sig_types = sorted(item["signal_types"])
        is_resonance = len(sig_types) >= 2
        chg_20d = km.get("chg_20d")
        pre_chg_20d = km.get("pre_chg_20d")
        overheated = (chg_20d is not None and chg_20d > 30.0) or (pre_chg_20d is not None and pre_chg_20d > 30.0)
        days_ago = (today_dt - dt.date.fromisoformat(item["latest_sig_date"])).days

        # Compute repurchase ratio (% of market cap) if applicable
        rep_ratio_pct = None
        mcap_yi = q.get("mcap_yi")
        if "大额回购" in sig_types and mcap_yi and mcap_yi > 0:
            for s_item in item["signals"]:
                if s_item["type"] == "大额回购":
                    try:
                        lo_yi = float(s_item["detail"].split("回购 ")[1].split("~")[0])
                        rep_ratio_pct = round(lo_yi / mcap_yi * 100.0, 2)
                    except Exception:
                        pass
                    break

        # Data-backed priority score:
        # resonance + hard signal + repurchase ratio + pre-20d pullback sweet spot - overheated/crowded/age
        score = 0.0
        if is_resonance:
            score += 45.0
        if "大额回购" in sig_types:
            score += 20.0
            if rep_ratio_pct is not None:
                score += min(24.0, rep_ratio_pct * 6.0)
        if "业绩翻倍" in sig_types:
            score += 20.0
        if "首次覆盖" in sig_types:
            score += 12.0
        if chg_20d is not None:
            if chg_20d <= -10.0:
                score += 12.0
            elif chg_20d <= 0.0:
                score += 8.0
        if overheated:
            score -= 30.0
        if item["crowded_warning"]:
            score -= 15.0
        score -= days_ago * 0.5

        # Deduplicate & sort individual signal details by date desc
        sigs_sorted = sorted(item["signals"], key=lambda x: x["date"], reverse=True)[:4]
        output_list.append({
            "code": c,
            "name": name,
            "signal_types": sig_types,
            "is_resonance": is_resonance,
            "latest_sig_date": item["latest_sig_date"],
            "days_ago": days_ago,
            "signals": sigs_sorted,
            "price": km.get("latest_price") or q.get("price"),
            "day_pct": q.get("pct"),
            "mcap_yi": mcap_yi,
            "rep_ratio_pct": rep_ratio_pct,
            "chg_20d": chg_20d,
            "pre_chg_20d": pre_chg_20d,
            "post_chg": km.get("post_chg"),
            "overheated": overheated,
            "crowded_warning": item["crowded_warning"],
            "crowded_broker_cnt": item["crowded_broker_cnt"],
            "score": round(score, 1),
        })

    output_list.sort(key=lambda x: (-x["score"], x["days_ago"]))
    return output_list


def scan_low_price_cbs(today_str):
    print("Scanning active convertible bonds...")
    rows = fetch_datacenter_all(
        "RPT_BOND_CB_LIST", "PUBLIC_START_DATE", flt="",
        columns="SECURITY_CODE,SECUCODE,SECURITY_NAME_ABBR,CONVERT_STOCK_CODE,SECURITY_SHORT_NAME,LISTING_DATE,DELIST_DATE,CEASE_DATE,EXPIRE_DATE,RATING,ACTUAL_ISSUE_SCALE,TRANSFER_PRICE,INITIAL_TRANSFER_PRICE,NOTICE_DATE_SH,EXECUTE_REASON_SH",
    )
    today_dt = dt.date.fromisoformat(today_str)
    active_cbs = []
    cb_tx_syms = []
    stk_tx_syms = set()

    for r in rows:
        if not r.get("LISTING_DATE") or r.get("DELIST_DATE"):
            continue
        list_d = str(r["LISTING_DATE"])[:10]
        if list_d > today_str:
            continue
        code = str(r.get("SECURITY_CODE") or "").zfill(6)
        secucode = r.get("SECUCODE") or ""
        cb_sym = code_to_tx(code, secucode=secucode)
        stk_code = clean_a_code(r.get("CONVERT_STOCK_CODE"))
        stk_sym = code_to_tx(stk_code) if stk_code else None
        active_cbs.append((r, code, cb_sym, stk_code, stk_sym))
        cb_tx_syms.append(cb_sym)
        if stk_sym:
            stk_tx_syms.add(stk_sym)

    print(f"Fetching quotes for {len(cb_tx_syms)} active CBs & {len(stk_tx_syms)} underlying stocks...")
    cb_quotes = fetch_tx_batch_quotes(cb_tx_syms)
    stk_quotes = fetch_tx_batch_quotes(sorted(stk_tx_syms))

    candidates = []
    for r, code, cb_sym, stk_code, stk_sym in active_cbs:
        q = cb_quotes.get(cb_sym)
        if not q or q["price"] <= 0:
            continue
        price = q["price"]
        if price < 70.0:
            continue  # 剔除高违约风险债

        # Check forced redemption or near maturity (<90 days)
        redeem_notice = str(r.get("NOTICE_DATE_SH") or "")[:10]
        expire_str = str(r.get("EXPIRE_DATE") or "")[:10]
        cease_str = str(r.get("CEASE_DATE") or "")[:10]
        near_expire = False
        days_left = None
        ref_end = cease_str or expire_str
        if len(ref_end) == 10:
            try:
                days_left = (dt.date.fromisoformat(ref_end) - today_dt).days
                if days_left < 90:
                    near_expire = True
            except ValueError:
                pass
        has_redeem_alert = bool(redeem_notice) or bool(r.get("EXECUTE_REASON_SH"))

        # Compute conversion value & premium ratio
        conv_price = r.get("TRANSFER_PRICE") or r.get("INITIAL_TRANSFER_PRICE")
        sq = stk_quotes.get(stk_sym, {}) if stk_sym else {}
        stk_price = sq.get("price", 0.0)
        stk_name = r.get("SECURITY_SHORT_NAME") or sq.get("name") or "-"
        # Exclude ST / delisting-risk underlying stocks to avoid credit default traps
        if "ST" in stk_name.upper() or "退" in stk_name:
            continue
        premium_pct = None
        double_low = None
        if conv_price and float(conv_price) > 0 and stk_price > 0:
            conv_val = (100.0 / float(conv_price)) * stk_price
            if conv_val > 0:
                premium_pct = round((price / conv_val - 1.0) * 100.0, 2)
                double_low = round(price + premium_pct, 2)

        scale = r.get("ACTUAL_ISSUE_SCALE")
        candidates.append({
            "code": code,
            "name": r.get("SECURITY_NAME_ABBR") or q["name"],
            "price": round(price, 3),
            "day_pct": q.get("pct"),
            "conv_price": round(float(conv_price), 3) if conv_price else None,
            "premium_pct": premium_pct,
            "double_low": double_low,
            "rating": r.get("RATING") or "-",
            "scale_yi": round(float(scale), 2) if scale else None,
            "stock_code": stk_code or "-",
            "stock_name": stk_name,
            "expire_date": expire_str or "-",
            "days_left": days_left,
            "redeem_alert": has_redeem_alert,
            "near_expire": near_expire,
        })

    # Clean pool (no forced redemption alert, >= 90 days to maturity) sorted by lowest price
    clean_pool = [c for c in candidates if not c["redeem_alert"] and not c["near_expire"]]
    clean_pool.sort(key=lambda x: x["price"])
    top_30 = clean_pool[:30]
    for i, item in enumerate(top_30, 1):
        item["rank"] = i
        item["is_top20"] = i <= 20
    return top_30, len(clean_pool)


def fetch_market_snapshot():
    syms = {"HS300": "sh000300", "ZZ1000": "sh000852", "ZZHL": "sh000922"}
    q = fetch_tx_batch_quotes(list(syms.values()))
    out = {}
    for k, sym in syms.items():
        if sym in q:
            out[k] = {"name": q[sym]["name"], "price": q[sym]["price"], "pct": q[sym]["pct"]}
    return out


def main():
    now = beijing_now()
    end_str = now.date().isoformat()
    start_str = (now.date() - dt.timedelta(days=LOOKBACK_DAYS)).isoformat()
    print(f"=== Running Mobile Scanner ({start_str} -> {end_str}, CST {now.strftime('%Y-%m-%d %H:%M')}) ===")

    stocks = scan_stock_signals(start_str, end_str)
    cbs, total_active_cb = scan_low_price_cbs(end_str)
    market = fetch_market_snapshot()

    # Summary stats
    n_7d_clean = sum(1 for x in stocks if x["days_ago"] <= 7 and not x["overheated"] and not x["crowded_warning"])
    n_resonance = sum(1 for x in stocks if x["is_resonance"])

    payload = {
        "updated_at": now.strftime("%Y-%m-%d %H:%M"),
        "scan_window": [start_str, end_str],
        "market": market,
        "summary": {
            "stocks_total_30d": len(stocks),
            "stocks_clean_7d": n_7d_clean,
            "stocks_resonance": n_resonance,
            "active_cb_pool": total_active_cb,
            "cb_top20_avg_price": round(sum(x["price"] for x in cbs[:20]) / max(len(cbs[:20]), 1), 2),
        },
        "stocks": stocks,
        "cbs": cbs,
    }

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"Saved {OUT_JSON}")
    print(f"Summary: {payload['summary']}")


if __name__ == "__main__":
    main()
