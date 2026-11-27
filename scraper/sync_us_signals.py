"""
美股政商數據與機構流向免費爬蟲 (GitHub Actions -> GAS)
整合三大來源：
1. Capitol Trades (25% 權重): 公開議員申報與交易日/揭露日時間差
2. Quiver Quantitative (40% 權重): 公開國會交易與合約參考
3. 免費機構替代源 (35% 權重): yfinance 期權 Call/Put 異常量比與量價結構
"""

import json
import os
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

import requests
import yfinance as yf
from bs4 import BeautifulSoup

DEFAULT_US_SYMBOLS = ["NVDA", "AMD", "ETN", "GEV", "LMT", "RTX", "AMAT", "KLAC"]
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/html;q=0.9,*/*;q=0.8",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def parse_amount_min(amount_str: str) -> int:
    """從金額區間字串萃取下限美元金額 (e.g. '100K–250K' -> 100000)."""
    if not amount_str:
        return 0
    s = str(amount_str).upper().replace(",", "").replace("$", "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*([KM]?)", s)
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2)
    if unit == "K":
        val *= 1000
    elif unit == "M":
        val *= 1_000_000
    return int(val)


def fetch_target_symbols(gas_url: str, token: str) -> List[str]:
    """從 GAS 動態讀取 Mapping_Matrix 中的美股標的清單。"""
    if not gas_url or not token:
        return DEFAULT_US_SYMBOLS
    try:
        resp = requests.get(
            gas_url,
            params={"action": "get_us_symbols", "token": token},
            timeout=20,
        )
        if resp.status_code == 200:
            data = resp.json()
            syms = data.get("symbols") or []
            if syms:
                return sorted(list({s.strip().upper() for s in syms if s.strip()}))
    except Exception as exc:
        print(f"[WARN] Failed to fetch dynamic US symbols from GAS: {exc}")
    return DEFAULT_US_SYMBOLS


def fetch_capitol_trades(target_symbols: List[str]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """抓取 Capitol Trades 公開議員交易資料。"""
    signals: List[Dict[str, Any]] = []
    health = {
        "source": "CapitolTrades",
        "lastRun": now_iso(),
        "status": "OK",
        "recordsFetched": 0,
        "errorMsg": "",
    }
    try:
        url = "https://bff.capitoltrades.com/trades?page=1&pageSize=100"
        resp = requests.get(url, headers=HEADERS, timeout=25)
        resp.raise_for_status()
        payload = resp.json()
        rows = payload.get("data") or []
        target_set = set(target_symbols)

        for item in rows:
            asset = item.get("asset") or {}
            ticker_raw = (asset.get("assetTicker") or "").split(":")[0].strip().upper()
            if ticker_raw not in target_set:
                continue

            politician_obj = item.get("politician") or {}
            pol_name = (
                f"{politician_obj.get('firstName', '')} {politician_obj.get('lastName', '')}".strip()
                or "Unknown"
            )
            committees = politician_obj.get("committees") or []
            comm_str = ", ".join(committees[:2]) if isinstance(committees, list) else str(committees)

            tx_type = (item.get("txType") or "").lower()
            tx_date = (item.get("txDate") or "")[:10]
            pub_date = (item.get("pubDate") or "")[:10]

            lag_days = 0
            if tx_date and pub_date:
                try:
                    d1 = datetime.strptime(tx_date, "%Y-%m-%d")
                    d2 = datetime.strptime(pub_date, "%Y-%m-%d")
                    lag_days = max(0, (d2 - d1).days)
                except ValueError:
                    lag_days = 0

            size = item.get("size") or ""
            size_range = item.get("sizeRangeHigh") or item.get("sizeRangeLow") or ""
            amt_str = str(size or size_range or "")
            amt_min = parse_amount_min(amt_str)

            # 篩選單筆 > 10 萬美元買進，或任何反向拋售（供 60 天風控監控）
            if tx_type == "buy" and amt_min < 100_000:
                continue

            sig_id = f"CT-{ticker_raw}-{tx_date}-{pol_name[:10].replace(' ', '')}-{tx_type}"
            signals.append(
                {
                    "signalId": sig_id,
                    "source": "CapitolTrades",
                    "usSymbol": ticker_raw,
                    "politician": pol_name,
                    "committee": comm_str or "Congress",
                    "txType": "BUY" if tx_type == "buy" else "SELL",
                    "txDate": tx_date,
                    "disclosureDate": pub_date,
                    "lagDays": lag_days,
                    "amountRange": amt_str or ">= $100K",
                    "amountMinUSD": amt_min,
                }
            )

        health["recordsFetched"] = len(signals)
    except Exception as exc:
        health["status"] = "ERROR"
        health["errorMsg"] = str(exc)[:200]
    return signals, health


def fetch_quiver_signals(target_symbols: List[str]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """嘗試抓取 Quiver Quantitative 公開國會交易頁摘要。"""
    signals: List[Dict[str, Any]] = []
    health = {
        "source": "QuiverQuant",
        "lastRun": now_iso(),
        "status": "OK",
        "recordsFetched": 0,
        "errorMsg": "",
    }
    try:
        url = "https://www.quiverquant.com/congresstrading/"
        resp = requests.get(url, headers=HEADERS, timeout=25)
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")

        soup = BeautifulSoup(resp.text, "html.parser")
        target_set = set(target_symbols)
        rows = soup.select("table tbody tr")

        for tr in rows[:80]:
            cols = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(cols) < 4:
                continue
            row_text = " ".join(cols).upper()
            matched = [sym for sym in target_set if re.search(rf"\b{re.escape(sym)}\b", row_text)]
            if not matched:
                continue
            sym = matched[0]
            tx_type = "SELL" if "SALE" in row_text or "SELL" in row_text else "BUY"
            amt_min = parse_amount_min(row_text)
            if tx_type == "BUY" and amt_min > 0 and amt_min < 100_000:
                continue
            pol = cols[1] if len(cols) > 1 else "CongressMember"
            tx_date = cols[0][:10] if cols[0] else datetime.now(timezone.utc).strftime("%Y-%m-%d")
            sig_id = f"QQ-{sym}-{tx_date}-{pol[:8].replace(' ', '')}-{tx_type}"
            signals.append(
                {
                    "signalId": sig_id,
                    "source": "QuiverQuant",
                    "usSymbol": sym,
                    "politician": pol,
                    "committee": "Quiver Public",
                    "txType": tx_type,
                    "txDate": tx_date,
                    "disclosureDate": tx_date,
                    "lagDays": 0,
                    "amountRange": cols[3] if len(cols) > 3 else "Public",
                    "amountMinUSD": amt_min or 100_000,
                }
            )
        health["recordsFetched"] = len(signals)
        if len(rows) == 0:
            health["status"] = "DEGRADED"
            health["errorMsg"] = "公開頁面採動態載入，已由 CapitolTrades 主力補位"
    except Exception as exc:
        health["status"] = "DEGRADED"
        health["errorMsg"] = f"受限/改版 ({str(exc)[:120]})，已由 CapitolTrades 補位"
    return signals, health


def fetch_inst_flow_alt(target_symbols: List[str]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    免費機構流向替代源 (取代 Unusual Whales Dark Pool / GEX):
    透過 yfinance 檢視最近兩個到期日的 Call/Put 成交量比與異常未平倉比。
    """
    flow_map: Dict[str, Dict[str, Any]] = {}
    health = {
        "source": "DarkPool_Options_Alt",
        "lastRun": now_iso(),
        "status": "OK",
        "recordsFetched": 0,
        "errorMsg": "",
    }
    errors = []
    for sym in target_symbols:
        try:
            ticker = yf.Ticker(sym)
            exps = ticker.options or []
            call_vol = 0
            put_vol = 0
            unusual_hits = 0

            for exp in exps[:2]:
                chain = ticker.option_chain(exp)
                calls = chain.calls
                puts = chain.puts
                call_vol += int(calls["volume"].fillna(0).sum())
                put_vol += int(puts["volume"].fillna(0).sum())
                if "openInterest" in calls.columns:
                    unusual_hits += int(
                        ((calls["volume"].fillna(0) > calls["openInterest"].fillna(0) * 1.5) & (calls["volume"].fillna(0) > 200)).sum()
                    )

            total_vol = call_vol + put_vol
            call_ratio = (call_vol / total_vol) if total_vol > 0 else 0.5
            # 分數 0~100：Call 佔比 > 60% 且有異常大單加分
            score = int(min(100, max(10, call_ratio * 80 + min(unusual_hits, 5) * 4)))
            note = f"Call比 {call_ratio*100:.0f}%｜Call量 {call_vol:,} / Put量 {put_vol:,}｜異常合約 {unusual_hits}"

            flow_map[sym] = {"score": score, "note": note}
            health["recordsFetched"] += 1
        except Exception as exc:
            errors.append(f"{sym}:{str(exc)[:40]}")
            flow_map[sym] = {"score": 50, "note": "期權數據暫無"}

    if errors and health["recordsFetched"] == 0:
        health["status"] = "ERROR"
        health["errorMsg"] = "; ".join(errors)[:200]
    elif errors:
        health["status"] = "DEGRADED"
        health["errorMsg"] = "; ".join(errors)[:200]
    return flow_map, health


def main() -> int:
    gas_url = os.environ.get("GAS_WEB_APP_URL", "").strip()
    token = os.environ.get("INGEST_TOKEN", "").strip()

    target_symbols = fetch_target_symbols(gas_url, token)
    print(f"[INFO] Target US symbols ({len(target_symbols)}): {target_symbols}")

    ct_signals, ct_health = fetch_capitol_trades(target_symbols)
    qq_signals, qq_health = fetch_quiver_signals(target_symbols)
    flow_map, flow_health = fetch_inst_flow_alt(target_symbols)

    all_signals = ct_signals + qq_signals
    for sig in all_signals:
        sym = sig["usSymbol"]
        flow = flow_map.get(sym, {"score": 50, "note": "N/A"})
        sig["instFlowScore"] = flow["score"]
        sig["instFlowNote"] = flow["note"]

        # 依規格書權重：Quiver 40% + UW/機構替代 35% + CapitolTrades 25%
        base_pol_score = 85 if sig["amountMinUSD"] >= 250_000 else 70
        if sig["source"] == "QuiverQuant":
            weighted = round(base_pol_score * 0.40 + flow["score"] * 0.35 + 65 * 0.25, 1)
        else:
            weighted = round(65 * 0.40 + flow["score"] * 0.35 + base_pol_score * 0.25, 1)

        sig["weightedScore"] = weighted
        sig["status"] = "SELLOFF_ALERT" if sig["txType"] == "SELL" else "ACTIVE_BUY"
        sig["createdAt"] = now_iso()

    payload = {
        "action": "ingest_us_signals",
        "token": token,
        "signals": all_signals,
        "health": [ct_health, qq_health, flow_health],
    }

    print(f"[INFO] Collected {len(all_signals)} signals. Health: {[h['status'] for h in payload['health']]}")

    if not gas_url:
        print("[WARN] GAS_WEB_APP_URL not set. Printing dry-run summary only.")
        print(json.dumps(payload["health"], ensure_ascii=False, indent=2))
        return 0

    resp = requests.post(gas_url, json=payload, timeout=30)
    print(f"[INFO] GAS response ({resp.status_code}): {resp.text[:300]}")
    resp.raise_for_status()
    return 0


if __name__ == "__main__":
    sys.exit(main())
