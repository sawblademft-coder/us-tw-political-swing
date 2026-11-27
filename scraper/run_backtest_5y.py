"""
5 年（20 個季度，每 3 個月一期）真實歷史回測引擎 (涵蓋 2022 空頭與 2023-2026 多頭)
抓取 Yahoo Finance 過去 6 年台股真實日 K（含 60MA 暖身期），
依規格書 v2.4 執行：
- 階段二：乖離 20MA > 15% 追高禁入、跌破 60MA 不進場
- 階段三：回測 20MA/60MA 支撐 (+3% 內) 且量縮買入
- 風控鐵律：單一個股 <= 10%、單一產業 <= 15%、收盤跌破 60MA 或虧損 <= -8% 停損
- 獲利了結：波段持有 90 天+ 且獲利 >= 15% 停利，或 150 天期滿結算
產出 data/backtest_5y.json。
"""

import json
import os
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
    print(f"[INFO] 5Y Backtest window: {sim_dates[0]} -> {sim_dates[-1]} ({len(sim_dates)} trading days)")

    # 切分為 20 個季度（每 3 個月一期）
    quarters = []
    q_start = start_dt
    for q_idx in range(1, 21):
        q_end = q_start + timedelta(days=91) if q_idx < 20 else end_dt + timedelta(days=1)
        q_dates = [d for d in sim_dates if q_start.strftime("%Y-%m-%d") <= d < q_end.strftime("%Y-%m-%d")]
        if q_dates:
            quarters.append({
                "quarter": f"Q{q_idx}",
                "startDate": q_dates[0],
                "endDate": q_dates[-1],
                "dates": q_dates,
            })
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
        q_selected = set()
        q_stops = 0
        q_wins = 0
        q_losses = 0

        for d in q["dates"]:
            to_close = []
            for sym, pos in positions.items():
                bar = price_db[sym].get(d)
                if bar:
                    pos["lastPrice"] = bar["close"]

            for sym, pos in positions.items():
                bar = price_db[sym].get(d)
                if not bar or bar["ma60"] is None:
                    continue
                px = bar["close"]
                pnl_pct = (px - pos["avgCost"]) / pos["avgCost"]
                hold_days = (datetime.strptime(d, "%Y-%m-%d") - datetime.strptime(pos["entryDate"], "%Y-%m-%d")).days

                exit_reason = None
                if pnl_pct <= -0.08:
                    exit_reason = "觸發 -8% 硬停損"
                    q_stops += 1
                elif px < bar["ma60"] and hold_days >= 5:
                    exit_reason = "收盤跌破 60 日季線停損"
                    q_stops += 1
                elif hold_days >= 90 and pnl_pct >= 0.15:
                    exit_reason = "波段達標 (90天+ 獲利停利)"
                elif hold_days >= 150:
                    exit_reason = "波段期滿結算 (150天)"

                if exit_reason:
                    to_close.append((sym, px, pnl_pct, exit_reason, hold_days))

            for sym, px, pnl_pct, reason, hold_days in to_close:
                pos = positions.pop(sym)
                proceeds = pos["shares"] * px
                cash += proceeds
                if pnl_pct >= 0:
                    q_wins += 1
                else:
                    q_losses += 1
                closed_trades.append({
                    "sym": sym,
                    "name": pos["name"],
                    "theme": pos["theme"],
                    "quarter": q["quarter"],
                    "entryDate": pos["entryDate"],
                    "exitDate": d,
                    "holdDays": hold_days,
                    "entryPrice": round(pos["avgCost"], 2),
                    "exitPrice": round(px, 2),
                    "shares": pos["shares"],
                    "pnlAmount": round(proceeds - pos["costBasis"]),
                    "pnlPct": round(pnl_pct * 100, 2),
                    "reason": reason,
                })

            total_equity_now = cash + sum(p["shares"] * p["lastPrice"] for p in positions.values())
            for item in UNIVERSE:
                sym = item["sym"]
                if sym in positions:
                    continue
                bar = price_db[sym].get(d)
                if not bar or bar["ma20"] is None or bar["ma60"] is None or bar["vol_ma5"] is None:
                    continue

                px = bar["close"]
                ma20 = bar["ma20"]
                ma60 = bar["ma60"]
                bias20 = (px - ma20) / ma20

                if bias20 > 0.15 or px < ma60:
                    continue

                near_support = (px <= ma20 * 1.03) or (px <= ma60 * 1.04)
                vol_shrink = bar["vol"] < bar["vol_ma5"] * 0.90
                if not (near_support and vol_shrink):
                    continue

                mod_exposure = sum(
                    p["shares"] * p["lastPrice"] for p in positions.values() if p["mod"] == item["mod"]
                ) / total_equity_now
                if mod_exposure >= 0.145:
                    continue

                alloc = min(total_equity_now * 0.095, total_equity_now * (0.15 - mod_exposure), cash)
                shares = int(alloc // px)
                if shares < 10 or alloc < 15_000:
                    continue

                cost = shares * px
                cash -= cost
                positions[sym] = {
                    "sym": sym,
                    "name": item["name"],
                    "mod": item["mod"],
                    "theme": item["theme"],
                    "entryDate": d,
                    "avgCost": px,
                    "lastPrice": px,
                    "shares": shares,
                    "costBasis": cost,
                }
                q_selected.add(f"{sym} {item['name']}")

            day_equity = cash + sum(p["shares"] * p["lastPrice"] for p in positions.values())
            bm_equity = initial_capital * (twii_map[d] / twii_base)
            if day_equity > peak_equity:
                peak_equity = day_equity
            dd = (day_equity - peak_equity) / peak_equity * 100
            if dd < max_drawdown_pct:
                max_drawdown_pct = dd

            if bm_equity > bm_peak:
                bm_peak = bm_equity
            bm_dd = (bm_equity - bm_peak) / bm_peak * 100
            if bm_dd < bm_mdd_pct:
                bm_mdd_pct = bm_dd

            equity_curve.append({
                "date": d,
                "equity": round(day_equity),
                "benchmark": round(bm_equity),
            })

        q_end_equity = equity_curve[-1]["equity"]
        q_ret_pct = ((q_end_equity - q_start_equity) / q_start_equity) * 100
        cum_ret_pct = ((q_end_equity - initial_capital) / initial_capital) * 100
        total_q_trades = q_wins + q_losses
        win_rate = round((q_wins / total_q_trades) * 100, 1) if total_q_trades > 0 else 100.0

        quarter_reports.append({
            "quarter": q["quarter"],
            "period": f"{q['startDate']} ~ {q['endDate']}",
            "startEquity": round(q_start_equity),
            "endEquity": round(q_end_equity),
            "quarterReturnPct": round(q_ret_pct, 2),
            "cumReturnPct": round(cum_ret_pct, 2),
            "selectedStocks": sorted(list(q_selected)),
            "closedCount": total_q_trades,
            "winRatePct": win_rate,
            "stopLossCount": q_stops,
            "openPositionsCount": len(positions),
        })

    final_equity = equity_curve[-1]["equity"]
    final_benchmark = equity_curve[-1]["benchmark"]
    total_wins = sum(1 for t in closed_trades if t["pnlPct"] >= 0)
    overall_win_rate = round((total_wins / len(closed_trades)) * 100, 1) if closed_trades else 0.0

    result = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window": f"{sim_dates[0]} ~ {sim_dates[-1]}",
        "initialCapital": int(initial_capital),
        "finalEquity": final_equity,
        "totalReturnPct": round((final_equity - initial_capital) / initial_capital * 100, 2),
        "benchmarkReturnPct": round((final_benchmark - initial_capital) / initial_capital * 100, 2),
        "maxDrawdownPct": round(max_drawdown_pct, 2),
        "benchmarkMddPct": round(bm_mdd_pct, 2),
        "totalClosedTrades": len(closed_trades),
        "overallWinRatePct": overall_win_rate,
        "quarters": quarter_reports,
        "closedTrades": closed_trades[-120:],
        "equityCurve": equity_curve[::5] + ([equity_curve[-1]] if len(equity_curve) % 5 != 1 else []),
    }

    os.makedirs("data", exist_ok=True)
    out_path = os.path.join("data", "backtest_5y.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"[DONE] Saved {out_path} | 5Y Return: {result['totalReturnPct']}% (MDD {result['maxDrawdownPct']}%) vs TWII: {result['benchmarkReturnPct']}% (MDD {result['benchmarkMddPct']}%)")
    return result


if __name__ == "__main__":
    run_backtest()
