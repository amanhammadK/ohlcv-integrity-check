# stock-prices-dataset

1,440 realistic OHLCV stock data points with proper price relationships

## Quick Start

```bash
npm install && python scripts/generate.py
cp .env.example .env
# Edit .env with your credentials
npm run dev
```


## Tools

- **query** — Query stock data by ticker, date range, or price
- **stats** — Get price statistics and volatility metrics

## Docker

```bash
docker build -t stock-prices-dataset .
docker run -p 8080:8080 --env-file .env stock-prices-dataset
```

## Health Check

```bash
curl http://localhost:8080/health
```

## API

Connect via MCP protocol:
- **SSE endpoint:** `http://localhost:8080/sse`
- **Message endpoint:** `http://localhost:8080/message`

## License

MIT
