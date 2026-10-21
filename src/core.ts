import { readFileSync } from "fs";
import { fileURLToPath } from "url";
import { dirname, join } from "path";

const __dirname = dirname(fileURLToPath(import.meta.url));
const DATA_PATH = join(__dirname, "..", "data", "dataset.json");

export interface DataRecord { [key: string]: any; }

function load(): DataRecord[] {
  try {
    return JSON.parse(readFileSync(DATA_PATH, "utf-8"));
  } catch {
    return [];
  }
}

function numericValues(rows: DataRecord[], field: string): number[] {
  return rows.map((r) => r[field]).filter((v) => typeof v === "number" && !isNaN(v));
}

function mean(vals: number[]): number { return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : 0; }
function stddev(vals: number[]): number {
  if (vals.length < 2) return 0;
  const m = mean(vals);
  return Math.sqrt(vals.reduce((s, v) => s + (v - m) ** 2, 0) / (vals.length - 1));
}
function percentile(vals: number[], p: number): number {
  if (!vals.length) return 0;
  const s = [...vals].sort((a, b) => a - b);
  const idx = (p / 100) * (s.length - 1);
  const lo = Math.floor(idx), hi = Math.ceil(idx);
  return lo === hi ? s[lo] : s[lo] + (s[hi] - s[lo]) * (idx - lo);
}
function round(n: number | null | undefined, dp = 4): number | null {
  if (n == null || isNaN(n)) return null;
  return Math.round(n * 10 ** dp) / 10 ** dp;
}

function tickerRows(ticker?: string): DataRecord[] {
  const rows = load();
  const filtered = ticker ? rows.filter((r) => r.ticker === ticker) : rows;
  return [...filtered].sort((a, b) => String(a.date).localeCompare(String(b.date)));
}

function closes(rows: DataRecord[]): number[] {
  return rows.map((r) => r.close).filter((v) => typeof v === "number" && !isNaN(v));
}

function dailyReturns(rows: DataRecord[]): number[] {
  const c = closes(rows);
  const out: number[] = [];
  for (let i = 1; i < c.length; i++) out.push(c[i] / c[i - 1] - 1);
  return out;
}

function smaSeries(vals: number[], window: number): number[] {
  return vals.map((_, i) => {
    if (i < window - 1) return NaN;
    let s = 0;
    for (let j = i - window + 1; j <= i; j++) s += vals[j];
    return s / window;
  });
}

function emaSeries(vals: number[], span: number): number[] {
  const k = 2 / (span + 1);
  const out: number[] = [];
  let prev = 0;
  vals.forEach((v, i) => {
    if (i === 0) { prev = v; } else { prev = (v - prev) * k + prev; }
    out.push(prev);
  });
  return out;
}

function pearson(x: number[], y: number[]): number {
  const n = Math.min(x.length, y.length);
  if (n < 2) return 0;
  const xs = x.slice(0, n), ys = y.slice(0, n);
  const mx = mean(xs), my = mean(ys);
  let num = 0, dx = 0, dy = 0;
  for (let i = 0; i < n; i++) { num += (xs[i] - mx) * (ys[i] - my); dx += (xs[i] - mx) ** 2; dy += (ys[i] - my) ** 2; }
  return dx && dy ? num / Math.sqrt(dx * dy) : 0;
}

function maxDrawdown(series: number[]): number {
  let peak = 1, mdd = 0, c = 1;
  for (const v of series) { c *= 1 + v; if (c > peak) peak = c; const dd = (c - peak) / peak; if (dd < mdd) mdd = dd; }
  return mdd;
}

export interface QueryResult {
  total: number;
  returned: number;
  offset: number;
  records: DataRecord[];
}

export async function query(
  filters: DataRecord = {},
  limit = 25,
  offset = 0,
  sortBy?: string,
  sortDir: "asc" | "desc" = "asc"
): Promise<QueryResult> {
  let rows = load();
  for (const [key, value] of Object.entries(filters)) {
    rows = rows.filter((r) => String(r[key]) === String(value));
  }
  if (sortBy) {
    rows.sort((a, b) => {
      const va = a[sortBy], vb = b[sortBy];
      if (va === vb) return 0;
      const cmp = va < vb ? -1 : 1;
      return sortDir === "asc" ? cmp : -cmp;
    });
  }
  const total = rows.length;
  const records = rows.slice(offset, offset + limit);
  return { total, returned: records.length, offset, records };
}

export async function getRecord(idValue: string, idField = "id"): Promise<DataRecord | null> {
  const rows = load();
  return rows.find((r) => String(r[idField]) === String(idValue)) ?? null;
}

export async function stats(fields?: string[]): Promise<DataRecord> {
  const rows = load();
  const numeric: Record<string, number[]> = {};
  const categorical: Record<string, Record<string, number>> = {};
  for (const r of rows) {
    for (const [k, v] of Object.entries(r)) {
      if (fields && !fields.includes(k)) continue;
      if (typeof v === "number" && !isNaN(v)) {
        (numeric[k] = numeric[k] || []).push(v);
      } else if (typeof v === "string" || typeof v === "boolean") {
        const key = String(v);
        if (!categorical[k]) categorical[k] = {};
        categorical[k][key] = (categorical[k][key] || 0) + 1;
      }
    }
  }
  const numericFields: Record<string, any> = {};
  for (const [k, vals] of Object.entries(numeric)) {
    numericFields[k] = {
      min: round(Math.min(...vals), 2), max: round(Math.max(...vals), 2),
      mean: round(mean(vals), 2), median: round(percentile(vals, 50), 2),
      stddev: round(stddev(vals), 2), p25: round(percentile(vals, 25), 2),
      p75: round(percentile(vals, 75), 2), p95: round(percentile(vals, 95), 2),
    };
  }
  return { count: rows.length, numericFields, categoricalFields: categorical };
}

/* ------------------------- Market Analytics ------------------------- */

export async function volatilityAnalysis(ticker?: string, window = 20): Promise<DataRecord> {
  const rows = tickerRows(ticker);
  const r = dailyReturns(rows);
  if (r.length < 2) return { ticker: ticker || "ALL", records: rows.length, note: "insufficient data" };
  const ann = Math.sqrt(252);
  const rolling: DataRecord[] = [];
  for (let i = window; i <= r.length; i++) {
    const w = r.slice(i - window, i);
    rolling.push({ date: rows[i]?.date, realizedVolPct: round(stddev(w) * 100, 3), annualizedVolPct: round(stddev(w) * ann * 100, 3) });
  }
  const rv = stddev(r) * ann;
  const atr: number[] = [];
  for (let i = 1; i < rows.length; i++) {
    const tr = Math.max(
      rows[i].high - rows[i].low,
      Math.abs(rows[i].high - rows[i - 1].close),
      Math.abs(rows[i].low - rows[i - 1].close)
    );
    atr.push(tr);
  }
  const atr14 = atr.slice(-14);
  const v20d = numericValues(rows, "volatility_20d");
  return {
    ticker: ticker || "ALL",
    records: rows.length,
    dailyVolPct: round(stddev(r) * 100, 3),
    annualizedVolPct: round(rv * 100, 3),
    volatilityRegime: rv < 0.15 ? "low" : rv < 0.30 ? "moderate" : rv < 0.45 ? "high" : "extreme",
    atr14: round(mean(atr14), 3),
    field_volatility_20d: v20d.length
      ? {
          mean: round(mean(v20d), 3),
          min: round(Math.min(...v20d), 3),
          max: round(Math.max(...v20d), 3),
        }
      : null,
    rolling,
  };
}

export async function trendDetection(ticker?: string): Promise<DataRecord> {
  const rows = tickerRows(ticker);
  const c = closes(rows);
  if (c.length < 5) return { ticker: ticker || "ALL", total: rows.length };
  const x = c.map((_, i) => i);
  const mx = mean(x), my = mean(c);
  let num = 0, den = 0;
  for (let i = 0; i < c.length; i++) { num += (x[i] - mx) * (c[i] - my); den += (x[i] - mx) ** 2; }
  const slope = den ? num / den : 0;
  const intercept = my - slope * mx;
  const pred = x.map((i) => slope * i + intercept);
  const ssRes = c.reduce((s, v, i) => s + (v - pred[i]) ** 2, 0);
  const ssTot = c.reduce((s, v) => s + (v - my) ** 2, 0);
  const r2 = ssTot ? 1 - ssRes / ssTot : 0;
  const tStat = slope !== 0 ? (slope / (ssRes > 0 ? Math.sqrt(ssRes / (c.length - 2)) / Math.sqrt(den || 1) : 1)) : 0;
  const momentum = (p: number) => (c.length > p ? (c[c.length - 1] / c[c.length - 1 - p] - 1) * 100 : null);
  const sma20 = smaSeries(c, 20), sma50 = smaSeries(c, 50);
  const last = c.length - 1;
  let lastCross = null;
  for (let i = 1; i < c.length; i++) {
    if (Number.isNaN(sma20[i]) || Number.isNaN(sma50[i])) continue;
    if ((sma20[i - 1] <= sma50[i - 1] && sma20[i] > sma50[i])) lastCross = { date: rows[i].date, type: "golden_cross" };
    if ((sma20[i - 1] >= sma50[i - 1] && sma20[i] < sma50[i])) lastCross = { date: rows[i].date, type: "death_cross" };
  }
  const trend = slope > 0 && r2 > 0.4 ? "strong_uptrend" : slope > 0 ? "uptrend" : slope < 0 && r2 > 0.4 ? "strong_downtrend" : slope < 0 ? "downtrend" : "sideways";
  return {
    ticker: ticker || "ALL",
    total: rows.length,
    regression: { slope: round(slope), intercept: round(intercept), rSquared: round(r2), tStatistic: round(tStat) },
    momentumPct: {
      p5d: round(momentum(5)), p20d: round(momentum(20)), p60d: round(momentum(60)),
    },
    sma20: { last: round(sma20[last]), above: !!rows[last] && rows[last].close > sma20[last] },
    sma50: { last: round(sma50[last]), above: !!rows[last] && rows[last].close > sma50[last] },
    lastCrossover: lastCross,
    trend,
  };
}

export async function correlationMatrix(tickers?: string[]): Promise<DataRecord> {
  const all = load();
  const tks = tickers && tickers.length ? tickers : [...new Set(all.map((r) => r.ticker))].sort();
  const byDate: Record<string, Record<string, number>> = {};
  for (const r of all) {
    (byDate[r.date] = byDate[r.date] || {})[r.ticker] = r.close;
  }
  const dates = Object.keys(byDate).sort();
  const series: Record<string, number[]> = {};
  for (const tk of tks) {
    const rets: number[] = [];
    for (let i = 1; i < dates.length; i++) {
      const prev = byDate[dates[i - 1]]?.[tk], cur = byDate[dates[i]]?.[tk];
      if (typeof prev === "number" && typeof cur === "number" && prev > 0) rets.push(cur / prev - 1);
    }
    series[tk] = rets;
  }
  const len = Math.min(...tks.map((t) => series[t].length));
  const matrix: Record<string, Record<string, number | null>> = {};
  const avgByTicker: Record<string, number | null> = {};
  for (const a of tks) {
    matrix[a] = {};
    let sum = 0, n = 0;
    for (const b of tks) {
      const c = round(pearson(series[a].slice(-len), series[b].slice(-len)), 3);
      matrix[a][b] = c;
      if (a !== b && c !== null) { sum += c; n++; }
    }
    avgByTicker[a] = n ? round(sum / n, 3) : null;
  }
  return {
    tickers: tks,
    observations: len,
    matrix,
    averageCorrelationByTicker: avgByTicker,
    mostCorrelated: [...tks].sort((a, b) => (avgByTicker[b] ?? 0) - (avgByTicker[a] ?? 0)).slice(0, 3),
  };
}

export async function technicalIndicators(ticker?: string): Promise<DataRecord> {
  const rows = tickerRows(ticker);
  const c = closes(rows);
  if (c.length < 50) return { ticker: ticker || "ALL", total: rows.length, note: "insufficient data" };
  const ema12 = emaSeries(c, 12), ema26 = emaSeries(c, 26);
  const macdLine = c.map((_, i) => ema12[i] - ema26[i]);
  const signal = emaSeries(macdLine, 9);
  const histogram = macdLine.map((m, i) => m - signal[i]);
  const sma20 = smaSeries(c, 20), sma50 = smaSeries(c, 50);
  const gains: number[] = [], losses: number[] = [];
  for (let i = 1; i < c.length; i++) {
    const diff = c[i] - c[i - 1];
    gains.push(Math.max(0, diff));
    losses.push(Math.max(0, -diff));
  }
  const rsi: (number | null)[] = [null];
  for (let i = 14; i < gains.length; i++) {
    const avgGain = mean(gains.slice(i - 13, i + 1)) || 0;
    const avgLoss = mean(losses.slice(i - 13, i + 1)) || 0;
    rsi.push(avgLoss === 0 ? 100 : round(100 - 100 / (1 + avgGain / avgLoss), 2));
  }
  const last = c.length - 1;
  const bbSd = stddev(c.slice(-20));
  const bbMid = sma20[last];
  return {
    ticker: ticker || "ALL",
    total: rows.length,
    lastPrice: round(c[last], 2),
    sma20: round(sma20[last], 2),
    sma50: round(sma50[last], 2),
    macd: {
      macd: round(macdLine[last], 3), signal: round(signal[last], 3),
      histogram: round(histogram[last], 3),
      crossover: histogram[last] > 0 && histogram[last - 1] <= 0 ? "bullish" : histogram[last] < 0 && histogram[last - 1] >= 0 ? "bearish" : "none",
    },
    rsi: { value: rsi[rsi.length - 1], zone: rsi[rsi.length - 1] != null ? (rsi[rsi.length - 1]! > 70 ? "overbought" : rsi[rsi.length - 1]! < 30 ? "oversold" : "neutral") : "n/a" },
    bollinger: {
      upper: round(bbMid + 2 * bbSd, 2), middle: round(bbMid, 2), lower: round(bbMid - 2 * bbSd, 2),
      position: c[last] > bbMid + 2 * bbSd ? "above_upper" : c[last] < bbMid - 2 * bbSd ? "below_lower" : "within",
    },
    recent: rows.slice(-10).map((r) => ({ date: r.date, close: r.close, rsi: r.rsi })),
  };
}

export async function backtest(ticker?: string, fast = 20, slow = 50, initial = 10000): Promise<DataRecord> {
  const rows = tickerRows(ticker);
  const c = closes(rows);
  if (c.length < slow + 5) return { ticker: ticker || "ALL", total: rows.length, note: "insufficient data" };
  const fastS = smaSeries(c, fast), slowS = smaSeries(c, slow);
  let cash = initial, shares = 0, position = 0, entryPrice = 0;
  const equitySeries: number[] = [];
  const dailyReturnsSeries: number[] = [];
  const trades: DataRecord[] = [];
  let prevEquity = initial;
  for (let i = slow - 1; i < c.length; i++) {
    const price = c[i];
    const f = fastS[i], s = slowS[i];
    if (Number.isNaN(f) || Number.isNaN(s)) continue;
    const signal = f > s ? 1 : 0;
    if (signal !== position) {
      if (signal === 1) {
        shares = cash / price; cash = 0; entryPrice = price; position = 1;
        trades.push({ type: "buy", date: rows[i]?.date, price: round(price, 2), shares: round(shares, 4) });
      } else {
        const ret = entryPrice ? (price / entryPrice - 1) * 100 : 0;
        cash = shares * price;
        trades.push({ type: "sell", date: rows[i]?.date, price: round(price, 2), shares: round(shares, 4), returnPct: round(ret, 2) });
        shares = 0; position = 0;
      }
    }
    const eq = cash + shares * price;
    dailyReturnsSeries.push(eq / (prevEquity || 1) - 1);
    prevEquity = eq;
    equitySeries.push(eq);
  }
  const finalPrice = c[c.length - 1];
  if (position === 1) { cash = shares * finalPrice; shares = 0; }
  const finalEquity = cash;
  const buyHold = (finalPrice / c[slow - 1] - 1) * 100;
  const totalReturn = (finalEquity / initial - 1) * 100;
  const wins = trades.filter((t) => t.type === "sell" && (t.returnPct ?? 0) > 0).length;
  const sells = trades.filter((t) => t.type === "sell").length;
  const annRet = Math.pow(Math.max(finalEquity / initial, 1e-9), 252 / Math.max(c.length, 1)) - 1;
  return {
    ticker: ticker || "ALL",
    strategy: `SMA(${fast})/SMA(${slow}) crossover`,
    initialCapital: initial,
    finalEquity: round(finalEquity, 2),
    totalReturnPct: round(totalReturn, 2),
    buyHoldReturnPct: round(buyHold, 2),
    annualizedReturnPct: round(annRet * 100, 2),
    numberOfTrades: trades.length,
    winningTrades: wins,
    winRatePct: sells ? round((wins / sells) * 100, 2) : 0,
    maxDrawdownPct: round(maxDrawdown(dailyReturnsSeries) * 100, 2),
    sharpeRatio: round(mean(dailyReturnsSeries) / (stddev(dailyReturnsSeries) || 1) * Math.sqrt(252), 2),
    trades,
  };
}

export async function riskMetrics(ticker?: string, riskFreeRate = 0.0): Promise<DataRecord> {
  const rows = tickerRows(ticker);
  const r = dailyReturns(rows);
  if (r.length < 2) return { ticker: ticker || "ALL", total: rows.length, note: "insufficient data" };
  const ann = Math.sqrt(252);
  const vol = stddev(r) * ann;
  const annRet = mean(r) * 252;
  const sharpe = vol ? (annRet - riskFreeRate) / vol : 0;
  const downside = r.filter((v) => v < 0);
  const downsideDev = Math.sqrt(downside.reduce((s, v) => s + v ** 2, 0) / Math.max(downside.length, 1)) * ann;
  const sortino = downsideDev ? (annRet - riskFreeRate) / downsideDev : 0;
  const sorted = [...r].sort((a, b) => a - b);
  const var95 = percentile(sorted, 5), var99 = percentile(sorted, 1);
  const cvar95 = mean(sorted.filter((v) => v <= var95));
  const maxDD = maxDrawdown(r);
  return {
    ticker: ticker || "ALL",
    records: rows.length,
    annualizedReturnPct: round(annRet * 100, 3),
    annualizedVolPct: round(vol * 100, 3),
    sharpeRatio: round(sharpe, 3),
    sortinoRatio: round(sortino, 3),
    maxDrawdownPct: round(maxDD * 100, 3),
    valueAtRisk95Pct: round(var95 * 100, 3),
    valueAtRisk99Pct: round(var99 * 100, 3),
    conditionalVaR95Pct: round(cvar95 * 100, 3),
    riskFreeRateUsed: riskFreeRate,
  };
}

/* ------------------------- processItem dispatcher ------------------------- */

export async function processItem(input: string, params: any = {}): Promise<any> {
  const action = (params.action || "query") as string;
  const timestamp = new Date().toISOString();
  try {
    switch (action) {
      case "query":
        return { status: "completed", input, result: await query(params.filters || {}, params.limit || 25, params.offset || 0), timestamp };
      case "stats":
        return { status: "completed", input, result: await stats(params.fields), timestamp };
      case "volatility":
        return { status: "completed", input, result: await volatilityAnalysis(params.ticker, params.window), timestamp };
      case "trend":
        return { status: "completed", input, result: await trendDetection(params.ticker), timestamp };
      case "correlation":
        return { status: "completed", input, result: await correlationMatrix(params.tickers), timestamp };
      case "indicators":
        return { status: "completed", input, result: await technicalIndicators(params.ticker), timestamp };
      case "backtest":
        return { status: "completed", input, result: await backtest(params.ticker, params.fast, params.slow, params.initial), timestamp };
      case "risk":
        return { status: "completed", input, result: await riskMetrics(params.ticker, params.riskFreeRate), timestamp };
      default:
        return { status: "error", input, error: `Unknown action: ${action}`, timestamp };
    }
  } catch (e) {
    return { status: "error", input, error: String(e), timestamp };
  }
}

// ============================================================================
// MARKET ANALYTICS ENGINE
// Real analytics: volatility, trends, correlations, indicators, backtesting,
// and risk metrics computed from the OHLCV dataset.
// ============================================================================

function rowsByTicker(ticker?: string): Record[] {
  const rows = load();
  return ticker ? rows.filter((r) => String(r.ticker) === ticker) : rows;
}

function toReturns(rows: Record[], key = "close"): number[] {
  const vals: number[] = [];
  for (let i = 1; i < rows.length; i++) {
    const prev = Number(rows[i - 1][key]);
    const cur = Number(rows[i][key]);
    if (prev > 0 && isFinite(prev) && isFinite(cur)) vals.push(cur / prev - 1);
  }
  return vals;
}

function annualize(sd: number, periodsPerYear = 252): number {
  return sd * Math.sqrt(periodsPerYear);
}

function linearSlope(vals: number[]): number {
  const n = vals.length;
  if (n < 2) return 0;
  const xs = Array.from({ length: n }, (_, i) => i);
  const mx = mean(xs);
  const my = mean(vals);
  const num = xs.reduce((s, x, i) => s + (x - mx) * (vals[i] - my), 0);
  const den = xs.reduce((s, x) => s + (x - mx) ** 2, 0);
  return den ? num / den : 0;
}

function maxDrawdown(equity: number[]): { max: number; from: number; to: number } {
  let peak = -Infinity;
  let mdd = 0;
  let peakIdx = 0;
  let from = 0;
  let to = 0;
  equity.forEach((v, i) => {
    if (v > peak) {
      peak = v;
      peakIdx = i;
    }
    const dd = peak > 0 ? (peak - v) / peak : 0;
    if (dd > mdd) {
      mdd = dd;
      from = peakIdx;
      to = i;
    }
  });
  return { max: mdd, from, to };
}

export async function volatilityAnalysis(ticker?: string): Promise<Record> {
  const grouped: Record<string, Record[]> = {};
  for (const r of rowsByTicker(ticker)) {
    const t = String(r.ticker);
    (grouped[t] = grouped[t] || []).push(r);
  }
  const result: Record[] = [];
  for (const [t, rows] of Object.entries(grouped)) {
    rows.sort((a, b) => String(a.date).localeCompare(String(b.date)));
    const rets = toReturns(rows);
    const sd = stddev(rets);
    const annVol = annualize(sd);
    const rolling: { date: string; vol: number }[] = [];
    for (let i = 19; i < rets.length; i++) {
      const window = rets.slice(i - 19, i + 1);
      rolling.push({ date: String(rows[i].date), vol: Math.round(annualize(stddev(window)) * 10000) / 100 });
    }
    const volRegime = annVol < 0.15 ? "low" : annVol < 0.3 ? "moderate" : "high";
    result.push({
      ticker: t,
      sector: rows[0]?.sector ?? null,
      annualizedVolatilityPct: Math.round(annVol * 10000) / 100,
      dailyStddevPct: Math.round(sd * 10000) / 100,
      volRegime,
      maxDailyMovePct: Math.round(Math.max(...rets.map((v) => Math.abs(v)), 0) * 10000) / 100,
      rollingVol20d: rolling,
      upDays: rets.filter((v) => v > 0).length,
      downDays: rets.filter((v) => v < 0).length,
    });
  }
  return { method: "annualized_stddev", window: 20, tickers: result };
}

export async function trendDetection(ticker?: string): Promise<Record> {
  const grouped: Record<string, Record[]> = {};
  for (const r of rowsByTicker(ticker)) {
    const t = String(r.ticker);
    (grouped[t] = grouped[t] || []).push(r);
  }
  const result: Record[] = [];
  for (const [t, rows] of Object.entries(grouped)) {
    rows.sort((a, b) => String(a.date).localeCompare(String(b.date)));
    const closes = rows.map((r) => Number(r.close));
    const slope = linearSlope(closes);
    const n = closes.length;
    const pctChange = n > 1 && closes[0] > 0 ? ((closes[n - 1] - closes[0]) / closes[0]) * 100 : 0;
    const last = closes[n - 1];
    const sma20 = rows[n - 1]?.sma_20;
    const sma50 = rows[n - 1]?.sma_50;
    const goldenCross = typeof sma20 === "number" && typeof sma50 === "number" && sma20 > sma50;
    const aboveSma20 = typeof sma20 === "number" && last > sma20;
    const aboveSma50 = typeof sma50 === "number" && last > sma50;
    const momentum10 = n > 11 ? ((closes[n - 1] - closes[n - 11]) / closes[n - 11]) * 100 : 0;
    const direction =
      slope > 0.1 || momentum10 > 3 ? "uptrend" : slope < -0.1 || momentum10 < -3 ? "downtrend" : "sideways";
    result.push({
      ticker: t,
      direction,
      slopePerDay: Math.round(slope * 10000) / 10000,
      totalReturnPct: Math.round(pctChange * 100) / 100,
      momentum10dPct: Math.round(momentum10 * 100) / 100,
      goldenCross,
      aboveSma20,
      aboveSma50,
    });
  }
  return { method: "linear_regression_plus_momentum", tickers: result };
}

export async function correlationMatrix(tickers?: string[]): Promise<Record> {
  const grouped: Record<string, Record[]> = {};
  for (const r of load()) {
    const t = String(r.ticker);
    if (tickers && !tickers.includes(t)) continue;
    (grouped[t] = grouped[t] || []).push(r);
  }
  for (const rows of Object.values(grouped)) rows.sort((a, b) => String(a.date).localeCompare(String(b.date)));
  const names = Object.keys(grouped);
  const returns: Record<string, number[]> = {};
  for (const t of names) returns[t] = toReturns(grouped[t]);
  const matrix: Record<string, Record<string, number>> = {};
  for (const a of names) {
    matrix[a] = {};
    for (const b of names) {
      if (a === b) {
        matrix[a][b] = 1;
        continue;
      }
      const n = Math.min(returns[a].length, returns[b].length);
      const pairs: [number, number][] = [];
      for (let i = 0; i < n; i++) pairs.push([returns[a][i], returns[b][i]]);
      matrix[a][b] = Math.round(pearsonCorr(pairs) * 10000) / 10000;
    }
  }
  const avgCorr: Record<string, number> = {};
  for (const a of names) {
    const vals = names.filter((b) => b !== a).map((b) => matrix[a][b]);
    avgCorr[a] = Math.round((vals.reduce((s, v) => s + v, 0) / Math.max(vals.length, 1)) * 10000) / 10000;
  }
  return { method: "pearson_daily_returns", tickers: names, matrix, averageCorrelation: avgCorr };
}

export async function technicalIndicators(ticker: string, period = 14): Promise<Record> {
  const rows = rowsByTicker(ticker).sort((a, b) => String(a.date).localeCompare(String(b.date)));
  if (!rows.length) return { ticker, error: "no data" };
  const closes = rows.map((r) => Number(r.close));
  const highs = rows.map((r) => Number(r.high));
  const lows = rows.map((r) => Number(r.low));
  const ema = (vals: number[], p: number): number[] => {
    const k = 2 / (p + 1);
    const out: number[] = [];
    let prev = vals[0];
    vals.forEach((v, i) => {
      prev = i === 0 ? v : v * k + prev * (1 - k);
      out.push(prev);
    });
    return out;
  };
  const sma = (vals: number[], p: number): number[] => {
    const out: number[] = [];
    for (let i = 0; i < vals.length; i++) {
      if (i < p - 1) {
        out.push(NaN);
        continue;
      }
      const win = vals.slice(i - p + 1, i + 1);
      out.push(win.reduce((s, v) => s + v, 0) / p);
    }
    return out;
  };
  const rsiVals: number[] = [];
  let gain = 0;
  let loss = 0;
  closes.forEach((v, i) => {
    if (i === 0) {
      rsiVals.push(NaN);
      return;
    }
    const diff = v - closes[i - 1];
    gain += Math.max(diff, 0);
    loss += Math.max(-diff, 0);
    if (i < period) {
      rsiVals.push(NaN);
      return;
    }
    if (i === period) {
      gain /= period;
      loss /= period;
    } else {
      gain = (gain * (period - 1) + Math.max(diff, 0)) / period;
      loss = (loss * (period - 1) + Math.max(-diff, 0)) / period;
    }
    rsiVals.push(loss === 0 ? 100 : 100 - 100 / (1 + gain / loss));
  });
  const ema12 = ema(closes, 12);
  const ema26 = ema(closes, 26);
  const macd = closes.map((_, i) => ema12[i] - ema26[i]);
  const signal = ema(macd, 9);
  const last = closes.length - 1;
  const sma20 = sma(closes, 20);
  const sma20Arr = sma20[last];
  const sd20 = Math.sqrt(
    closes.slice(last - 19, last + 1).reduce((s, v) => s + (v - sma20Arr) ** 2, 0) / 20
  );
  return {
    ticker,
    lastDate: rows[last].date,
    close: closes[last],
    rsi: Math.round((rsiVals[last] || 0) * 100) / 100,
    rsiSignal: rsiVals[last] > 70 ? "overbought" : rsiVals[last] < 30 ? "oversold" : "neutral",
    macd: Math.round(macd[last] * 100) / 100,
    macdSignal: Math.round(signal[last] * 100) / 100,
    macdHistogram: Math.round((macd[last] - signal[last]) * 100) / 100,
    macdCrossover: macd[last] > signal[last] ? "bullish" : "bearish",
    ema12: Math.round(ema12[last] * 100) / 100,
    ema26: Math.round(ema26[last] * 100) / 100,
    bollingerUpper: Math.round((sma20Arr + 2 * sd20) * 100) / 100,
    bollingerLower: Math.round((sma20Arr - 2 * sd20) * 100) / 100,
    bollingerMid: Math.round(sma20Arr * 100) / 100,
  };
}

export async function backtestStrategy(ticker: string, fast = 20, slow = 50): Promise<Record> {
  const rows = rowsByTicker(ticker).sort((a, b) => String(a.date).localeCompare(String(b.date)));
  if (rows.length < slow) return { ticker, error: "insufficient data" };
  const closes = rows.map((r) => Number(r.close));
  const sma = (vals: number[], p: number): (number | null)[] => {
    const out: (number | null)[] = [];
    for (let i = 0; i < vals.length; i++) {
      if (i < p - 1) {
        out.push(null);
        continue;
      }
      out.push(vals.slice(i - p + 1, i + 1).reduce((s, v) => s + v, 0) / p);
    }
    return out;
  };
  const fastSma = sma(closes, fast);
  const slowSma = sma(closes, slow);
  let position = 0;
  let equity = 1;
  const equityCurve: number[] = [1];
  let trades = 0;
  let wins = 0;
  let buyPrice = 0;
  const tradeLog: Record[] = [];
  for (let i = 0; i < closes.length; i++) {
    const f = fastSma[i];
    const s = slowSma[i];
    const ret = i > 0 ? closes[i] / closes[i - 1] - 1 : 0;
    if (position > 0 && f !== null && s !== null && f < s) {
      const pnl = (closes[i] - buyPrice) / buyPrice;
      tradeLog.push({ date: rows[i].date, action: "sell", price: closes[i], pnlPct: Math.round(pnl * 10000) / 100 });
      if (pnl > 0) wins++;
      trades++;
      position = 0;
    } else if (position === 0 && f !== null && s !== null && f > s) {
      buyPrice = closes[i];
      position = 1;
      tradeLog.push({ date: rows[i].date, action: "buy", price: closes[i] });
    }
    equity *= 1 + ret * position;
    equityCurve.push(equity);
  }
  const dd = maxDrawdown(equityCurve);
  const annual = closes.length / 252;
  const totalReturn = (equity - 1) * 100;
  const cagr = annual > 0 ? (Math.pow(equity, 1 / annual) - 1) * 100 : 0;
  return {
    ticker,
    strategy: `sma_${fast}_${slow}_crossover`,
    trades,
    winRatePct: trades ? Math.round((wins / trades) * 10000) / 100 : 0,
    totalReturnPct: Math.round(totalReturn * 100) / 100,
    cagrPct: Math.round(cagr * 100) / 100,
    maxDrawdownPct: Math.round(dd.max * 10000) / 100,
    finalEquity: Math.round(equity * 10000) / 10000,
    buyAndHoldReturnPct:
      Math.round((closes[closes.length - 1] / closes[0] - 1) * 10000) / 100,
    tradeLog,
  };
}

export async function riskMetrics(ticker: string, riskFreeRate = 0.02): Promise<Record> {
  const rows = rowsByTicker(ticker).sort((a, b) => String(a.date).localeCompare(String(b.date)));
  if (rows.length < 30) return { ticker, error: "insufficient data" };
  const rets = toReturns(rows);
  const m = mean(rets);
  const sd = stddev(rets);
  const sharpe = sd > 0 ? (m - riskFreeRate / 252) / sd : 0;
  const downside = rets.filter((v) => v < 0);
  const downsideSd = stddev(downside);
  const sortino = downsideSd > 0 ? (m - riskFreeRate / 252) / downsideSd : 0;
  const sorted = [...rets].sort((a, b) => a - b);
  const var95 = sorted[Math.floor(sorted.length * 0.05)];
  const cvar95 = mean(sorted.slice(0, Math.floor(sorted.length * 0.05)));
  const equity: number[] = [];
  let e = 1;
  for (const r of rets) {
    e *= 1 + r;
    equity.push(e);
  }
  const dd = maxDrawdown(equity);
  return {
    ticker,
    dailyMeanReturnPct: Math.round(m * 10000) / 100,
    annualizedReturnPct: Math.round(m * 252 * 10000) / 100,
    dailyVolPct: Math.round(sd * 10000) / 100,
    annualizedVolPct: Math.round(sd * Math.sqrt(252) * 10000) / 100,
    sharpeRatio: Math.round(sharpe * 10000) / 10000,
    sortinoRatio: Math.round(sortino * 10000) / 10000,
    valueAtRisk95Pct: Math.round(var95 * 10000) / 100,
    conditionalVaR95Pct: Math.round(cvar95 * 10000) / 100,
    maxDrawdownPct: Math.round(dd.max * 10000) / 100,
  };
}

export async function sectorPerformance(): Promise<Record> {
  const grouped: Record<string, Record[]> = {};
  for (const r of load()) {
    const s = String(r.sector);
    (grouped[s] = grouped[s] || []).push(r);
  }
  const sectors: Record[] = [];
  for (const [sector, rows] of Object.entries(grouped)) {
    const byTicker: Record<string, Record[]> = {};
    for (const r of rows) (byTicker[String(r.ticker)] = byTicker[String(r.ticker)] || []).push(r);
    const rets: number[] = [];
    for (const t of Object.keys(byTicker)) {
      const tRows = byTicker[t].sort((a, b) => String(a.date).localeCompare(String(b.date)));
      rets.push(...toReturns(tRows));
    }
    const closes = rows.map((r) => Number(r.close));
    sectors.push({
      sector,
      tickers: Object.keys(byTicker).length,
      avgDailyReturnPct: Math.round(mean(rets) * 10000) / 100,
      avgVolPct: Math.round(stddev(rets) * 10000) / 100,
      totalReturnPct: closes.length > 1 ? Math.round((closes[closes.length - 1] / closes[0] - 1) * 10000) / 100 : 0,
    });
  }
  sectors.sort((a, b) => b.totalReturnPct - a.totalReturnPct);
  return { method: "sector_aggregation", sectors };
}

export interface ProcessResult {
  result: string;
  status: string;
  timestamp: string;
}

export async function processItem(input: string): Promise<ProcessResult> {
  return {
    result: `processed: ${input}`,
    status: "completed",
    timestamp: new Date().toISOString(),
  };
}

