"""
5 年真實歷史回測引擎 (v2)：
1. 連續複利滾動 (20 季)：100 萬從 5 年前連續運作至今
2. 獨立起點：每 3 個月重開 100 萬操作 3 個月 (共 20 期)
3. 獨立起點：每 6 個月重開 100 萬操作 6 個月 (共 10 期，貼合 3-6 個月波段週期)
"""

import json
import os
import statistics
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

UNIVERSE = [
    {"sym": "2330", "name": "台積電", "market": "TWSE", "mod": "M1", "theme": "AI 算力與先進封裝"},
    {"sym": "3711", "name": "日月光投控", "market": "TWSE", "mod": "M1", "theme": "AI 算力與先進封裝"},
    {"sym": "2382", "name": "廣達", "market": "TWSE", "mod": "M1", "theme": "AI 算力與先進封裝"},
    {"sym": "2059", "name": "川湖", "market": "TWSE", "mod": "M1", "theme": "AI 算力與先進封裝"},
    {"sym": "1519", "name": "華城", "market": "TWSE", "mod": "M2", "theme": "美國電網與 AI 供電"},
    {"sym": "1503", "name": "士電", "market": "TWSE", "mod": "M2", "theme": "美國電網與 AI 供電"},
    {"sym": "1513", "name": "中興電", "market": "TWSE", "mod": "M2", "theme": "美國電網與 AI 供電"},
    {"sym": "1514", "name": "亞力", "market": "TWSE", "mod": "M2", "theme": "美國電網與 AI 供電"},
    {"sym": "2634", "name": "漢翔", "market": "TWSE", "mod": "M3", "theme": "國防航太與軍售"},
    {"sym": "6829", "name": "千附精密", "market": "TPEX", "mod": "M3", "theme": "國防航太與軍售"},
    {"sym": "8033", "name": "雷虎", "market": "TWSE", "mod": "M3", "theme": "國防航太與軍售"},
    {"sym": "3680", "name": "家登", "market": "TPEX", "mod": "M4", "theme": "美國本土晶圓廠與設備"},
    {"sym": "2404", "name": "漢唐", "market": "TWSE", "mod": "M4", "theme": "美國本土晶圓廠與設備"},
    {"sym": "6196", "name": "帆宣", "market": "TWSE", "mod": "M4", "theme": "美國本土晶圓廠與設備"},
]


def fetch_yahoo_history(yahoo_sym: str) -> List[Dict[str, Any]]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_sym}?range=6y&interval=1d"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    res = data["chart"]["result"][0]
    ts_list = res["timestamp"]
    quote = res["indicators"]["quote"][0]
    bars = []
    for i, ts in enumerate(ts_list):
        c = quote["close"][i]
        v = quote["volume"][i]
        if c is None or v is None:
            continue
        dt = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
        bars.append({"date": dt, "close": float(c), "vol": float(v)})

    for i in range(len(bars)):
        bars[i]["ma20"] = (
            sum(b["close"] for b in bars[i - 19 : i + 1]) / 20.0 if i >= 19 else None
        )
        bars[i]["ma60"] = (
            sum(b["close"] for b in bars[i - 59 : i + 1]) / 60.0 if i >= 59 else None
        )
        bars[i]["vol_ma5"] = (
            sum(b["vol"] for b in bars[i - 4 : i + 1]) / 5.0 if i >= 4 else None
        )
    return bars


def simulate_window(
    dates: List[str],
    price_db: Dict[str, Dict[str, Dict[str, Any]]],
    twii_map: Dict[str, float],
    initial_capital: float = 1_000_000.0,
) -> Dict[str, Any]:
    """對指定日期區間從 100 萬全新起跑並於期末結算。"""
    cash = initial_capital
    positions: Dict[str, Dict[str, Any]] = {}
    selected = set()
    stops = 0
    wins = 0
    losses = 0
    peak = initial_capital
    mdd_pct = 0.0
    twii_start = twii_map[dates[0]]

    for d in dates:
        for sym, pos in positions.items():
            bar = price_db[sym].get(d)
            if bar:
                pos["lastPrice"] = bar["close"]

        to_close = []
        for sym, pos in positions.items():
            bar = price_db[sym].get(d)
            if not bar or bar["ma60"] is None:
                continue
            px = bar["close"]
            pnl_pct = (px - pos["avgCost"]) / pos["avgCost"]
            hold_days = (datetime.strptime(d, "%Y-%m-%d") - datetime.strptime(pos["entryDate"], "%Y-%m-%d")).days

            reason = None
            if pnl_pct <= -0.08:
                reason = "-8%停損"
                stops += 1
            elif px < bar["ma60"] and hold_days >= 5:
                reason = "破季線停損"
                stops += 1
            elif hold_days >= 90 and pnl_pct >= 0.15:
                reason = "波段停利"
            elif hold_days >= 150:
                reason = "期滿結算"

            if reason:
                to_close.append((sym, px, pnl_pct))

        for sym, px, pnl_pct in to_close:
            pos = positions.pop(sym)
            cash += pos["shares"] * px
            if pnl_pct >= 0:
                wins += 1
            else:
                losses += 1

        eq_now = cash + sum(p["shares"] * p["lastPrice"] for p in positions.values())
        for item in UNIVERSE:
            sym = item["sym"]
            if sym in positions:
                continue
            bar = price_db[sym].get(d)
            if not bar or bar["ma20"] is None or bar["ma60"] is None or bar["vol_ma5"] is None:
                continue
            px, ma20, ma60 = bar["close"], bar["ma20"], bar["ma60"]
            if (px - ma20) / ma20 > 0.15 or px < ma60:
                continue
            near_support = (px <= ma20 * 1.03) or (px <= ma60 * 1.04)
            vol_shrink = bar["vol"] < bar["vol_ma5"] * 0.90
            if not (near_support and vol_shrink):
                continue

            mod_exp = sum(
                p["shares"] * p["lastPrice"] for p in positions.values() if p["mod"] == item["mod"]
            ) / eq_now
            if mod_exp >= 0.145:
                continue

            alloc = min(eq_now * 0.095, eq_now * (0.15 - mod_exp), cash)
            shares = int(alloc // px)
            if shares < 10 or alloc < 15_000:
                continue
            cash -= shares * px
            positions[sym] = {
                "sym": sym,
                "name": item["name"],
                "mod": item["mod"],
                "entryDate": d,
                "avgCost": px,
                "lastPrice": px,
                "shares": shares,
            }
            selected.add(f"{sym} {item['name']}")

        day_eq = cash + sum(p["shares"] * p["lastPrice"] for p in positions.values())
        if day_eq > peak:
            peak = day_eq
        dd = (day_eq - peak) / peak * 100
        if dd < mdd_pct:
            mdd_pct = dd

    # 期末市值結算（含尚未平倉部位的浮動損益）
    end_eq = cash + sum(p["shares"] * p["lastPrice"] for p in positions.values())
    for sym, pos in positions.items():
        if pos["lastPrice"] >= pos["avgCost"]:
            wins += 1
        else:
            losses += 1

    ret_pct = (end_eq - initial_capital) / initial_capital * 100
    bm_ret_pct = (twii_map[dates[-1]] - twii_start) / twii_start * 100
    total_trades = wins + losses
    return {
        "period": f"{dates[0]} ~ {dates[-1]}",
        "startEquity": int(initial_capital),
        "endEquity": round(end_eq),
        "returnPct": round(ret_pct, 2),
        "benchmarkPct": round(bm_ret_pct, 2),
        "mddPct": round(mdd_pct, 2),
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
    print("[INFO] Fetching 6y historical bars for 14 TW stocks + ^TWII...")
    price_db: Dict[str, Dict[str, Dict[str, Any]]] = {}
    all_dates_set = set()

    for item in UNIVERSE:
        suffix = ".TWO" if item["market"] == "TPEX" else ".TW"
        bars = fetch_yahoo_history(f"{item['sym']}{suffix}")
        price_db[item["sym"]] = {b["date"]: b for b in bars}
        for b in bars:
            all_dates_set.add(b["date"])

    twii_bars = fetch_yahoo_history("^TWII")
    twii_map = {b["date"]: b["close"] for b in twii_bars}

    end_dt = datetime.strptime(max(all_dates_set), "%Y-%m-%d")
    start_dt = end_dt - timedelta(days=365 * 5 + 1)
    start_str = start_dt.strftime("%Y-%m-%d")
    sim_dates = sorted([d for d in all_dates_set if d >= start_str and d in twii_map])

    # 1. 連續複利 (20 季)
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
    positions: Dict[str, Dict[str, Any]] = {}
    closed_trades: List[Dict[str, Any]] = []
    equity_curve: List[Dict[str, Any]] = []
    quarter_reports: List[Dict[str, Any]] = []
    twii_base = twii_map[sim_dates[0]]
    peak_equity = initial_capital
    max_drawdown_pct = 0.0
    bm_peak = initial_capital
    bm_mdd_pct = 0.0

    for q in quarters:
        q_start_equity = cash + sum(
            p["shares"] * price_db[sym].get(q["dates"][0], {"close": p["lastPrice"]})["close"]
            for sym, p in positions.items()
        )
        q_selected, q_stops, q_wins, q_losses = set(), 0, 0, 0

        for d in q["dates"]:
            for sym, pos in positions.items():
                bar = price_db[sym].get(d)
                if bar:
                    pos["lastPrice"] = bar["close"]

            to_close = []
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
                    to_close.append((sym, px, pnl_pct, reason, hold_days))

            for sym, px, pnl_pct, reason, hold_days in to_close:
                pos = positions.pop(sym)
                proceeds = pos["shares"] * px
                cash += proceeds
                if pnl_pct >= 0:
                    q_wins += 1
                else:
                    q_losses += 1
                closed_trades.append({
                    "sym": sym, "name": pos["name"], "theme": pos["theme"], "quarter": q["quarter"],
                    "entryDate": pos["entryDate"], "exitDate": d, "holdDays": hold_days,
                    "entryPrice": round(pos["avgCost"], 2), "exitPrice": round(px, 2),
                    "shares": pos["shares"], "pnlAmount": round(proceeds - pos["costBasis"]),
                    "pnlPct": round(pnl_pct * 100, 2), "reason": reason,
                })

            total_equity_now = cash + sum(p["shares"] * p["lastPrice"] for p in positions.values())
            for item in UNIVERSE:
                sym = item["sym"]
                if sym in positions:
                    continue
                bar = price_db[sym].get(d)
                if not bar or bar["ma20"] is None or bar["ma60"] is None or bar["vol_ma5"] is None:
                    continue
                px, ma20, ma60 = bar["close"], bar["ma20"], bar["ma60"]
                if (px - ma20) / ma20 > 0.15 or px < ma60:
                    continue
                if not (((px <= ma20 * 1.03) or (px <= ma60 * 1.04)) and (bar["vol"] < bar["vol_ma5"] * 0.90)):
                    continue
                mod_exp = sum(p["shares"] * p["lastPrice"] for p in positions.values() if p["mod"] == item["mod"]) / total_equity_now
                if mod_exp >= 0.145:
                    continue
                alloc = min(total_equity_now * 0.095, total_equity_now * (0.15 - mod_exp), cash)
                shares = int(alloc // px)
                if shares < 10 or alloc < 15_000:
                    continue
                cost = shares * px
                cash -= cost
                positions[sym] = {
                    "sym": sym, "name": item["name"], "mod": item["mod"], "theme": item["theme"],
                    "entryDate": d, "avgCost": px, "lastPrice": px, "shares": shares, "costBasis": cost,
                }
                q_selected.add(f"{sym} {item['name']}")

            day_eq = cash + sum(p["shares"] * p["lastPrice"] for p in positions.values())
            bm_eq = initial_capital * (twii_map[d] / twii_base)
            if day_eq > peak_equity:
                peak_equity = day_eq
            max_drawdown_pct = min(max_drawdown_pct, (day_eq - peak_equity) / peak_equity * 100)
            if bm_eq > bm_peak:
                bm_peak = bm_eq
            bm_mdd_pct = min(bm_mdd_pct, (bm_eq - bm_peak) / bm_peak * 100)
            equity_curve.append({"date": d, "equity": round(day_eq), "benchmark": round(bm_eq)})

        q_end_eq = equity_curve[-1]["equity"]
        total_q = q_wins + q_losses
        quarter_reports.append({
            "quarter": q["quarter"],
            "period": f"{q['startDate']} ~ {q['endDate']}",
            "startEquity": round(q_start_equity),
            "endEquity": round(q_end_eq),
            "quarterReturnPct": round(((q_end_eq - q_start_equity) / q_start_equity) * 100, 2),
            "cumReturnPct": round(((q_end_eq - initial_capital) / initial_capital) * 100, 2),
            "selectedStocks": sorted(list(q_selected)),
            "closedCount": total_q,
            "winRatePct": round((q_wins / total_q) * 100, 1) if total_q > 0 else 100.0,
            "stopLossCount": q_stops,
        })

    # 2. 獨立起點：每 3 個月重開 100 萬操作 3 個月 (20 期)
    ind_3m = []
    for idx, q in enumerate(quarters, 1):
        res = simulate_window(q["dates"], price_db, twii_map, initial_capital)
        res["label"] = f"3M-{idx:02d}"
        ind_3m.append(res)

    # 3. 獨立起點：每 6 個月重開 100 萬操作 6 個月 (10 期)
    ind_6m = []
    h_start = start_dt
    for h_idx in range(1, 11):
        h_end = h_start + timedelta(days=182) if h_idx < 10 else end_dt + timedelta(days=1)
        h_dates = [d for d in sim_dates if h_start.strftime("%Y-%m-%d") <= d < h_end.strftime("%Y-%m-%d")]
        if h_dates:
            res = simulate_window(h_dates, price_db, twii_map, initial_capital)
            res["label"] = f"6M-{h_idx:02d}"
            ind_6m.append(res)
        h_start = h_end

    final_equity = equity_curve[-1]["equity"]
    final_bm = equity_curve[-1]["benchmark"]
    total_wins = sum(1 for t in closed_trades if t["pnlPct"] >= 0)

    result = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window": f"{sim_dates[0]} ~ {sim_dates[-1]}",
        "initialCapital": int(initial_capital),
        "finalEquity": final_equity,
        "totalReturnPct": round((final_equity - initial_capital) / initial_capital * 100, 2),
        "benchmarkReturnPct": round((final_bm - initial_capital) / initial_capital * 100, 2),
        "maxDrawdownPct": round(max_drawdown_pct, 2),
        "benchmarkMddPct": round(bm_mdd_pct, 2),
        "totalClosedTrades": len(closed_trades),
        "overallWinRatePct": round((total_wins / len(closed_trades)) * 100, 1) if closed_trades else 0.0,
        "quarters": quarter_reports,
        "closedTrades": closed_trades[-120:],
        "equityCurve": equity_curve[::5] + ([equity_curve[-1]] if len(equity_curve) % 5 != 1 else []),
        "independent3M": {"summary": summarize_cohorts(ind_3m), "cohorts": ind_3m},
        "independent6M": {"summary": summarize_cohorts(ind_6m), "cohorts": ind_6m},
    }

    os.makedirs("data", exist_ok=True)
    out_path = os.path.join("data", "backtest_5y.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"[DONE] 3M avg: {result['independent3M']['summary']['avgReturnPct']}% | 6M avg: {result['independent6M']['summary']['avgReturnPct']}%")
    return result


if __name__ == "__main__":
    run_backtest()
