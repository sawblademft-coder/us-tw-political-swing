"""
5 年真實歷史回測引擎 (v3 - 依評估報告書第一/二階段升級)：
1. 採用 adjclose 還原除權息價格計算指標與報酬（等比例還原 open/high/low）
2. 消除前視偏誤：t 日收盤產生訊號，t+1 日開盤價成交（vol=0 跳過）
3. 逐筆台股交易成本模型：28折手續費 (0.04%, 最低20元) + 賣出證交稅 (0.3%) + 單邊滑價 (0.1%)
4. 進階風險指標：CAGR、年化波動、Sharpe、Sortino、Calmar、平均曝險、樣本內(2021-2024) vs 樣本外(2025-2026)
5. 同步產出 data/tw_sparklines.json (近 15 日 K 線 O/H/L/C) 供前端 Watchlist 繪製迷你 K 線
"""

import hashlib
import json
import math
import os
import statistics
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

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

FEE_RATE = 0.001425 * 0.28  # 28折電子下單手續費 (~0.0399%)
TAX_RATE = 0.003            # 賣出證交稅 0.3%
SLIPPAGE = 0.001            # 單邊滑價 0.1%


def calc_fee(amount: float) -> float:
    return max(20.0, round(amount * FEE_RATE))


def fetch_yahoo_history(yahoo_sym: str) -> Dict[str, Any]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_sym}?range=6y&interval=1d"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw_bytes = resp.read()
        data = json.loads(raw_bytes.decode("utf-8"))

    res = data["chart"]["result"][0]
    ts_list = res["timestamp"]
    quote = res["indicators"]["quote"][0]
    adj_list = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or quote["close"]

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
            "raw_close": float(c),
            "open": float(o) * ratio,
            "high": float(h) * ratio,
            "low": float(l) * ratio,
            "close": float(adj),
            "vol": float(v),
            "limit_up_locked": is_limit_locked and raw_chg_pct > 0,
            "limit_down_locked": is_limit_locked and raw_chg_pct < 0,
        })

    for i in range(len(bars)):
        bars[i]["ma20"] = sum(b["close"] for b in bars[i - 19 : i + 1]) / 20.0 if i >= 19 else None
        bars[i]["ma60"] = sum(b["close"] for b in bars[i - 59 : i + 1]) / 60.0 if i >= 59 else None
        bars[i]["vol_ma5"] = sum(b["vol"] for b in bars[i - 4 : i + 1]) / 5.0 if i >= 4 else None
    return {
        "bars": bars,
        "rawSha256": hashlib.sha256(raw_bytes).hexdigest(),
        "rawBytes": len(raw_bytes),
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


def simulate_window(
    dates: List[str],
    price_db: Dict[str, Dict[str, Dict[str, Any]]],
    twii_map: Dict[str, float],
    initial_capital: float = 1_000_000.0,
) -> Dict[str, Any]:
    cash = initial_capital
    positions: Dict[str, Dict[str, Any]] = {}
    pending_orders: List[Dict[str, Any]] = []
    selected = set()
    stops, wins, losses = 0, 0, 0
    eq_series = []
    twii_start = twii_map[dates[0]]

    for d in dates:
        # 1. t+1 開盤執行昨日排程下單（漲跌停鎖死則順延）
        deferred_orders = []
        for order in pending_orders:
            sym = order["sym"]
            bar = price_db[sym].get(d)
            if not bar or bar["vol"] <= 0:
                deferred_orders.append(order)
                continue
            if order["side"] == "SELL" and bar.get("limit_down_locked"):
                deferred_orders.append(order)
                continue
            if order["side"] == "BUY" and bar.get("limit_up_locked"):
                deferred_orders.append(order)
                continue
            if order["side"] == "SELL" and sym in positions:
                pos = positions.pop(sym)
                exec_px = bar["open"] * (1.0 - SLIPPAGE)
                gross = pos["shares"] * exec_px
                cost = calc_fee(gross) + round(gross * TAX_RATE)
                net = gross - cost
                cash += net
                pnl_pct = (net - pos["costBasis"]) / pos["costBasis"]
                if pnl_pct >= 0:
                    wins += 1
                else:
                    losses += 1
            elif order["side"] == "BUY" and sym not in positions:
                exec_px = bar["open"] * (1.0 + SLIPPAGE)
                eq_now = cash + sum(p["shares"] * p["lastPrice"] for p in positions.values())
                mod_exp = sum(p["shares"] * p["lastPrice"] for p in positions.values() if p["mod"] == order["mod"]) / eq_now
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
                    "entryDate": d, "avgCost": exec_px, "lastPrice": bar["close"],
                    "shares": shares, "costBasis": gross + fee,
                }
                selected.add(f"{sym} {order['name']}")
        pending_orders = deferred_orders

        for sym, pos in positions.items():
            bar = price_db[sym].get(d)
            if bar:
                pos["lastPrice"] = bar["close"]

        # 2. t 日收盤評估出場與進場訊號（掛單給 t+1 開盤）
        for sym, pos in positions.items():
            bar = price_db[sym].get(d)
            if not bar or bar["ma60"] is None:
                continue
            px = bar["close"]
            pnl_pct = (px - pos["avgCost"]) / pos["avgCost"]
            hold_days = (datetime.strptime(d, "%Y-%m-%d") - datetime.strptime(pos["entryDate"], "%Y-%m-%d")).days
            if pnl_pct <= -0.08:
                stops += 1
                pending_orders.append({"side": "SELL", "sym": sym})
            elif px < bar["ma60"] and hold_days >= 5:
                stops += 1
                pending_orders.append({"side": "SELL", "sym": sym})
            elif (hold_days >= 90 and pnl_pct >= 0.15) or hold_days >= 150:
                pending_orders.append({"side": "SELL", "sym": sym})

        pending_sells = {o["sym"] for o in pending_orders if o["side"] == "SELL"}
        for item in UNIVERSE:
            sym = item["sym"]
            if sym in positions or sym in pending_sells:
                continue
            bar = price_db[sym].get(d)
            if not bar or bar["ma20"] is None or bar["ma60"] is None or bar["vol_ma5"] is None:
                continue
            px, ma20, ma60 = bar["close"], bar["ma20"], bar["ma60"]
            if (px - ma20) / ma20 > 0.15 or px < ma60:
                continue
            if ((px <= ma20 * 1.03) or (px <= ma60 * 1.04)) and (bar["vol"] < bar["vol_ma5"] * 0.90):
                pending_orders.append({"side": "BUY", "sym": sym, "name": item["name"], "mod": item["mod"]})

        eq_series.append(cash + sum(p["shares"] * p["lastPrice"] for p in positions.values()))

    end_eq = eq_series[-1]
    for pos in positions.values():
        if pos["lastPrice"] >= pos["avgCost"]:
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
        "benchmarkPct": round((twii_map[dates[-1]] - twii_start) / twii_start * 100, 2),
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
    print("[INFO] Fetching 6y adjusted historical bars for 14 TW stocks + 0050.TW + ^TWII...")
    price_db: Dict[str, Dict[str, Dict[str, Any]]] = {}
    sparklines: Dict[str, List[Dict[str, Any]]] = {}
    source_records: List[Dict[str, Any]] = []
    all_dates_set = set()

    for item in UNIVERSE:
        suffix = ".TWO" if item["market"] == "TPEX" else ".TW"
        y_sym = f"{item['sym']}{suffix}"
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{y_sym}?range=6y&interval=1d"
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
            "barsCount": len(bars),
            "firstDate": bars[0]["date"] if bars else None,
            "lastDate": bars[-1]["date"] if bars else None,
            "sampleLatestBar": {
                "date": bars[-1]["date"],
                "raw_close": round(bars[-1]["raw_close"], 2),
                "adj_open": round(bars[-1]["open"], 2),
                "adj_close": round(bars[-1]["close"], 2),
                "volume": int(bars[-1]["vol"]),
            } if bars else None,
        })
        sparklines[item["sym"]] = [
            {
                "d": b["date"],
                "o": round(b["open"], 2),
                "h": round(b["high"], 2),
                "l": round(b["low"], 2),
                "c": round(b["close"], 2),
            }
            for b in bars[-15:]
        ]
        for b in bars:
            all_dates_set.add(b["date"])

    os.makedirs("data", exist_ok=True)
    with open(os.path.join("data", "tw_sparklines.json"), "w", encoding="utf-8") as sf:
        json.dump({"updatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "candles": sparklines}, sf, ensure_ascii=False)

    bm0050_fetched = fetch_yahoo_history("0050.TW")
    bm0050_map = {b["date"]: b["close"] for b in bm0050_fetched["bars"]}
    twii_fetched = fetch_yahoo_history("^TWII")
    twii_map = {b["date"]: b["close"] for b in twii_fetched["bars"]}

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
    exposure_samples = []

    bm_base = bm0050_map[sim_dates[0]]
    twii_base = twii_map[sim_dates[0]]

    for q in quarters:
        q_start_eq = cash + sum(p["shares"] * price_db[s].get(q["dates"][0], {"close": p["lastPrice"]})["close"] for s, p in positions.items())
        q_selected, q_stops, q_wins, q_losses = set(), 0, 0, 0

        for d in q["dates"]:
            # 1. t+1 開盤執行昨日訊號（遇無量或漲跌停鎖死則順延）
            deferred = []
            for order in pending_orders:
                sym = order["sym"]
                bar = price_db[sym].get(d)
                if not bar or bar["vol"] <= 0:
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
                    exec_px = bar["open"] * (1.0 - SLIPPAGE)
                    gross_amt = pos["shares"] * exec_px
                    cost = calc_fee(gross_amt) + round(gross_amt * TAX_RATE)
                    total_costs_paid += cost
                    net_amt = gross_amt - cost
                    cash += net_amt
                    gross_cash += gpos["shares"] * bar["open"]
                    pnl_pct = (net_amt - pos["costBasis"]) / pos["costBasis"]
                    if pnl_pct >= 0:
                        q_wins += 1
                    else:
                        q_losses += 1
                    hold_days = (datetime.strptime(d, "%Y-%m-%d") - datetime.strptime(pos["entryDate"], "%Y-%m-%d")).days
                    closed_trades.append({
                        "sym": sym, "name": pos["name"], "theme": pos["theme"], "quarter": q["quarter"],
                        "entryDate": pos["entryDate"], "exitDate": d, "holdDays": hold_days,
                        "entryPrice": round(pos["avgCost"], 2), "exitPrice": round(exec_px, 2),
                        "shares": pos["shares"], "costPaid": round(cost + pos["entryFee"]),
                        "pnlAmount": round(net_amt - pos["costBasis"]),
                        "pnlPct": round(pnl_pct * 100, 2), "reason": order["reason"],
                    })
                elif order["side"] == "BUY" and sym not in positions:
                    exec_px = bar["open"] * (1.0 + SLIPPAGE)
                    eq_now = cash + sum(p["shares"] * p["lastPrice"] for p in positions.values())
                    mod_exp = sum(p["shares"] * p["lastPrice"] for p in positions.values() if p["mod"] == order["mod"]) / eq_now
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
                    gross_cash -= shares * bar["open"]
                    positions[sym] = {
                        "sym": sym, "name": order["name"], "mod": order["mod"], "theme": order["theme"],
                        "entryDate": d, "avgCost": exec_px, "lastPrice": bar["close"],
                        "shares": shares, "costBasis": gross_amt + fee, "entryFee": fee,
                    }
                    gross_positions[sym] = {"shares": shares, "lastPrice": bar["close"]}
                    q_selected.add(f"{sym} {order['name']}")
            pending_orders = deferred

            for sym, pos in positions.items():
                bar = price_db[sym].get(d)
                if bar:
                    pos["lastPrice"] = bar["close"]
                    gross_positions[sym]["lastPrice"] = bar["close"]

            # 2. t 日收盤產生明日開盤訊號
            for sym, pos in positions.items():
                bar = price_db[sym].get(d)
                if not bar or bar["ma60"] is None:
                    continue
                px = bar["close"]
                pnl_pct = (px - pos["avgCost"]) / pos["avgCost"]
                hold_days = (datetime.strptime(d, "%Y-%m-%d") - datetime.strptime(pos["entryDate"], "%Y-%m-%d")).days
                reason = None
                if pnl_pct <= -0.08:
                    reason = "觸發 -8% 硬停損"
                    q_stops += 1
                elif px < bar["ma60"] and hold_days >= 5:
                    reason = "收盤跌破 60 日季線停損"
                    q_stops += 1
                elif hold_days >= 90 and pnl_pct >= 0.15:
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
                px, ma20, ma60 = bar["close"], bar["ma20"], bar["ma60"]
                if (px - ma20) / ma20 > 0.15 or px < ma60:
                    continue
                if ((px <= ma20 * 1.03) or (px <= ma60 * 1.04)) and (bar["vol"] < bar["vol_ma5"] * 0.90):
                    pending_orders.append({"side": "BUY", "sym": sym, "name": item["name"], "mod": item["mod"], "theme": item["theme"]})

            invested_val = sum(p["shares"] * p["lastPrice"] for p in positions.values())
            day_eq = cash + invested_val
            day_gross_eq = gross_cash + sum(p["shares"] * p["lastPrice"] for p in gross_positions.values())
            bm_eq = initial_capital * (bm0050_map[d] / bm_base)
            exposure_samples.append(invested_val / day_eq if day_eq > 0 else 0.0)
            equity_curve.append({"date": d, "equity": round(day_eq), "grossEquity": round(day_gross_eq), "benchmark": round(bm_eq)})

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

    # 進階風險指標 + 樣本內(2021-2024) / 樣本外(2025-2026)
    eq_series = [p["equity"] for p in equity_curve]
    bm_series = [p["benchmark"] for p in equity_curve]
    strat_metrics = compute_risk_metrics(eq_series, len(sim_dates))
    bm_metrics = compute_risk_metrics(bm_series, len(sim_dates))

    split_idx = next((i for i, p in enumerate(equity_curve) if p["date"] >= "2025-01-01"), len(equity_curve) // 2)
    is_eq = eq_series[:split_idx]
    oos_eq = eq_series[split_idx:]
    is_bm = bm_series[:split_idx]
    oos_bm = bm_series[split_idx:]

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
        res = simulate_window(q["dates"], price_db, bm0050_map, initial_capital)
        res["label"] = f"3M-{idx:02d}"
        ind_3m.append(res)

    ind_6m = []
    h_start = start_dt
    for h_idx in range(1, 11):
        h_end = h_start + timedelta(days=182) if h_idx < 10 else end_dt + timedelta(days=1)
        h_dates = [d for d in sim_dates if h_start.strftime("%Y-%m-%d") <= d < h_end.strftime("%Y-%m-%d")]
        if h_dates:
            res = simulate_window(h_dates, price_db, bm0050_map, initial_capital)
            res["label"] = f"6M-{h_idx:02d}"
            ind_6m.append(res)
        h_start = h_end

    final_eq = equity_curve[-1]["equity"]
    final_gross_eq = equity_curve[-1]["grossEquity"]
    final_bm = equity_curve[-1]["benchmark"]
    twii_ret_pct = round((twii_map[sim_dates[-1]] - twii_base) / twii_base * 100, 2)
    total_wins = sum(1 for t in closed_trades if t["pnlPct"] >= 0)

    result = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "dataSource": "Yahoo Finance Chart API v8 (第三方行情，非 TWSE 官方逐筆歷史檔)",
        "benchmarkNote": "基準採 0050.TW (adjclose 含息總報酬) 與策略同口徑；另附 ^TWII 價格指數僅供參考",
        "methodology": "t+1 開盤成交｜adjclose 還原除權息｜28折手續費+0.3%證交稅+0.1%滑價｜漲跌停順延",
        "window": f"{sim_dates[0]} ~ {sim_dates[-1]}",
        "initialCapital": int(initial_capital),
        "finalEquity": final_eq,
        "grossFinalEquity": final_gross_eq,
        "totalReturnPct": round((final_eq - initial_capital) / initial_capital * 100, 2),
        "grossReturnPct": round((final_gross_eq - initial_capital) / initial_capital * 100, 2),
        "totalCostsPaid": round(total_costs_paid),
        "benchmarkReturnPct": round((final_bm - initial_capital) / initial_capital * 100, 2),
        "priceIndexReturnPct": twii_ret_pct,
        "maxDrawdownPct": strat_metrics["mddPct"],
        "benchmarkMddPct": bm_metrics["mddPct"],
        "avgExposurePct": round(statistics.mean(exposure_samples) * 100, 1),
        "metrics": strat_metrics,
        "benchmarkMetrics": bm_metrics,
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
        missing_in_window = sum(1 for d in sim_dates if d not in price_db[sym])
        rec["missingTradingDaysIn5YWindow"] = missing_in_window

    manifest = {
        "generatedAt": result["generatedAt"],
        "backtestScript": "scraper/run_backtest_5y.py",
        "outputFile": "data/backtest_5y.json",
        "outputSha256": bt_sha256,
        "window": result["window"],
        "tradingDaysInWindow": len(sim_dates),
        "primaryDataSource": "Yahoo Finance Chart API v8 (Non-TWSE)",
        "benchmarkSource": {
            "primarySymbol": "0050.TW",
            "apiUrl": "https://query1.finance.yahoo.com/v8/finance/chart/0050.TW?range=6y&interval=1d",
            "rawSha256": bm0050_fetched["rawSha256"],
            "note": "Total Return ETF proxy (adjclose dividend-adjusted, fair comparison with strategy)",
            "secondaryPriceIndex": "^TWII",
        },
        "adjustmentMethod": "Per-bar adjclose/close ratio applied to open/high/low/close",
        "symbols": source_records,
    }
    manifest_path = os.path.join("data", "source_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as mf:
        json.dump(manifest, mf, ensure_ascii=False, indent=2)

    print(f"[DONE] Net: {result['totalReturnPct']}% (Gross: {result['grossReturnPct']}%) | Sharpe: {strat_metrics['sharpe']} | MDD: {result['maxDrawdownPct']}% | SHA256: {bt_sha256[:12]}")
    return result


if __name__ == "__main__":
    run_backtest()
