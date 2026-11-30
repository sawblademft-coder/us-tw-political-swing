/**
 * 美國政商數據與台股對接交易系統 - Google Apps Script 後端 (v2.4)
 * 架構：GitHub Actions (美股爬蟲) -> GAS (doPost/定時掃描) -> Google Sheets -> GitHub Pages / LINE
 */

const SHEET_NAMES = {
  CONFIG: 'Config',
  MAPPING: 'Mapping_Matrix',
  US_SIGNALS: 'US_Signals',
  TW_DAILY: 'TW_Watchlist_Daily',
  POSITIONS: 'Positions',
  TRADE_LOG: 'Trade_Log',
  HEALTH: 'Scraper_Health',
  WEEKLY: 'Weekly_Reports'
};

// ==================== 工具函式 ====================

function getSS() {
  return SpreadsheetApp.getActiveSpreadsheet();
}

function getConfigMap(ss) {
  const sheet = ss.getSheetByName(SHEET_NAMES.CONFIG);
  const data = sheet.getDataRange().getValues();
  const map = {};
  for (let i = 1; i < data.length; i++) {
    if (data[i][0]) map[String(data[i][0]).trim()] = data[i][1];
  }
  return map;
}

function setConfigValue(ss, key, value) {
  const sheet = ss.getSheetByName(SHEET_NAMES.CONFIG);
  const data = sheet.getDataRange().getValues();
  for (let i = 1; i < data.length; i++) {
    if (String(data[i][0]).trim() === key) {
      sheet.getRange(i + 1, 2).setValue(value);
      return;
    }
  }
}

function sheetToObjects(sheet) {
  if (!sheet || sheet.getLastRow() < 2) return [];
  const data = sheet.getDataRange().getValues();
  const headers = data[0].map(h => String(h).trim());
  const rows = [];
  for (let i = 1; i < data.length; i++) {
    const obj = {};
    let hasValue = false;
    for (let j = 0; j < headers.length; j++) {
      obj[headers[j]] = data[i][j];
      if (data[i][j] !== '' && data[i][j] !== null) hasValue = true;
    }
    if (hasValue) rows.push(obj);
  }
  return rows;
}

function jsonResponse(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function nowTaipeiStr() {
  return Utilities.formatDate(new Date(), 'Asia/Taipei', 'yyyy-MM-dd HH:mm:ss');
}

function todayTaipeiStr() {
  return Utilities.formatDate(new Date(), 'Asia/Taipei', 'yyyy-MM-dd');
}

// ==================== Web App API (doGet / doPost) ====================

function doGet(e) {
  try {
    const params = (e && e.parameter) ? e.parameter : {};
    const action = params.action || 'get_public_dashboard';
    const ss = getSS();
    const cfg = getConfigMap(ss);

    if (action === 'get_us_symbols') {
      if (String(params.token || '') !== String(cfg.INGEST_TOKEN || '')) {
        return jsonResponse({ ok: false, error: 'Unauthorized token' });
      }
      const mappings = sheetToObjects(ss.getSheetByName(SHEET_NAMES.MAPPING));
      const set = {};
      mappings.forEach(m => {
        if (m.Enabled === true || String(m.Enabled).toUpperCase() === 'TRUE') {
          String(m.USSymbol || '').split(',').forEach(s => {
            const sym = s.trim().toUpperCase();
            if (sym) set[sym] = true;
          });
        }
      });
      return jsonResponse({ ok: true, symbols: Object.keys(set) });
    }

    if (action === 'get_public_dashboard') {
      const publicCfg = {
        TOTAL_CAPITAL: Number(cfg.TOTAL_CAPITAL || 1000000),
        TRADING_MODE: String(cfg.TRADING_MODE || 'PAPER'),
        MAX_INDUSTRY_PCT: Number(cfg.MAX_INDUSTRY_PCT || 0.15),
        MAX_STOCK_PCT: Number(cfg.MAX_STOCK_PCT || 0.10),
        STOP_LOSS_PCT: Number(cfg.STOP_LOSS_PCT || -0.08),
        BIAS_20MA_LIMIT: Number(cfg.BIAS_20MA_LIMIT || 0.15),
        LAST_US_SYNC: String(cfg.LAST_US_SYNC || ''),
        LAST_TW_SYNC: String(cfg.LAST_TW_SYNC || ''),
        LAST_REV_SYNC: String(cfg.LAST_REV_SYNC || '')
      };
      return jsonResponse({
        ok: true,
        config: publicCfg,
        mappings: sheetToObjects(ss.getSheetByName(SHEET_NAMES.MAPPING)),
        usSignals: sheetToObjects(ss.getSheetByName(SHEET_NAMES.US_SIGNALS)),
        twDaily: sheetToObjects(ss.getSheetByName(SHEET_NAMES.TW_DAILY)),
        health: sheetToObjects(ss.getSheetByName(SHEET_NAMES.HEALTH)),
        weeklyReports: sheetToObjects(ss.getSheetByName(SHEET_NAMES.WEEKLY))
      });
    }

    if (action === 'get_private_data') {
      if (String(params.pin || '') !== String(cfg.ACCESS_PIN || '')) {
        return jsonResponse({ ok: false, error: 'PIN 碼錯誤' });
      }
      const mode = String(params.mode || cfg.TRADING_MODE || 'PAPER').toUpperCase();
      const allPos = sheetToObjects(ss.getSheetByName(SHEET_NAMES.POSITIONS));
      const openPos = allPos.filter(p => String(p.Mode).toUpperCase() === mode && String(p.Status) === 'OPEN');
      const logs = sheetToObjects(ss.getSheetByName(SHEET_NAMES.TRADE_LOG))
        .filter(l => String(l.Mode).toUpperCase() === mode)
        .slice(-50)
        .reverse();

      const totalCap = Number(cfg.TOTAL_CAPITAL || 1000000);
      const industryExposure = {};
      const stockExposure = {};
      let totalInvested = 0;

      openPos.forEach(p => {
        const mv = Number(p.MarketValue || 0);
        totalInvested += mv;
        industryExposure[p.ModuleId] = (industryExposure[p.ModuleId] || 0) + (mv / totalCap);
        stockExposure[p.TWSymbol] = (stockExposure[p.TWSymbol] || 0) + (mv / totalCap);
      });

      return jsonResponse({
        ok: true,
        mode: mode,
        totalCapital: totalCap,
        totalInvested: totalInvested,
        positions: openPos,
        logs: logs,
        industryExposure: industryExposure,
        stockExposure: stockExposure
      });
    }

    return jsonResponse({ ok: false, error: 'Unknown action' });
  } catch (err) {
    return jsonResponse({ ok: false, error: err.message });
  }
}

function doPost(e) {
  try {
    const body = JSON.parse(e.postData.contents || '{}');
    const action = body.action || '';
    const ss = getSS();
    const cfg = getConfigMap(ss);

    if (action === 'ingest_us_signals') {
      if (String(body.token || '') !== String(cfg.INGEST_TOKEN || '')) {
        return jsonResponse({ ok: false, error: 'Unauthorized token' });
      }
      const count = upsertUSSignals(ss, body.signals || []);
      updateScraperHealth(ss, body.health || []);
      evaluateReverseSellAlerts(ss, cfg);
      setConfigValue(ss, 'LAST_US_SYNC', nowTaipeiStr());
      return jsonResponse({ ok: true, ingested: count });
    }

    // 以下操作需驗證 PIN 碼
    if (String(body.pin || '') !== String(cfg.ACCESS_PIN || '')) {
      return jsonResponse({ ok: false, error: 'PIN 碼錯誤' });
    }

    if (action === 'execute_trade') {
      const res = executeTradeOrder(ss, cfg, body);
      return jsonResponse(res);
    }

    if (action === 'update_config') {
      if (body.tradingMode) setConfigValue(ss, 'TRADING_MODE', String(body.tradingMode).toUpperCase());
      if (body.totalCapital) setConfigValue(ss, 'TOTAL_CAPITAL', Number(body.totalCapital));
      return jsonResponse({ ok: true });
    }

    if (action === 'trigger_tw_scan') {
      const summary = runTaiwanDailyScan();
      return jsonResponse({ ok: true, summary: summary });
    }

    if (action === 'trigger_rev_sync') {
      const count = syncMonthlyRevenue();
      return jsonResponse({ ok: true, updated: count });
    }

    return jsonResponse({ ok: false, error: 'Unknown POST action' });
  } catch (err) {
    return jsonResponse({ ok: false, error: err.message });
  }
}

// ==================== 美股訊號寫入與反向拋售偵測 ====================

function upsertUSSignals(ss, signals) {
  const sheet = ss.getSheetByName(SHEET_NAMES.US_SIGNALS);
  const existing = sheet.getDataRange().getValues();
  const idToRow = {};
  for (let i = 1; i < existing.length; i++) {
    if (existing[i][0]) idToRow[String(existing[i][0])] = i + 1;
  }

  let added = 0;
  signals.forEach(s => {
    const row = [
      s.signalId, s.source, s.usSymbol, s.politician, s.committee,
      s.txType, s.txDate, s.disclosureDate, s.lagDays, s.amountRange,
      s.amountMinUSD, s.instFlowScore, s.instFlowNote, s.weightedScore,
      s.status, s.createdAt
    ];
    if (idToRow[s.signalId]) {
      sheet.getRange(idToRow[s.signalId], 1, 1, row.length).setValues([row]);
    } else {
      sheet.appendRow(row);
      added++;
    }
  });
  return added;
}

function updateScraperHealth(ss, healthList) {
  const sheet = ss.getSheetByName(SHEET_NAMES.HEALTH);
  const data = sheet.getDataRange().getValues();
  healthList.forEach(h => {
    let found = false;
    for (let i = 1; i < data.length; i++) {
      if (String(data[i][0]) === String(h.source)) {
        sheet.getRange(i + 1, 1, 1, 5).setValues([[
          h.source, h.lastRun, h.status, h.recordsFetched, h.errorMsg || ''
        ]]);
        found = true;
        break;
      }
    }
    if (!found) {
      sheet.appendRow([h.source, h.lastRun, h.status, h.recordsFetched, h.errorMsg || '']);
    }
  });
}

function evaluateReverseSellAlerts(ss, cfg) {
  const lookbackDays = Number(cfg.SELLOFF_LOOKBACK_DAYS || 60);
  const exitDays = Number(cfg.SELLOFF_EXIT_DAYS || 3);
  const usSignals = sheetToObjects(ss.getSheetByName(SHEET_NAMES.US_SIGNALS));
  const now = new Date();

  const recentSellSymbols = {};
  usSignals.forEach(sig => {
    if (String(sig.TxType).toUpperCase() !== 'SELL') return;
    const dStr = String(sig.DisclosureDate || sig.TxDate || '');
    if (!dStr) return;
    const d = new Date(dStr);
    const diffDays = (now - d) / (1000 * 60 * 60 * 24);
    if (diffDays >= 0 && diffDays <= lookbackDays) {
      recentSellSymbols[String(sig.USSymbol).toUpperCase()] = dStr;
    }
  });

  const posSheet = ss.getSheetByName(SHEET_NAMES.POSITIONS);
  if (posSheet.getLastRow() < 2) return;
  const posData = posSheet.getDataRange().getValues();
  const deadlineDate = new Date(now.getTime() + exitDays * 24 * 60 * 60 * 1000);
  const deadlineStr = Utilities.formatDate(deadlineDate, 'Asia/Taipei', 'yyyy-MM-dd');

  for (let i = 1; i < posData.length; i++) {
    if (String(posData[i][19]) !== 'OPEN') continue;
    const usSym = String(posData[i][6] || '').toUpperCase();
    const matched = usSym.split(',').some(sym => recentSellSymbols[sym.trim()]);
    if (matched && posData[i][16] !== true) {
      posSheet.getRange(i + 1, 17).setValue(true); // ReverseSellAlert
      posSheet.getRange(i + 1, 18).setValue(deadlineStr); // ExitDeadlineDate
      posSheet.getRange(i + 1, 19).setValue('⚠️ 反向拋售3日清倉');
    }
  }
}

// ==================== 台股日線掃描與 SOP 判定 ====================

function fetchYahooTWData(twSymbol, twMarket) {
  const suffix = String(twMarket).toUpperCase() === 'TPEX' ? '.TWO' : '.TW';
  const url = `https://query1.finance.yahoo.com/v8/finance/chart/${twSymbol}${suffix}?range=4mo&interval=1d`;
  const resp = UrlFetchApp.fetch(url, { muteHttpExceptions: true });
  if (resp.getResponseCode() !== 200) return null;
  const json = JSON.parse(resp.getContentText());
  const result = json.chart && json.chart.result && json.chart.result[0];
  if (!result) return null;

  const quote = result.indicators.quote[0];
  const closes = [];
  const vols = [];
  for (let i = 0; i < quote.close.length; i++) {
    if (quote.close[i] !== null && quote.volume[i] !== null) {
      closes.push(Number(quote.close[i]));
      vols.push(Number(quote.volume[i]) / 1000); // 換算為張
    }
  }
  if (closes.length < 20) return null;

  const last = closes[closes.length - 1];
  const prev = closes[closes.length - 2] || last;
  const avg = arr => arr.reduce((a, b) => a + b, 0) / arr.length;
  const ma20 = avg(closes.slice(-20));
  const ma60 = closes.length >= 60 ? avg(closes.slice(-60)) : avg(closes);
  const volMA5 = avg(vols.slice(-5));
  const lastVol = vols[vols.length - 1];

  return {
    closePrice: Number(last.toFixed(2)),
    prevClose: Number(prev.toFixed(2)),
    changePct: Number((((last - prev) / prev) * 100).toFixed(2)),
    volumeLots: Math.round(lastVol),
    volMA5: Math.round(volMA5),
    isVolShrink: lastVol < volMA5 * 0.85,
    ma20: Number(ma20.toFixed(2)),
    ma60: Number(ma60.toFixed(2)),
    bias20Pct: Number((((last - ma20) / ma20) * 100).toFixed(2))
  };
}

function runTaiwanDailyScan() {
  const ss = getSS();
  const cfg = getConfigMap(ss);
  const biasLimitPct = Number(cfg.BIAS_20MA_LIMIT || 0.15) * 100;
  const mappings = sheetToObjects(ss.getSheetByName(SHEET_NAMES.MAPPING))
    .filter(m => m.Enabled === true || String(m.Enabled).toUpperCase() === 'TRUE');
  const usSignals = sheetToObjects(ss.getSheetByName(SHEET_NAMES.US_SIGNALS));
  const existingDaily = sheetToObjects(ss.getSheetByName(SHEET_NAMES.TW_DAILY));
  const revCache = {};
  existingDaily.forEach(d => {
    revCache[String(d.TWSymbol)] = {
      revMonth: d.RevMonth || '',
      revYoY: d.RevYoY || '',
      revMoM: d.RevMoM || '',
      revBreakout: d.RevBreakout === true || String(d.RevBreakout).toUpperCase() === 'TRUE'
    };
  });

  const rows = [];
  const priceMap = {};
  const alerts = [];

  mappings.forEach(m => {
    const sym = String(m.TWSymbol).trim();
    const market = String(m.TWMarket || 'TWSE').trim();
    const tech = fetchYahooTWData(sym, market);
    if (!tech) return;

    priceMap[sym] = tech;
    const chaseForbidden = tech.bias20Pct > biasLimitPct;
    const belowMA60 = tech.closePrice < tech.ma60;

    // 檢查是否有對應美股活躍買進訊號
    const usList = String(m.USSymbol || '').split(',').map(x => x.trim().toUpperCase());
    const matchedBuySignals = usSignals.filter(s =>
      usList.includes(String(s.USSymbol).toUpperCase()) && String(s.TxType).toUpperCase() === 'BUY'
    );
    const hasUSSignal = matchedBuySignals.length > 0;
    const hasInstConfirm = matchedBuySignals.some(s => Number(s.InstFlowScore || 0) >= 60);

    const rev = revCache[sym] || { revMonth: '', revYoY: '', revMoM: '', revBreakout: false };

    let sopStage = '觀察追蹤';
    let signalNote = '尚無美股政商大單觸發';
    if (belowMA60) {
      sopStage = '風險警戒 (破季線)';
      signalNote = '收盤跌破 60 日均線，禁止建倉／觸發停損防線';
    } else if (chaseForbidden) {
      sopStage = '階段二：追高禁入';
      signalNote = `乖離20MA達 +${tech.bias20Pct}% (>15%)`;
    } else if (hasUSSignal && hasInstConfirm) {
      const nearSupport = tech.closePrice <= tech.ma20 * 1.03 || tech.closePrice <= tech.ma60 * 1.05;
      if (rev.revBreakout) {
        sopStage = '階段三：第二筆加碼區';
        signalNote = `營收雙增擴張(YoY ${rev.revYoY}%)＋美股機構共振`;
        alerts.push(`🟢 [加碼區] ${sym} ${m.TWName}：營收擴張且技術面穩健`);
      } else if (nearSupport && tech.isVolShrink) {
        sopStage = '階段三：第一筆建倉區';
        signalNote = '回測20/60日線支撐且量縮，符合 20% 建倉點';
        alerts.push(`🟡 [建倉點] ${sym} ${m.TWName}：量縮回測支撐 (${tech.closePrice})`);
      } else {
        sopStage = '階段二：機構驗證通過';
        signalNote = '美股政商＋期權大單一致，等待拉回量縮買點';
      }
    } else if (hasUSSignal) {
      sopStage = '階段一：美股初篩通過';
      signalNote = '已有議員 >10萬美元買進，待機構暗池/期權確認';
    }

    rows.push([
      sym, m.TWName, m.ModuleId, m.ThemeName, m.USSymbol,
      tech.closePrice, tech.prevClose, tech.changePct, tech.volumeLots, tech.volMA5,
      tech.isVolShrink, tech.ma20, tech.ma60, tech.bias20Pct, chaseForbidden, belowMA60,
      rev.revMonth, rev.revYoY, rev.revMoM, rev.revBreakout,
      sopStage, signalNote, nowTaipeiStr()
    ]);
  });

  const dailySheet = ss.getSheetByName(SHEET_NAMES.TW_DAILY);
  if (dailySheet.getLastRow() > 1) {
    dailySheet.getRange(2, 1, dailySheet.getLastRow() - 1, 23).clearContent();
  }
  if (rows.length > 0) {
    dailySheet.getRange(2, 1, rows.length, 23).setValues(rows);
  }

  // 同步更新持倉現價與風控鐵律
  const posAlerts = updatePositionsRisk(ss, cfg, priceMap);
  setConfigValue(ss, 'LAST_TW_SYNC', nowTaipeiStr());

  return { scanned: rows.length, alerts: alerts.concat(posAlerts) };
}

function updatePositionsRisk(ss, cfg, priceMap) {
  const sheet = ss.getSheetByName(SHEET_NAMES.POSITIONS);
  if (sheet.getLastRow() < 2) return [];
  const data = sheet.getDataRange().getValues();
  const totalCap = Number(cfg.TOTAL_CAPITAL || 1000000);
  const stopLossPct = Number(cfg.STOP_LOSS_PCT || -0.08) * 100;
  const riskAlerts = [];

  for (let i = 1; i < data.length; i++) {
    if (String(data[i][19]) !== 'OPEN') continue;
    const sym = String(data[i][2]).trim();
    const shares = Number(data[i][9] || 0);
    const avgCost = Number(data[i][10] || 0);
    const tech = priceMap[sym];
    if (!tech) continue;

    const mv = Math.round(shares * tech.closePrice);
    const weightPct = Number(((mv / totalCap) * 100).toFixed(2));
    const pnlPct = avgCost > 0 ? Number((((tech.closePrice - avgCost) / avgCost) * 100).toFixed(2)) : 0;
    const reverseAlert = data[i][16] === true || String(data[i][16]).toUpperCase() === 'TRUE';

    let riskStatus = '正常持有';
    if (reverseAlert) {
      riskStatus = `🚨 反向拋售3日清倉 (期限 ${data[i][17]})`;
      riskAlerts.push(`🚨 [風控清倉] ${sym} ${data[i][3]}：美股名人反向拋售，須於 ${data[i][17]} 前清倉！`);
    } else if (pnlPct <= stopLossPct) {
      riskStatus = `🔴 觸發 -8% 停損 (${pnlPct}%)`;
      riskAlerts.push(`🔴 [停損觸發] ${sym} ${data[i][3]}：虧損達 ${pnlPct}%，請立即執行停損`);
    } else if (tech.closePrice < tech.ma60) {
      riskStatus = `🔴 跌破 60 日季線 (${tech.ma60})`;
      riskAlerts.push(`🔴 [破季線停損] ${sym} ${data[i][3]}：收盤 ${tech.closePrice} 跌破季線 ${tech.ma60}`);
    }

    sheet.getRange(i + 1, 12, 1, 5).setValues([[tech.closePrice, mv, weightPct, pnlPct, tech.ma60]]);
    sheet.getRange(i + 1, 19).setValue(riskStatus);
  }
  return riskAlerts;
}

// ==================== 公開資訊觀測站月營收同步 ====================

function syncMonthlyRevenue() {
  const ss = getSS();
  const dailySheet = ss.getSheetByName(SHEET_NAMES.TW_DAILY);
  if (dailySheet.getLastRow() < 2) return 0;

  const revMap = {};
  try {
    const twseResp = UrlFetchApp.fetch('https://openapi.twse.com.tw/v1/opendata/t187ap05_L', { muteHttpExceptions: true });
    if (twseResp.getResponseCode() === 200) {
      JSON.parse(twseResp.getContentText()).forEach(item => {
        revMap[String(item['公司代號']).trim()] = {
          month: item['資料年月'] || '',
          yoy: Number(item['營業收入-去年同月增減(%)'] || 0),
          mom: Number(item['營業收入-上月比較增減(%)'] || 0)
        };
      });
    }
    const tpexResp = UrlFetchApp.fetch('https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O', { muteHttpExceptions: true });
    if (tpexResp.getResponseCode() === 200) {
      JSON.parse(tpexResp.getContentText()).forEach(item => {
        revMap[String(item['公司代號']).trim()] = {
          month: item['資料年月'] || '',
          yoy: Number(item['營業收入-去年同月增減(%)'] || 0),
          mom: Number(item['營業收入-上月比較增減(%)'] || 0)
        };
      });
    }
  } catch (err) {
    updateScraperHealth(ss, [{
      source: 'TW_Revenue_MOPS', lastRun: nowTaipeiStr(), status: 'ERROR', recordsFetched: 0, errorMsg: err.message
    }]);
    return 0;
  }

  const data = dailySheet.getDataRange().getValues();
  let updated = 0;
  for (let i = 1; i < data.length; i++) {
    const sym = String(data[i][0]).trim();
    const r = revMap[sym];
    if (r) {
      const breakout = r.yoy > 0 && r.mom > 0;
      dailySheet.getRange(i + 1, 17, 1, 4).setValues([[r.month, Number(r.yoy.toFixed(2)), Number(r.mom.toFixed(2)), breakout]]);
      updated++;
    }
  }

  updateScraperHealth(ss, [{
    source: 'TW_Revenue_MOPS', lastRun: nowTaipeiStr(), status: 'OK', recordsFetched: updated, errorMsg: ''
  }]);
  setConfigValue(ss, 'LAST_REV_SYNC', nowTaipeiStr());
  return updated;
}

// ==================== 倉位交易執行與 10%/15% 防呆 ====================

function executeTradeOrder(ss, cfg, body) {
  const mode = String(body.mode || cfg.TRADING_MODE || 'PAPER').toUpperCase();
  const actionType = String(body.tradeAction || 'BUY').toUpperCase();
  const sym = String(body.twSymbol || '').trim();
  const shares = Number(body.shares || 0);
  const price = Number(body.price || 0);
  const tranche = String(body.tranche || '第一筆 20%');
  if (!sym || shares <= 0 || price <= 0) {
    return { ok: false, error: '請填寫正確的股票代號、股數與價格' };
  }

  const mappings = sheetToObjects(ss.getSheetByName(SHEET_NAMES.MAPPING));
  const mapItem = mappings.find(m => String(m.TWSymbol).trim() === sym);
  if (!mapItem) return { ok: false, error: `映射庫中找不到 ${sym}` };

  const posSheet = ss.getSheetByName(SHEET_NAMES.POSITIONS);
  const logSheet = ss.getSheetByName(SHEET_NAMES.TRADE_LOG);
  const totalCap = Number(cfg.TOTAL_CAPITAL || 1000000);
  const maxStockPct = Number(cfg.MAX_STOCK_PCT || 0.10);
  const maxIndPct = Number(cfg.MAX_INDUSTRY_PCT || 0.15);
  const orderAmt = Math.round(shares * price);

  const allPos = sheetToObjects(posSheet).filter(p => String(p.Mode).toUpperCase() === mode && String(p.Status) === 'OPEN');

  if (actionType === 'BUY') {
    const totalInvested = allPos.reduce((s, p) => s + Number(p.MarketValue || 0), 0);
    const availableCash = totalCap - totalInvested;
    if (orderAmt > availableCash) {
      return { ok: false, error: `可用現金不足：目前剩餘可用資金僅 $${availableCash.toLocaleString()} 元！` };
    }

    const currentStockAmt = allPos.filter(p => String(p.TWSymbol) === sym).reduce((s, p) => s + Number(p.MarketValue || 0), 0);
    const currentIndAmt = allPos.filter(p => String(p.ModuleId) === String(mapItem.ModuleId)).reduce((s, p) => s + Number(p.MarketValue || 0), 0);

    if ((currentStockAmt + orderAmt) / totalCap > maxStockPct) {
      return { ok: false, error: `違反風控鐵律：單一個股 (${sym}) 曝險將超過 ${(maxStockPct * 100).toFixed(0)}% 上限！` };
    }
    if ((currentIndAmt + orderAmt) / totalCap > maxIndPct) {
      return { ok: false, error: `違反風控鐵律：單一產業主題 (${mapItem.ThemeName}) 曝險將超過 ${(maxIndPct * 100).toFixed(0)}% 上限！` };
    }

    const posId = `POS-${mode}-${sym}-${Date.now()}`;
    const weightPct = Number(((orderAmt / totalCap) * 100).toFixed(2));
    posSheet.appendRow([
      posId, mode, sym, mapItem.TWName, mapItem.ModuleId, mapItem.ThemeName, mapItem.USSymbol,
      todayTaipeiStr(), tranche, shares, price, price, orderAmt, weightPct, 0, 0,
      false, '', '正常持有', 'OPEN'
    ]);
  } else if (actionType === 'SELL') {
    const data = posSheet.getDataRange().getValues();
    const matchedRows = [];
    let totalHeld = 0;
    for (let i = 1; i < data.length; i++) {
      if (String(data[i][1]).toUpperCase() === mode && String(data[i][2]) === sym && String(data[i][19]) === 'OPEN') {
        const rowShares = Number(data[i][9] || 0);
        matchedRows.push({ rowIdx: i + 1, rowShares: rowShares, curPrice: Number(data[i][11] || price) });
        totalHeld += rowShares;
      }
    }
    if (matchedRows.length === 0) return { ok: false, error: `找不到 ${sym} 的持有部位` };
    if (shares > totalHeld) {
      return { ok: false, error: `賣出股數 (${shares}) 超過目前持有總股數 (${totalHeld})！` };
    }

    let remaining = shares;
    for (let k = 0; k < matchedRows.length && remaining > 0; k++) {
      const item = matchedRows[k];
      if (item.rowShares <= remaining) {
        posSheet.getRange(item.rowIdx, 20).setValue('CLOSED');
        posSheet.getRange(item.rowIdx, 19).setValue(`已賣出結算 @${price}`);
        remaining -= item.rowShares;
      } else {
        const newShares = item.rowShares - remaining;
        const newMv = Math.round(newShares * item.curPrice);
        const newWeight = Number(((newMv / totalCap) * 100).toFixed(2));
        posSheet.getRange(item.rowIdx, 10).setValue(newShares);
        posSheet.getRange(item.rowIdx, 13, 1, 2).setValues([[newMv, newWeight]]);
        posSheet.getRange(item.rowIdx, 19).setValue(`部分減碼 ${remaining} 股 @${price}`);
        remaining = 0;
      }
    }
  }

  logSheet.appendRow([
    `LOG-${Date.now()}`, nowTaipeiStr(), mode, actionType, sym, mapItem.TWName,
    shares, price, orderAmt, tranche, body.note || ''
  ]);
  return { ok: true };
}

// ==================== LINE 推播與排程 ====================

function sendLineMessage(ss, text) {
  const cfg = getConfigMap(ss);
  const token = String(cfg.LINE_CHANNEL_ACCESS_TOKEN || '').trim();
  const userId = String(cfg.LINE_USER_ID || '').trim();
  if (!token || !userId) return;

  UrlFetchApp.fetch('https://api.line.me/v2/bot/message/push', {
    method: 'post',
    contentType: 'application/json',
    headers: { Authorization: `Bearer ${token}` },
    payload: JSON.stringify({ to: userId, messages: [{ type: 'text', text: text }] }),
    muteHttpExceptions: true
  });
}

function pushMorningUSAlert() {
  const ss = getSS();
  const signals = sheetToObjects(ss.getSheetByName(SHEET_NAMES.US_SIGNALS));
  const health = sheetToObjects(ss.getSheetByName(SHEET_NAMES.HEALTH));
  const today = todayTaipeiStr();

  const recentBuys = signals.filter(s => String(s.TxType) === 'BUY' && String(s.CreatedAt).indexOf(today) === 0);
  const sellAlerts = signals.filter(s => String(s.TxType) === 'SELL');
  const broken = health.filter(h => String(h.Status) === 'ERROR');

  if (recentBuys.length === 0 && sellAlerts.length === 0 && broken.length === 0) return;

  let msg = `🇺🇸 [美台政商波段｜08:30 早盤警戒]\n`;
  if (recentBuys.length > 0) {
    msg += `\n📌 今日美股政商新買訊 (${recentBuys.length} 筆)：\n`;
    recentBuys.slice(0, 5).forEach(s => {
      msg += `• ${s.USSymbol}｜${s.Politician} (${s.AmountRange})｜機構分 ${s.InstFlowScore}\n`;
    });
  }
  if (sellAlerts.length > 0) {
    msg += `\n⚠️ 美股反向拋售警示：共 ${sellAlerts.length} 筆，請留意 3 日清倉倒數。\n`;
  }
  if (broken.length > 0) {
    msg += `\n🔧 爬蟲異常：${broken.map(b => b.Source).join(', ')}\n`;
  }
  sendLineMessage(ss, msg.trim());
}

function runAfternoonScanAndAlert() {
  const ss = getSS();
  const res = runTaiwanDailyScan();
  if (res.alerts && res.alerts.length > 0) {
    const msg = `🇹🇼 [美台政商波段｜14:00 盤後事件]\n\n` + res.alerts.join('\n');
    sendLineMessage(ss, msg);
  }
}

function pushSundayWeeklyReport() {
  const ss = getSS();
  const cfg = getConfigMap(ss);
  const signals = sheetToObjects(ss.getSheetByName(SHEET_NAMES.US_SIGNALS));
  const pos = sheetToObjects(ss.getSheetByName(SHEET_NAMES.POSITIONS)).filter(p => p.Status === 'OPEN');

  const calcPnL = mode => {
    const list = pos.filter(p => p.Mode === mode);
    if (list.length === 0) return 0;
    const avg = list.reduce((s, p) => s + Number(p.UnrealizedPct || 0), 0) / list.length;
    return Number(avg.toFixed(2));
  };

  const paperPnL = calcPnL('PAPER');
  const realPnL = calcPnL('REAL');
  const alertsCount = pos.filter(p => String(p.RiskStatus) !== '正常持有').length;
  const summary = `美股訊號 ${signals.length} 筆｜活躍持倉 ${pos.length} 檔｜模擬均報酬 ${paperPnL}%｜實戰均報酬 ${realPnL}%｜風控警示 ${alertsCount} 檔`;

  ss.getSheetByName(SHEET_NAMES.WEEKLY).appendRow([
    todayTaipeiStr(), signals.length, pos.length, paperPnL, realPnL, alertsCount, summary
  ]);

  const msg = `📊 [美台政商波段｜週日覆盤週報]\n${summary}\n\n看板網址：${cfg.WEB_APP_URL || '尚未設定'}`;
  sendLineMessage(ss, msg);
}

/**
 * 執行一次即可建立所有定時排程
 */
function setupTriggers() {
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));

  // 每日 08:30 早盤前推播美股政商與反轉警戒
  ScriptApp.newTrigger('pushMorningUSAlert')
    .timeBased().everyDays(1).atHour(8).nearMinute(30).create();

  // 每日 14:00 台股收盤掃描 + 事件制 LINE 推播
  ScriptApp.newTrigger('runAfternoonScanAndAlert')
    .timeBased().everyDays(1).atHour(14).nearMinute(0).create();

  // 每日 18:00 同步公開資訊觀測站月營收
  ScriptApp.newTrigger('syncMonthlyRevenue')
    .timeBased().everyDays(1).atHour(18).nearMinute(0).create();

  // 每週日 20:00 週報覆盤
  ScriptApp.newTrigger('pushSundayWeeklyReport')
    .timeBased().onWeekDay(ScriptApp.WeekDay.SUNDAY).atHour(20).nearMinute(0).create();
}
