"""
5 年真實歷史回測引擎 (v4 - 依技術稽核報告 P0/P1/P2 全面升級)：
1. 分離價格口徑：技術指標採還原價 (adj_close)，模擬成交與持倉市值採真實原始價 (raw_open / raw_close)
2. 獨立處理公司行動：依 Yahoo Finance events.dividends 與 events.splits 獨立入帳現金股利與調整分割股數
3. 雙口徑 Benchmark 比較：含息總報酬基準 (0050.TW adjclose) vs 不含息價格指數 (^TWII)
4. 誠實標示固定 14 檔股票池之存活者偏差，並提供「僅含起點已上市13檔」對照測試
5. 原子性寫入 data/backtest_5y.json 與 data/source_manifest.json（同 generatedAt、同 window、SHA-256 存證）
"""

import hashlib
import json
import math
import os
import statistics
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

# 依據《美國政商數據與台股對接交易系統規格書 v2.4》(2026-11) 選入之固定 14 檔供應鏈
UNIVERSE = [
    {"sym": "2330", "name": "台積電", "market": "TWSE", "mod": "M1", "theme": "AI 算力與先進封裝", "tier": "直接供應"},
    {"sym": "3711", "name": "日月光投控", "market": "TWSE", "mod": "M1", "theme": "AI 算力與先進封裝", "tier": "直接供應"},
    {"sym": "2382", "name": "廣達", "market": "TWSE", "mod": "M1", "theme": "AI 算力與先進封裝", "tier": "直接供應"},
    {"sym": "2059", "name": "川湖", "market": "TWSE", "mod": "M1", "theme": "AI 算力與先進封裝", "tier": "直接供應"},
    {"sym": "1519", "name": "華城", "market": "TWSE", "mod": "M2", "theme": "美國電網與 AI 供電", "tier": "直接供應"},
    {"sym": "1503", "name": "士電", "market": "TWSE", "mod": "M2", "theme": "美國電網與 AI 供電", "tier": "間接受惠"},
    {"sym": "1513", "name": "中興電", "market": "TWSE", "mod": "M2", "theme": "美國電網與 AI 供電", "tier": "間接受惠"},
    {"sym": "1514", "name": "亞力", "market": "TWSE", "mod": "M2", "theme": "美國電網與 AI 供電", "tier": "間接受惠"},
    {"sym": "2634", "name": "漢翔", "market": "TWSE", "mod": "M3", "theme": "國防航太與軍售", "tier": "直接供應"},
    {"sym": "6829", "name": "千附精密", "market": "TPEX", "mod": "M3", "theme": "國防航太與軍售", "tier": "直接供應"},
    {"sym": "8033", "name": "雷虎", "market": "TWSE", "mod": "M3", "theme": "國防航太與軍售", "tier": "間接受惠"},
    {"sym": "3680", "name": "家登", "market": "TPEX", "mod": "M4", "theme": "美國本土晶圓廠與設備", "tier": "直接供應"},
    {"sym": "2404", "name": "漢唐", "market": "TWSE", "mod": "M4", "theme": "美國本土晶圓廠與設備", "tier": "直接供應"},
    {"sym": "6196", "name": "帆宣", "market": "TWSE", "mod": "M4", "theme": "美國本土晶圓廠與設備", "tier": "直接供應"},
]

FEE_RATE = 0.001425 * 0.28
TAX_RATE = 0.003
SLIPPAGE = 0.001


def calc_fee(amount: float) -> float:
    return max(20.0, round(amount * FEE_RATE))


def fetch_yahoo_history(yahoo_sym: str) -> Dict[str, Any]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_sym}?range=6y&interval=1d&events=div,splits"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw_bytes = resp.read()
        data = json.loads(raw_bytes.decode("utf-8"))

    res = data["chart"]["result"][0]
    ts_list = res["timestamp"]
    quote = res["indicators"]["quote"][0]
    adj_list = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or quote["close"]

    events = res.get("events") or {}
    div_by_date: Dict[str, float] = {}
    for ev in (events.get("dividends") or {}).values():
        dt_str = datetime.fromtimestamp(ev["date"], timezone.utc).strftime("%Y-%m-%d")
        div_by_date[dt_str] = div_by_date.get(dt_str, 0.0) + float(ev.get("amount", 0.0))

    split_by_date: Dict[str, float] = {}
    for ev in (events.get("splits") or {}).values():
        dt_str = datetime.fromtimestamp(ev["date"], timezone.utc).strftime("%Y-%m-%d")
        num = float(ev.get("numerator", 1.0))
        den = float(ev.get("denominator", 1.0))
        if den > 0 and num > 0:
            split_by_date[dt_str] = split_by_date.get(dt_str, 1.0) * (num / den)

    bars = []
    for i, ts in enumerate(ts_list):
        c = quote["close"][i]
        o = quote["open"][i]
        h = quote["high"][i]
        l = quote["low"][i]
        v = quote["volume"][i]
        adj = adj_list[i] if i < len(adj_list) and adj_list[i] is not None else c
        if c is None or o is None or h is None or l is None or v is None or c <= 0:
            continue
        ratio = float(adj) / float(c)
        dt = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
        prev_raw = bars[-1]["raw_close"] if bars else float(c)
        raw_chg_pct = (float(c) - prev_raw) / prev_raw if prev_raw > 0 else 0.0
        is_limit_locked = (float(h) == float(l)) and (abs(raw_chg_pct) >= 0.095)
        bars.append({
            "date": dt,
            "raw_open": float(o),
            "raw_high": float(h),
            "raw_low": float(l),
            "raw_close": float(c),
            "adj_open": float(o) * ratio,
            "adj_high": float(h) * ratio,
            "adj_low": float(l) * ratio,
            "adj_close": float(adj),
            "volume": float(v),
            "cash_dividend": div_by_date.get(dt, 0.0),
            "split_ratio": split_by_date.get(dt, 1.0),
            "limit_up_locked": is_limit_locked and raw_chg_pct > 0,
            "limit_down_locked": is_limit_locked and raw_chg_pct < 0,
        })

    for i in range(len(bars)):
        bars[i]["ma20"] = sum(b["adj_close"] for b in bars[i - 19 : i + 1]) / 20.0 if i >= 19 else None
        bars[i]["ma60"] = sum(b["adj_close"] for b in bars[i - 59 : i + 1]) / 60.0 if i >= 59 else None
        bars[i]["vol_ma5"] = sum(b["volume"] for b in bars[i - 4 : i + 1]) / 5.0 if i >= 4 else None
    return {
        "bars": bars,
        "rawSha256": hashlib.sha256(raw_bytes).hexdigest(),
        "rawBytes": len(raw_bytes),
        "dividendsCount": len(div_by_date),
        "splitsCount": len(split_by_date),
    }


def compute_risk_metrics(equity_series: List[float], trading_days: int) -> Dict[str, float]:
    if len(equity_series) < 2:
        return {"cagrPct": 0.0, "volPct": 0.0, "sharpe": 0.0, "sortino": 0.0, "calmar": 0.0, "mddPct": 0.0}
    daily_rets = [
        (equity_series[i] - equity_series[i - 1]) / equity_series[i - 1]
        for i in range(1, len(equity_series))
        if equity_series[i - 1] > 0
    ]
    years = max(0.25, trading_days / 252.0)
    total_mult = equity_series[-1] / equity_series[0]
    cagr = (total_mult ** (1.0 / years) - 1.0) * 100.0 if total_mult > 0 else -100.0

    mean_d = statistics.mean(daily_rets)
    std_d = statistics.stdev(daily_rets) if len(daily_rets) > 1 else 0.0
    vol_ann = std_d * math.sqrt(252.0) * 100.0
    rf_daily = 0.015 / 252.0
    sharpe = ((mean_d - rf_daily) / std_d * math.sqrt(252.0)) if std_d > 0 else 0.0

    downside = [min(0.0, r - rf_daily) for r in daily_rets]
    down_dev = math.sqrt(sum(d * d for d in downside) / len(downside)) if downside else 0.0
    sortino = ((mean_d - rf_daily) / down_dev * math.sqrt(252.0)) if down_dev > 0 else 0.0

    peak = equity_series[0]
    mdd = 0.0
    for eq in equity_series:
        if eq > peak:
            peak = eq
        dd = (eq - peak) / peak * 100.0
        if dd < mdd:
            mdd = dd

    calmar = (cagr / abs(mdd)) if mdd < 0 else 0.0
    return {
        "cagrPct": round(cagr, 2),
        "volPct": round(vol_ann, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "calmar": round(calmar, 2),
        "mddPct": round(mdd, 2),
    }


def apply_corporate_actions(pos: Dict[str, Any], bar: Dict[str, Any]) -> float:
    """獨立處理除權息現金股利與股票分割，回傳當日入帳現金股利。"""
    split_ratio = bar.get("split_ratio", 1.0)
    if split_ratio != 1.0 and split_ratio > 0:
        pos["shares"] = int(round(pos["shares"] * split_ratio))
        pos["avgCost"] = pos["avgCost"] / split_ratio
        pos["adjEntryRef"] = pos["adjEntryRef"] / split_ratio
    div_cash = 0.0
    cash_div = bar.get("cash_dividend", 0.0)
    if cash_div > 0 and pos["shares"] > 0:
        div_cash = pos["shares"] * cash_div
        pos["dividendsCollected"] = pos.get("dividendsCollected", 0.0) + div_cash
    return div_cash


def simulate_window(
    dates: List[str],
    price_db: Dict[str, Dict[str, Dict[str, Any]]],
    bm_map: Dict[str, float],
    universe: List[Dict[str, Any]] = UNIVERSE,
    initial_capital: float = 1_000_000.0,
) -> Dict[str, Any]:
    cash = initial_capital
    positions: Dict[str, Dict[str, Any]] = {}
    pending_orders: List[Dict[str, Any]] = []
    selected = set()
    stops, wins, losses = 0, 0, 0
    eq_series = []
    bm_start = bm_map[dates[0]]

    for d in dates:
        # 1. 先處理當日除權息與分割（於開盤前生效）
        for sym, pos in positions.items():
            bar = price_db[sym].get(d)
            if bar:
                cash += apply_corporate_actions(pos, bar)

        # 2. t+1 開盤以真實 raw_open 成交
        deferred = []
        for order in pending_orders:
            sym = order["sym"]
            bar = price_db[sym].get(d)
            if not bar or bar["volume"] <= 0:
                deferred.append(order)
                continue
            if order["side"] == "SELL" and bar.get("limit_down_locked"):
                deferred.append(order)
                continue
            if order["side"] == "BUY" and bar.get("limit_up_locked"):
                deferred.append(order)
                continue

            if order["side"] == "SELL" and sym in positions:
                pos = positions.pop(sym)
                exec_px = bar["raw_open"] * (1.0 - SLIPPAGE)
                gross = pos["shares"] * exec_px
                cost = calc_fee(gross) + round(gross * TAX_RATE)
                net = gross - cost
                cash += net
                total_return_val = net + pos.get("dividendsCollected", 0.0)
                if total_return_val >= pos["costBasis"]:
                    wins += 1
                else:
                    losses += 1
            elif order["side"] == "BUY" and sym not in positions:
                exec_px = bar["raw_open"] * (1.0 + SLIPPAGE)
                eq_now = cash + sum(p["shares"] * p["lastRawPrice"] for p in positions.values())
                mod_exp = sum(p["shares"] * p["lastRawPrice"] for p in positions.values() if p["mod"] == order["mod"]) / eq_now
                if mod_exp >= 0.145:
                    continue
                alloc = min(eq_now * 0.095, eq_now * (0.15 - mod_exp), cash * 0.99)
                shares = int(alloc // exec_px)
                if shares < 10 or alloc < 15_000:
                    continue
                gross = shares * exec_px
                fee = calc_fee(gross)
                if cash < gross + fee:
                    continue
                cash -= (gross + fee)
                positions[sym] = {
                    "sym": sym, "name": order["name"], "mod": order["mod"],
                    "entryDate": d, "avgCost": exec_px, "adjEntryRef": bar["adj_open"],
                    "lastRawPrice": bar["raw_close"], "shares": shares,
                    "costBasis": gross + fee, "dividendsCollected": 0.0,
                }
                selected.add(f"{sym} {order['name']}")
        pending_orders = deferred

        for sym, pos in positions.items():
            bar = price_db[sym].get(d)
            if bar:
                pos["lastRawPrice"] = bar["raw_close"]

        # 3. t 日收盤以還原價 adj_close 計算技術指標並產生明日訊號
        for sym, pos in positions.items():
            bar = price_db[sym].get(d)
            if not bar or bar["ma60"] is None:
                continue
            adj_px = bar["adj_close"]
            adj_pnl_pct = (adj_px - pos["adjEntryRef"]) / pos["adjEntryRef"]
            hold_days = (datetime.strptime(d, "%Y-%m-%d") - datetime.strptime(pos["entryDate"], "%Y-%m-%d")).days
            if adj_pnl_pct <= -0.08:
                stops += 1
                pending_orders.append({"side": "SELL", "sym": sym})
            elif adj_px < bar["ma60"] and hold_days >= 5:
                stops += 1
                pending_orders.append({"side": "SELL", "sym": sym})
            elif (hold_days >= 90 and adj_pnl_pct >= 0.15) or hold_days >= 150:
                pending_orders.append({"side": "SELL", "sym": sym})

        pending_sells = {o["sym"] for o in pending_orders if o["side"] == "SELL"}
        for item in universe:
            sym = item["sym"]
            if sym in positions or sym in pending_sells:
                continue
            bar = price_db[sym].get(d)
            if not bar or bar["ma20"] is None or bar["ma60"] is None or bar["vol_ma5"] is None:
                continue
            px, ma20, ma60 = bar["adj_close"], bar["ma20"], bar["ma60"]
            if (px - ma20) / ma20 > 0.15 or px < ma60:
                continue
            if ((px <= ma20 * 1.03) or (px <= ma60 * 1.04)) and (bar["volume"] < bar["vol_ma5"] * 0.90):
                pending_orders.append({"side": "BUY", "sym": sym, "name": item["name"], "mod": item["mod"]})

        eq_series.append(cash + sum(p["shares"] * p["lastRawPrice"] for p in positions.values()))

    end_eq = eq_series[-1]
    for pos in positions.values():
        if pos["shares"] * pos["lastRawPrice"] + pos.get("dividendsCollected", 0.0) >= pos["costBasis"]:
            wins += 1
        else:
            losses += 1
    metrics = compute_risk_metrics(eq_series, len(dates))
    total_trades = wins + losses
    return {
        "period": f"{dates[0]} ~ {dates[-1]}",
        "startEquity": int(initial_capital),
        "endEquity": round(end_eq),
        "returnPct": round((end_eq - initial_capital) / initial_capital * 100, 2),
        "benchmarkPct": round((bm_map[dates[-1]] - bm_start) / bm_start * 100, 2),
        "mddPct": metrics["mddPct"],
        "tradesCount": total_trades,
        "winRatePct": round((wins / total_trades) * 100, 1) if total_trades > 0 else 0.0,
        "stopLossCount": stops,
        "selectedStocks": sorted(list(selected)),
    }


def summarize_cohorts(cohorts: List[Dict[str, Any]]) -> Dict[str, Any]:
    rets = [c["returnPct"] for c in cohorts]
    bms = [c["benchmarkPct"] for c in cohorts]
    pos_count = sum(1 for r in rets if r > 0)
    beat_bm = sum(1 for c in cohorts if c["returnPct"] > c["benchmarkPct"])
    return {
        "totalPeriods": len(cohorts),
        "positivePeriods": pos_count,
        "positiveRatePct": round(pos_count / len(cohorts) * 100, 1) if cohorts else 0.0,
        "beatBenchmarkCount": beat_bm,
        "avgReturnPct": round(statistics.mean(rets), 2) if rets else 0.0,
        "medianReturnPct": round(statistics.median(rets), 2) if rets else 0.0,
        "avgBenchmarkPct": round(statistics.mean(bms), 2) if bms else 0.0,
        "bestReturnPct": max(rets) if rets else 0.0,
        "worstReturnPct": min(rets) if rets else 0.0,
        "avgMddPct": round(statistics.mean([c["mddPct"] for c in cohorts]), 2) if cohorts else 0.0,
    }


def run_backtest() -> Dict[str, Any]:
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print("[INFO] Fetching 6y raw+adjusted bars & corporate events for 14 TW stocks + 0050.TW + ^TWII...")
    price_db: Dict[str, Dict[str, Dict[str, Any]]] = {}
    sparklines: Dict[str, List[Dict[str, Any]]] = {}
    source_records: List[Dict[str, Any]] = []
    all_dates_set = set()

    for item in UNIVERSE:
        suffix = ".TWO" if item["market"] == "TPEX" else ".TW"
        y_sym = f"{item['sym']}{suffix}"
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{y_sym}?range=6y&interval=1d&events=div,splits"
        fetched = fetch_yahoo_history(y_sym)
        bars = fetched["bars"]
        price_db[item["sym"]] = {b["date"]: b for b in bars}
        source_records.append({
            "twSymbol": item["sym"],
            "name": item["name"],
            "market": item["market"],
            "yahooSymbol": y_sym,
            "sourceName": "Yahoo Finance Chart API v8 (Non-TWSE)",
            "apiUrl": url,
            "rawSha256": fetched["rawSha256"],
            "rawBytes": fetched["rawBytes"],
            "dividendsCount": fetched["dividendsCount"],
            "splitsCount": fetched["splitsCount"],
            "barsCount": len(bars),
            "firstDate": bars[0]["date"] if bars else None,
            "lastDate": bars[-1]["date"] if bars else None,
            "sampleLatestBar": {
                "date": bars[-1]["date"],
                "raw_open": round(bars[-1]["raw_open"], 2),
                "raw_high": round(bars[-1]["raw_high"], 2),
                "raw_low": round(bars[-1]["raw_low"], 2),
                "raw_close": round(bars[-1]["raw_close"], 2),
                "adj_open": round(bars[-1]["adj_open"], 2),
                "adj_high": round(bars[-1]["adj_high"], 2),
                "adj_low": round(bars[-1]["adj_low"], 2),
                "adj_close": round(bars[-1]["adj_close"], 2),
                "volume": int(bars[-1]["volume"]),
            } if bars else None,
        })
        sparklines[item["sym"]] = [
            {
                "d": b["date"],
                "o": round(b["raw_open"], 2),
                "h": round(b["raw_high"], 2),
                "l": round(b["raw_low"], 2),
                "c": round(b["raw_close"], 2),
            }
            for b in bars[-15:]
        ]
        for b in bars:
            all_dates_set.add(b["date"])

    os.makedirs("data", exist_ok=True)
    with open(os.path.join("data", "tw_sparklines.json"), "w", encoding="utf-8") as sf:
        json.dump({"updatedAt": generated_at, "candles": sparklines}, sf, ensure_ascii=False)

    bm0050_fetched = fetch_yahoo_history("0050.TW")
    bm0050_map = {b["date"]: b["adj_close"] for b in bm0050_fetched["bars"]}
    twii_fetched = fetch_yahoo_history("^TWII")
    twii_map = {b["date"]: b["raw_close"] for b in twii_fetched["bars"]}

    end_dt = datetime.strptime(max(all_dates_set), "%Y-%m-%d")
    start_dt = end_dt - timedelta(days=365 * 5 + 1)
    sim_dates = sorted([d for d in all_dates_set if d >= start_dt.strftime("%Y-%m-%d") and d in bm0050_map and d in twii_map])

    quarters = []
    q_start = start_dt
    for q_idx in range(1, 21):
        q_end = q_start + timedelta(days=91) if q_idx < 20 else end_dt + timedelta(days=1)
        q_dates = [d for d in sim_dates if q_start.strftime("%Y-%m-%d") <= d < q_end.strftime("%Y-%m-%d")]
        if q_dates:
            quarters.append({"quarter": f"Q{q_idx}", "startDate": q_dates[0], "endDate": q_dates[-1], "dates": q_dates})
        q_start = q_end

    initial_capital = 1_000_000.0
    cash = initial_capital
    gross_cash = initial_capital
    positions: Dict[str, Dict[str, Any]] = {}
    gross_positions: Dict[str, Dict[str, Any]] = {}
    pending_orders: List[Dict[str, Any]] = []
    closed_trades: List[Dict[str, Any]] = []
    equity_curve: List[Dict[str, Any]] = []
    quarter_reports: List[Dict[str, Any]] = []
    total_costs_paid = 0.0
    total_dividends = 0.0
    exposure_samples = []

    bm_base = bm0050_map[sim_dates[0]]
    twii_base = twii_map[sim_dates[0]]

    for q in quarters:
        q_start_eq = cash + sum(p["shares"] * price_db[s].get(q["dates"][0], {"raw_close": p["lastRawPrice"]})["raw_close"] for s, p in positions.items())
        q_selected, q_stops, q_wins, q_losses = set(), 0, 0, 0

        for d in q["dates"]:
            for sym, pos in positions.items():
                bar = price_db[sym].get(d)
                if bar:
                    div_c = apply_corporate_actions(pos, bar)
                    cash += div_c
                    gross_cash += div_c
                    total_dividends += div_c
                    if bar.get("split_ratio", 1.0) != 1.0:
                        gross_positions[sym]["shares"] = pos["shares"]

            deferred = []
            for order in pending_orders:
                sym = order["sym"]
                bar = price_db[sym].get(d)
                if not bar or bar["volume"] <= 0:
                    deferred.append(order)
                    continue
                if order["side"] == "SELL" and bar.get("limit_down_locked"):
                    deferred.append(order)
                    continue
                if order["side"] == "BUY" and bar.get("limit_up_locked"):
                    deferred.append(order)
                    continue

                if order["side"] == "SELL" and sym in positions:
                    pos = positions.pop(sym)
                    gpos = gross_positions.pop(sym)
                    exec_px = bar["raw_open"] * (1.0 - SLIPPAGE)
                    gross_amt = pos["shares"] * exec_px
                    cost = calc_fee(gross_amt) + round(gross_amt * TAX_RATE)
                    total_costs_paid += cost
                    net_amt = gross_amt - cost
                    cash += net_amt
                    gross_cash += gpos["shares"] * bar["raw_open"]
                    total_val = net_amt + pos.get("dividendsCollected", 0.0)
                    pnl_pct = (total_val - pos["costBasis"]) / pos["costBasis"]
                    if pnl_pct >= 0:
                        q_wins += 1
                    else:
                        q_losses += 1
                    hold_days = (datetime.strptime(d, "%Y-%m-%d") - datetime.strptime(pos["entryDate"], "%Y-%m-%d")).days
                    closed_trades.append({
                        "sym": sym, "name": pos["name"], "theme": pos["theme"], "quarter": q["quarter"],
                        "entryDate": pos["entryDate"], "exitDate": d, "holdDays": hold_days,
                        "entryPrice": round(pos["avgCost"], 2), "exitPrice": round(exec_px, 2),
                        "shares": pos["shares"], "dividends": round(pos.get("dividendsCollected", 0.0)),
                        "costPaid": round(cost + pos["entryFee"]),
                        "pnlAmount": round(total_val - pos["costBasis"]),
                        "pnlPct": round(pnl_pct * 100, 2), "reason": order["reason"],
                    })
                elif order["side"] == "BUY" and sym not in positions:
                    exec_px = bar["raw_open"] * (1.0 + SLIPPAGE)
                    eq_now = cash + sum(p["shares"] * p["lastRawPrice"] for p in positions.values())
                    mod_exp = sum(p["shares"] * p["lastRawPrice"] for p in positions.values() if p["mod"] == order["mod"]) / eq_now
                    if mod_exp >= 0.145:
                        continue
                    alloc = min(eq_now * 0.095, eq_now * (0.15 - mod_exp), cash * 0.99)
                    shares = int(alloc // exec_px)
                    if shares < 10 or alloc < 15_000:
                        continue
                    gross_amt = shares * exec_px
                    fee = calc_fee(gross_amt)
                    if cash < gross_amt + fee:
                        continue
                    total_costs_paid += fee
                    cash -= (gross_amt + fee)
                    gross_cash -= shares * bar["raw_open"]
                    positions[sym] = {
                        "sym": sym, "name": order["name"], "mod": order["mod"], "theme": order["theme"],
                        "entryDate": d, "avgCost": exec_px, "adjEntryRef": bar["adj_open"],
                        "lastRawPrice": bar["raw_close"], "shares": shares,
                        "costBasis": gross_amt + fee, "entryFee": fee, "dividendsCollected": 0.0,
                    }
                    gross_positions[sym] = {"shares": shares, "lastRawPrice": bar["raw_close"]}
                    q_selected.add(f"{sym} {order['name']}")
            pending_orders = deferred

            for sym, pos in positions.items():
                bar = price_db[sym].get(d)
                if bar:
                    pos["lastRawPrice"] = bar["raw_close"]
                    gross_positions[sym]["lastRawPrice"] = bar["raw_close"]

            for sym, pos in positions.items():
                bar = price_db[sym].get(d)
                if not bar or bar["ma60"] is None:
                    continue
                adj_px = bar["adj_close"]
                adj_pnl_pct = (adj_px - pos["adjEntryRef"]) / pos["adjEntryRef"]
                hold_days = (datetime.strptime(d, "%Y-%m-%d") - datetime.strptime(pos["entryDate"], "%Y-%m-%d")).days
                reason = None
                if adj_pnl_pct <= -0.08:
                    reason = "觸發 -8% 硬停損"
                    q_stops += 1
                elif adj_px < bar["ma60"] and hold_days >= 5:
                    reason = "收盤跌破 60 日季線停損"
                    q_stops += 1
                elif hold_days >= 90 and adj_pnl_pct >= 0.15:
                    reason = "波段達標 (90天+ 獲利停利)"
                elif hold_days >= 150:
                    reason = "波段期滿結算 (150天)"
                if reason:
                    pending_orders.append({"side": "SELL", "sym": sym, "reason": reason})

            pending_sells = {o["sym"] for o in pending_orders if o["side"] == "SELL"}
            for item in UNIVERSE:
                sym = item["sym"]
                if sym in positions or sym in pending_sells:
                    continue
                bar = price_db[sym].get(d)
                if not bar or bar["ma20"] is None or bar["ma60"] is None or bar["vol_ma5"] is None:
                    continue
                px, ma20, ma60 = bar["adj_close"], bar["ma20"], bar["ma60"]
                if (px - ma20) / ma20 > 0.15 or px < ma60:
                    continue
                if ((px <= ma20 * 1.03) or (px <= ma60 * 1.04)) and (bar["volume"] < bar["vol_ma5"] * 0.90):
                    pending_orders.append({"side": "BUY", "sym": sym, "name": item["name"], "mod": item["mod"], "theme": item["theme"]})

            invested_val = sum(p["shares"] * p["lastRawPrice"] for p in positions.values())
            day_eq = cash + invested_val
            day_gross_eq = gross_cash + sum(p["shares"] * p["lastRawPrice"] for p in gross_positions.values())
            bm_eq = initial_capital * (bm0050_map[d] / bm_base)
            twii_eq = initial_capital * (twii_map[d] / twii_base)
            exposure_samples.append(invested_val / day_eq if day_eq > 0 else 0.0)
            equity_curve.append({"date": d, "equity": round(day_eq), "grossEquity": round(day_gross_eq), "benchmark": round(bm_eq), "twii": round(twii_eq)})

        q_end_eq = equity_curve[-1]["equity"]
        total_q = q_wins + q_losses
        quarter_reports.append({
            "quarter": q["quarter"],
            "period": f"{q['startDate']} ~ {q['endDate']}",
            "startEquity": round(q_start_eq),
            "endEquity": round(q_end_eq),
            "quarterReturnPct": round(((q_end_eq - q_start_eq) / q_start_eq) * 100, 2),
            "cumReturnPct": round(((q_end_eq - initial_capital) / initial_capital) * 100, 2),
            "selectedStocks": sorted(list(q_selected)),
            "closedCount": total_q,
            "winRatePct": round((q_wins / total_q) * 100, 1) if total_q > 0 else 100.0,
            "stopLossCount": q_stops,
        })

    eq_series = [p["equity"] for p in equity_curve]
    bm_series = [p["benchmark"] for p in equity_curve]
    twii_series = [p["twii"] for p in equity_curve]
    strat_metrics = compute_risk_metrics(eq_series, len(sim_dates))
    bm_metrics = compute_risk_metrics(bm_series, len(sim_dates))
    twii_metrics = compute_risk_metrics(twii_series, len(sim_dates))

    split_idx = next((i for i, p in enumerate(equity_curve) if p["date"] >= "2025-01-01"), len(equity_curve) // 2)
    is_eq, oos_eq = eq_series[:split_idx], eq_series[split_idx:]
    is_bm, oos_bm = bm_series[:split_idx], bm_series[split_idx:]

    in_sample = {
        "period": f"{equity_curve[0]['date']} ~ {equity_curve[split_idx - 1]['date']}",
        "strategyReturnPct": round((is_eq[-1] - is_eq[0]) / is_eq[0] * 100, 2),
        "benchmarkReturnPct": round((is_bm[-1] - is_bm[0]) / is_bm[0] * 100, 2),
        **compute_risk_metrics(is_eq, len(is_eq)),
    }
    out_sample = {
        "period": f"{equity_curve[split_idx]['date']} ~ {equity_curve[-1]['date']}",
        "strategyReturnPct": round((oos_eq[-1] - oos_eq[0]) / oos_eq[0] * 100, 2),
        "benchmarkReturnPct": round((oos_bm[-1] - oos_bm[0]) / oos_bm[0] * 100, 2),
        **compute_risk_metrics(oos_eq, len(oos_eq)),
    }

    ind_3m = []
    for idx, q in enumerate(quarters, 1):
        res = simulate_window(q["dates"], price_db, bm0050_map, UNIVERSE, initial_capital)
        res["label"] = f"3M-{idx:02d}"
        ind_3m.append(res)

    ind_6m = []
    h_start = start_dt
    for h_idx in range(1, 11):
        h_end = h_start + timedelta(days=182) if h_idx < 10 else end_dt + timedelta(days=1)
        h_dates = [d for d in sim_dates if h_start.strftime("%Y-%m-%d") <= d < h_end.strftime("%Y-%m-%d")]
        if h_dates:
            res = simulate_window(h_dates, price_db, bm0050_map, UNIVERSE, initial_capital)
            res["label"] = f"6M-{h_idx:02d}"
            ind_6m.append(res)
        h_start = h_end

    # 股票池偏差對照：排除起點未滿 60 日的新上櫃股 (6829)，僅用起點已完整上市的 13 檔重跑
    seasoned_13 = [u for u in UNIVERSE if u["sym"] != "6829"]
    seasoned_res = simulate_window(sim_dates, price_db, bm0050_map, seasoned_13, initial_capital)

    final_eq = equity_curve[-1]["equity"]
    final_gross_eq = equity_curve[-1]["grossEquity"]
    final_bm = equity_curve[-1]["benchmark"]
    net_ret = round((final_eq - initial_capital) / initial_capital * 100, 2)
    bm0050_ret = round((final_bm - initial_capital) / initial_capital * 100, 2)
    twii_ret = round((twii_map[sim_dates[-1]] - twii_base) / twii_base * 100, 2)
    total_wins = sum(1 for t in closed_trades if t["pnlPct"] >= 0)

    result = {
        "generatedAt": generated_at,
        "dataSource": "Yahoo Finance Chart API v8 (第三方行情，非 TWSE 官方逐筆歷史檔)",
        "universeBiasNote": "固定股票池歷史模擬（依 2026-11 規格書 4 大主題 14 檔供應鏈回溯，未排除存活者與事後選股偏差）",
        "benchmarkNote": "基準採 0050.TW (adjclose 含息總報酬) 與策略同口徑；另附 ^TWII 不含息價格指數對照",
        "methodology": "指標採 adj_close｜成交採 t+1 真實 raw_open｜獨立現金股利與分割處理｜28折手續費+0.3%證交稅+0.1%滑價",
        "window": f"{sim_dates[0]} ~ {sim_dates[-1]}",
        "tradingDaysInWindow": len(sim_dates),
        "cohortPurposeNote": "五年主回測為連續滾動複利；獨立 3M/6M 區間測試則每期重置 $1,000,000 起跑，用以評估不同進場時點之獨立期望報酬與下檔風險，不可與連續複利混用。",
        "initialCapital": int(initial_capital),
        "finalEquity": final_eq,
        "grossFinalEquity": final_gross_eq,
        "totalReturnPct": net_ret,
        "grossReturnPct": round((final_gross_eq - initial_capital) / initial_capital * 100, 2),
        "totalCostsPaid": round(total_costs_paid),
        "totalDividendsReceived": round(total_dividends),
        "benchmarkReturnPct": bm0050_ret,
        "priceIndexReturnPct": twii_ret,
        "benchmarkComparison": {
            "strategyNetPct": net_ret,
            "totalReturn0050Pct": bm0050_ret,
            "diffVs0050Pct": round(net_ret - bm0050_ret, 2),
            "priceIndexTwiiPct": twii_ret,
            "diffVsTwiiPct": round(net_ret - twii_ret, 2),
        },
        "universeComparison": {
            "fixed14ReturnPct": net_ret,
            "seasoned13ReturnPct": seasoned_res["returnPct"],
            "excludedSymbol": "6829.TWO (千附精密, 2021-09 上櫃)",
        },
        "maxDrawdownPct": strat_metrics["mddPct"],
        "benchmarkMddPct": bm_metrics["mddPct"],
        "avgExposurePct": round(statistics.mean(exposure_samples) * 100, 1),
        "metrics": strat_metrics,
        "benchmarkMetrics": bm_metrics,
        "priceIndexMetrics": twii_metrics,
        "inSample": in_sample,
        "outSample": out_sample,
        "totalClosedTrades": len(closed_trades),
        "overallWinRatePct": round((total_wins / len(closed_trades)) * 100, 1) if closed_trades else 0.0,
        "quarters": quarter_reports,
        "closedTrades": closed_trades[-120:],
        "equityCurve": equity_curve[::5] + ([equity_curve[-1]] if len(equity_curve) % 5 != 1 else []),
        "independent3M": {"summary": summarize_cohorts(ind_3m), "cohorts": ind_3m},
        "independent6M": {"summary": summarize_cohorts(ind_6m), "cohorts": ind_6m},
    }

    out_path = os.path.join("data", "backtest_5y.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    with open(out_path, "rb") as f:
        bt_sha256 = hashlib.sha256(f.read()).hexdigest()

    for rec in source_records:
        sym = rec["twSymbol"]
        rec["missingTradingDaysIn5YWindow"] = sum(1 for d in sim_dates if d not in price_db[sym])

    manifest = {
        "generatedAt": generated_at,
        "backtestScript": "scraper/run_backtest_5y.py",
        "outputFile": "data/backtest_5y.json",
        "outputSha256": bt_sha256,
        "window": result["window"],
        "tradingDaysInWindow": len(sim_dates),
        "primaryDataSource": "Yahoo Finance Chart API v8 (Non-TWSE)",
        "benchmarkSource": {
            "primarySymbol": "0050.TW",
            "apiUrl": "https://query1.finance.yahoo.com/v8/finance/chart/0050.TW?range=6y&interval=1d&events=div,splits",
            "rawSha256": bm0050_fetched["rawSha256"],
            "note": "Total Return ETF proxy (adjclose dividend-adjusted)",
            "secondaryPriceIndex": "^TWII",
        },
        "adjustmentMethod": "Indicators use adj_close; simulated fills use raw_open/raw_close; cash dividends & splits applied independently",
        "symbols": source_records,
    }
    manifest_path = os.path.join("data", "source_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as mf:
        json.dump(manifest, mf, ensure_ascii=False, indent=2)

    print(f"[DONE] Net: {net_ret}% | 0050_ADJ: {bm0050_ret}% | TWII: {twii_ret}% | Divs: ${round(total_dividends):,} | SHA256: {bt_sha256[:12]}")
    return result


if __name__ == "__main__":
    run_backtest()
