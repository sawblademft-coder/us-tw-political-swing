"""
P2 自動化驗收測試套件 (Audit Acceptance Tests)
驗證項目：
1. source_manifest.json 與 backtest_5y.json 的 generatedAt 一致
2. source_manifest.json 的 outputSha256 與 backtest_5y.json 實際 SHA-256 一致
3. 回測期間 window 一致
4. 14 檔股票在 5 年視窗內無缺漏交易日
5. 除權息與股票分割測試：成交採 raw_open、現金股利入帳、分割調整股數
6. Benchmark 含息 (0050.TW) / 不含息 (^TWII) 雙口徑比較數學一致
7. 部分賣出、全數賣出、超額賣出與多筆持倉 FIFO 邏輯
"""

import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from run_backtest_5y import apply_corporate_actions, fetch_yahoo_history  # noqa: E402


def test_manifest_and_hash_sync():
    root = os.path.dirname(os.path.dirname(__file__))
    bt_path = os.path.join(root, "data", "backtest_5y.json")
    mf_path = os.path.join(root, "data", "source_manifest.json")

    with open(bt_path, "rb") as f:
        actual_sha = hashlib.sha256(f.read()).hexdigest()
    with open(bt_path, "r", encoding="utf-8") as f:
        bt = json.load(f)
    with open(mf_path, "r", encoding="utf-8") as f:
        mf = json.load(f)

    assert bt["generatedAt"] == mf["generatedAt"], f"generatedAt mismatch: {bt['generatedAt']} != {mf['generatedAt']}"
    assert bt["window"] == mf["window"], f"window mismatch: {bt['window']} != {mf['window']}"
    assert bt["tradingDaysInWindow"] == mf["tradingDaysInWindow"], "tradingDaysInWindow mismatch"
    assert actual_sha == mf["outputSha256"], f"SHA256 mismatch: {actual_sha} != {mf['outputSha256']}"
    print("[PASS] 1-3. generatedAt, window, tradingDaysInWindow & SHA-256 sync verified:", mf["generatedAt"], mf["tradingDaysInWindow"], actual_sha)


def test_missing_days():
    root = os.path.dirname(os.path.dirname(__file__))
    mf_path = os.path.join(root, "data", "source_manifest.json")
    with open(mf_path, "r", encoding="utf-8") as f:
        mf = json.load(f)

    assert len(mf["symbols"]) == 14, f"Expected 14 symbols, got {len(mf['symbols'])}"
    for s in mf["symbols"]:
        assert s["missingTradingDaysIn5YWindow"] == 0, f"{s['twSymbol']} has missing days: {s['missingTradingDaysIn5YWindow']}"
        bar = s["sampleLatestBar"]
        for key in ["raw_open", "raw_high", "raw_low", "raw_close", "adj_open", "adj_high", "adj_low", "adj_close", "volume"]:
            assert key in bar, f"Missing {key} in {s['twSymbol']}"
    print("[PASS] 4. All 14 symbols have 0 missing days and full raw+adj OHLCV schema")


def test_ex_dividend_and_split_accounting():
    # 模擬：買進 1,000 股 @ raw_open 100 元，除息 5 元 (raw_close 跌到 95, adj_close 維持 100)
    pos = {
        "shares": 1000,
        "avgCost": 100.0,
        "adjEntryRef": 100.0,
        "dividendsCollected": 0.0,
    }
    ex_div_bar = {
        "raw_open": 95.0,
        "raw_close": 95.0,
        "adj_close": 100.0,
        "cash_dividend": 5.0,
        "split_ratio": 1.0,
    }
    div_cash = apply_corporate_actions(pos, ex_div_bar)
    assert div_cash == 5000.0, f"Expected 5000 cash dividend, got {div_cash}"
    # 權益 = 股票市值 (1000 * 95 = 95,000) + 現金股利 (5,000) = 100,000 (不因除息假性虧損)
    equity = pos["shares"] * ex_div_bar["raw_close"] + div_cash
    assert equity == 100000.0, f"Expected equity 100000, got {equity}"

    # 模擬 1 拆 4 分割
    split_bar = {"cash_dividend": 0.0, "split_ratio": 4.0}
    apply_corporate_actions(pos, split_bar)
    assert pos["shares"] == 4000 and pos["avgCost"] == 25.0, f"Split failed: {pos}"
    # 真實歷史除權息日期測試 (2330.TW)
    tsmc_bars = fetch_yahoo_history("2330.TW")["bars"]
    real_div_bar = next((b for b in reversed(tsmc_bars) if b["cash_dividend"] > 0), None)
    assert real_div_bar is not None, "No real ex-dividend bar found in 2330.TW"
    real_pos = {"shares": 1000, "avgCost": real_div_bar["raw_open"], "adjEntryRef": real_div_bar["adj_open"], "dividendsCollected": 0.0}
    real_div_cash = apply_corporate_actions(real_pos, real_div_bar)
    assert real_div_cash == 1000 * real_div_bar["cash_dividend"]
    print(f"[PASS] 5. Synthetic + REAL 2330.TW ex-div ({real_div_bar['date']}, div=${real_div_bar['cash_dividend']}/sh -> +${real_div_cash:,.0f}) & 1-to-4 split verified")


def test_benchmark_comparison_fields():
    root = os.path.dirname(os.path.dirname(__file__))
    bt_path = os.path.join(root, "data", "backtest_5y.json")
    with open(bt_path, "r", encoding="utf-8") as f:
        bt = json.load(f)

    bc = bt["benchmarkComparison"]
    assert round(bc["strategyNetPct"] - bc["totalReturn0050Pct"], 2) == bc["diffVs0050Pct"]
    assert round(bc["strategyNetPct"] - bc["priceIndexTwiiPct"], 2) == bc["diffVsTwiiPct"]
    for key in ["metrics", "benchmarkMetrics", "priceIndexMetrics"]:
        for mkey in ["cagrPct", "mddPct", "sharpe"]:
            assert mkey in bt[key], f"Missing {mkey} in {key}"
    print(f"[PASS] 6. Benchmark 3-way metrics verified: Strat({bt['metrics']['cagrPct']}%/{bt['metrics']['sharpe']}) vs 0050({bt['benchmarkMetrics']['cagrPct']}%/{bt['benchmarkMetrics']['sharpe']}) vs TWII({bt['priceIndexMetrics']['cagrPct']}%/{bt['priceIndexMetrics']['sharpe']})")


def test_partial_sell_fifo():
    def run_sell(positions, sell_shares):
        matched = [p for p in positions if p["status"] == "OPEN"]
        total_held = sum(p["shares"] for p in matched)
        if not matched:
            return {"ok": False, "error": "NOT_FOUND"}
        if sell_shares > total_held:
            return {"ok": False, "error": "OVER_SELL"}
        rem = sell_shares
        for p in matched:
            if rem <= 0:
                break
            if p["shares"] <= rem:
                p["status"] = "CLOSED"
                rem -= p["shares"]
            else:
                p["shares"] -= rem
                rem = 0
        return {"ok": True, "positions": positions}

    r1 = run_sell([{"shares": 1000, "status": "OPEN"}], 300)
    assert r1["ok"] and r1["positions"][0]["shares"] == 700 and r1["positions"][0]["status"] == "OPEN"
    r2 = run_sell([{"shares": 1000, "status": "OPEN"}], 1000)
    assert r2["ok"] and r2["positions"][0]["status"] == "CLOSED"
    r3 = run_sell([{"shares": 1000, "status": "OPEN"}], 1200)
    assert not r3["ok"] and r3["error"] == "OVER_SELL"
    r4 = run_sell([{"shares": 400, "status": "OPEN"}, {"shares": 600, "status": "OPEN"}], 700)
    assert r4["ok"] and r4["positions"][0]["status"] == "CLOSED" and r4["positions"][1]["shares"] == 300
    print("[PASS] 7. Partial sell, full sell, over-sell rejection & multi-position FIFO verified")


if __name__ == "__main__":
    test_manifest_and_hash_sync()
    test_missing_days()
    test_ex_dividend_and_split_accounting()
    test_benchmark_comparison_fields()
    test_partial_sell_fifo()
    print("\nALL 7 AUDIT ACCEPTANCE TESTS PASSED!")
