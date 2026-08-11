import json, random, os, math
from pathlib import Path
from datetime import datetime, timedelta

HERE = Path(__file__).parent
DATA_DIR = HERE.parent / "data"

def gen_stock(n=2000):
    random.seed(42)
    tickers = ["AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "META", "NVDA", "JPM", "V", "WMT"]
    out = []
    base_time = datetime(2024, 1, 2)
    for ticker in tickers:
        price = random.uniform(50, 500)
        vol_base = random.uniform(0.01, 0.04)
        for day in range(n // len(tickers)):
            dt = base_time + timedelta(days=day)
            if dt.weekday() >= 5:
                continue
            daily_return = random.gauss(0.0005, vol_base)
            price *= (1 + daily_return)
            open_price = round(price * (1 + random.gauss(0, 0.005)), 2)
            high = round(max(open_price, price) * (1 + abs(random.gauss(0, 0.01))), 2)
            low = round(min(open_price, price) * (1 - abs(random.gauss(0, 0.01))), 2)
            close = round(price, 2)
            volume = int(random.lognormvariate(15, 1))
            sma_20 = round(price * (1 + random.gauss(0, 0.02)), 2)
            sma_50 = round(price * (1 + random.gauss(0, 0.04)), 2)
            rsi = round(random.uniform(25, 75), 2)
            out.append({
                "id": f"{ticker}_{dt.strftime('%Y%m%d')}",
                "ticker": ticker,
                "date": dt.strftime("%Y-%m-%d"),
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
                "adjusted_close": close,
                "sma_20": sma_20,
                "sma_50": sma_50,
                "rsi": rsi,
                "pe_ratio": round(random.uniform(10, 45), 2),
                "market_cap": round(price * random.uniform(1e9, 3e12), 0),
            })
    return out[:n]

def main():
    data = gen_stock()
    DATA_DIR.mkdir(exist_ok=True)
    out = DATA_DIR / "dataset.json"
    out.write_text(json.dumps(data, indent=2) + "\n")
    print(f"Generated {len(data)} stock price records")
    print(f"Saved to {out}")

if __name__ == "__main__":
    main()
