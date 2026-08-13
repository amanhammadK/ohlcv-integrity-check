import json, random, os, math
from pathlib import Path
from datetime import datetime, timedelta

HERE = Path(__file__).parent
DATA_DIR = HERE.parent / "data"

def gen_stock(n=2000):
    random.seed(42)
    tickers = {
        "AAPL": {"price": 185, "vol": 0.018, "pe": 30, "cap": 2.9e12, "sector": "Tech"},
        "GOOGL": {"price": 140, "vol": 0.020, "pe": 25, "cap": 1.8e12, "sector": "Tech"},
        "MSFT": {"price": 380, "vol": 0.016, "pe": 35, "cap": 2.8e12, "sector": "Tech"},
        "AMZN": {"price": 155, "vol": 0.022, "pe": 60, "cap": 1.6e12, "sector": "Consumer"},
        "TSLA": {"price": 250, "vol": 0.035, "pe": 50, "cap": 0.8e12, "sector": "Auto"},
        "META": {"price": 350, "vol": 0.025, "pe": 28, "cap": 0.9e12, "sector": "Tech"},
        "NVDA": {"price": 480, "vol": 0.030, "pe": 65, "cap": 1.2e12, "sector": "Tech"},
        "JPM": {"price": 170, "vol": 0.015, "pe": 12, "cap": 0.5e12, "sector": "Finance"},
        "V": {"price": 260, "vol": 0.012, "pe": 30, "cap": 0.5e12, "sector": "Finance"},
        "WMT": {"price": 165, "vol": 0.010, "pe": 25, "cap": 0.4e12, "sector": "Consumer"},
    }
    market_trend = 0.0003
    sector_correlations = {"Tech": 0.7, "Finance": 0.4, "Consumer": 0.3, "Auto": 0.2}
    out = []
    base_time = datetime(2024, 1, 2)
    market_returns = {}
    for day in range(500):
        dt = base_time + timedelta(days=day)
        if dt.weekday() >= 5:
            continue
        month = dt.month
        seasonal = 0.0002 * math.sin(2 * math.pi * (month - 1) / 12)
        day_effect = 0.0
        if dt.weekday() == 0:
            day_effect = -0.001
        elif dt.weekday() == 4:
            day_effect = 0.001
        month_end = dt.day >= 28
        if month_end:
            day_effect += 0.0005
        market_return = random.gauss(market_trend + seasonal + day_effect, 0.012)
        market_returns[day] = market_return
    for ticker, info in tickers.items():
        price = info["price"]
        vol = info["vol"]
        sma_20_prices = []
        sma_50_prices = []
        rsi_gains = []
        rsi_losses = []
        prev_close = price
        for day_idx, day in enumerate(sorted(market_returns.keys())):
            dt = base_time + timedelta(days=day)
            sector_corr = sector_correlations.get(info["sector"], 0.3)
            market_ret = market_returns[day]
            idiosyncratic = random.gauss(0, vol * (1 - sector_corr))
            correlated = market_ret * sector_corr
            daily_return = correlated + idiosyncratic
            momentum = 0.0
            if day_idx > 5:
                recent = [market_returns.get(day - j, 0) for j in range(1, 6)]
                momentum = sum(recent) / len(recent) * 0.1
            daily_return += momentum
            price *= (1 + daily_return)
            price = max(price, 1.0)
            intra_vol = abs(random.gauss(0, 0.008))
            open_price = round(prev_close * (1 + random.gauss(0, 0.005)), 2)
            high = round(max(open_price, price) * (1 + intra_vol), 2)
            low = round(min(open_price, price) * (1 - intra_vol), 2)
            close = round(price, 2)
            avg_volume = info["cap"] * 0.0001
            volume_base = random.lognormvariate(math.log(avg_volume), 0.5)
            volume_mult = 1.0
            if abs(daily_return) > 0.02:
                volume_mult = 1.5 + abs(daily_return) * 20
            if dt.weekday() == 0:
                volume_mult *= 1.1
            volume = int(volume_base * volume_mult)
            sma_20_prices.append(close)
            if len(sma_20_prices) > 20:
                sma_20_prices.pop(0)
            sma_50_prices.append(close)
            if len(sma_50_prices) > 50:
                sma_50_prices.pop(0)
            sma_20 = round(sum(sma_20_prices) / len(sma_20_prices), 2) if sma_20_prices else close
            sma_50 = round(sum(sma_50_prices) / len(sma_50_prices), 2) if sma_50_prices else close
            gain = max(0, close - prev_close)
            loss = max(0, prev_close - close)
            rsi_gains.append(gain)
            rsi_losses.append(loss)
            if len(rsi_gains) > 14:
                rsi_gains.pop(0)
                rsi_losses.pop(0)
            avg_gain = sum(rsi_gains) / len(rsi_gains) if rsi_gains else 0
            avg_loss = sum(rsi_losses) / len(rsi_losses) if rsi_losses else 0.001
            rs = avg_gain / avg_loss
            rsi = round(100 - (100 / (1 + rs)), 2)
            prev_close = close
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
                "pe_ratio": round(info["pe"] * (1 + random.gauss(0, 0.05)), 2),
                "market_cap": round(close * random.uniform(info["cap"] / price * 0.9, info["cap"] / price * 1.1), 0),
                "daily_return": round(daily_return * 100, 4),
                "volatility_20d": round(vol * 100, 2),
                "sector": info["sector"],
                "is_52w_high": close >= high * 0.98,
                "is_52w_low": close <= low * 1.02,
                "above_sma_20": close > sma_20,
                "above_sma_50": close > sma_50,
                "volume_ratio": round(volume / max(avg_volume, 1), 2),
                "day_of_week": dt.strftime("%A"),
                "month": dt.month,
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
