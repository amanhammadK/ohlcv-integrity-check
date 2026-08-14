import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import {
  ListToolsRequestSchema, CallToolRequestSchema,
  type ListToolsResult, type CallToolResult,
} from "@modelcontextprotocol/sdk/types.js";
import {
  query, getRecord, stats,
  volatilityAnalysis, trendDetection, correlationMatrix,
  technicalIndicators, backtest, riskMetrics, processItem,
} from "./core.js";

export const server = new Server(
  { name: "stock-prices-dataset", version: "2.0.0" },
  { capabilities: { tools: {} } }
);

const text = (r: any): CallToolResult => ({ content: [{ type: "text", text: JSON.stringify(r, null, 2) }] });
const call = async (fn: () => Promise<any>): Promise<CallToolResult> => text(await fn());

server.setRequestHandler(ListToolsRequestSchema, async (): Promise<ListToolsResult> => ({
  tools: [
    {
      name: "query_dataset",
      description: "Filter Daily OHLCV bars for a traded symbol by field equality and paginate",
      inputSchema: {
        type: "object",
        properties: {
          filters: { type: "object", description: "Field equality filters, e.g. { ticker: \"AAPL\" }" },
          limit: { type: "number", default: 25 },
          offset: { type: "number", default: 0 },
        },
      },
    },
    {
      name: "get_record",
      description: "Fetch a single record by id field",
      inputSchema: {
        type: "object",
        properties: {
          idValue: { type: "string" },
          idField: { type: "string", default: "id" },
        },
        required: ["idValue"],
      },
    },
    {
      name: "get_stats",
      description: "Summary statistics (min/max/mean) for numeric fields",
      inputSchema: { type: "object", properties: { fields: { type: "array", items: { type: "string" } } } },
    },
    {
      name: "analyze_volatility",
      description: "Volatility analysis: realized + annualized volatility, ATR(14), volatility regime, rolling volatility series",
      inputSchema: {
        type: "object",
        properties: {
          ticker: { type: "string", description: "Symbol like AAPL. Omit for all." },
          window: { type: "number", default: 20, description: "Rolling window in trading days" },
        },
      },
    },
    {
      name: "analyze_trend",
      description: "Trend detection via linear regression, momentum returns, SMA crossovers (golden/death cross)",
      inputSchema: {
        type: "object",
        properties: { ticker: { type: "string" } },
      },
    },
    {
      name: "correlation_matrix",
      description: "Pearson correlation matrix of daily returns across tickers",
      inputSchema: {
        type: "object",
        properties: { tickers: { type: "array", items: { type: "string" }, description: "Optional subset of tickers" } },
      },
    },
    {
      name: "technical_indicators",
      description: "RSI, MACD, SMA(20/50), and Bollinger Bands for a symbol",
      inputSchema: {
        type: "object",
        properties: { ticker: { type: "string" } },
      },
    },
    {
      name: "backtest_strategy",
      description: "Backtest a moving-average crossover strategy: returns, win rate, drawdown, Sharpe",
      inputSchema: {
        type: "object",
        properties: {
          ticker: { type: "string" },
          fast: { type: "number", default: 20 },
          slow: { type: "number", default: 50 },
          initial: { type: "number", default: 10000 },
        },
      },
    },
    {
      name: "risk_metrics",
      description: "Sharpe, Sortino, max drawdown, historical Value-at-Risk (95/99) and CVaR",
      inputSchema: {
        type: "object",
        properties: {
          ticker: { type: "string" },
          riskFreeRate: { type: "number", default: 0, description: "Annual risk-free rate, e.g. 0.04" },
        },
      },
    },
    {
      name: "process_item",
      description: "Generic dispatcher: pass params.action = volatility|trend|correlation|indicators|backtest|risk|query|stats",
      inputSchema: {
        type: "object",
        properties: {
          input: { type: "string" },
          params: { type: "object", description: "action + function arguments" },
        },
      },
    },
  ],
}));

server.setRequestHandler(CallToolRequestSchema, async (request): Promise<CallToolResult> => {
  const { name, arguments: args } = request.params;
  switch (name) {
    case "query_dataset":
      return call(() => query((args?.filters as any) || {}, (args?.limit as number) || 25, (args?.offset as number) || 0));
    case "get_record":
      return call(() => getRecord(args?.idValue as string, (args?.idField as string) || "id"));
    case "get_stats":
      return call(() => stats(args?.fields as string[]));
    case "analyze_volatility":
      return call(() => volatilityAnalysis(args?.ticker as string, args?.window as number));
    case "analyze_trend":
      return call(() => trendDetection(args?.ticker as string));
    case "correlation_matrix":
      return call(() => correlationMatrix(args?.tickers as string[]));
    case "technical_indicators":
      return call(() => technicalIndicators(args?.ticker as string));
    case "backtest_strategy":
      return call(() => backtest(args?.ticker as string, args?.fast as number, args?.slow as number, args?.initial as number));
    case "risk_metrics":
      return call(() => riskMetrics(args?.ticker as string, args?.riskFreeRate as number));
    case "process_item":
      return call(() => processItem((args?.input as string) || "", (args?.params as any) || {}));
    default:
      throw new Error("Unknown tool");
  }
});
