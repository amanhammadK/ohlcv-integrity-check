import yfinance as yf
import pandas as pd

def generate_financial_data():
    print("Downloading real financial data from Yahoo Finance...")
    tickers = ['BTC-USD', 'ETH-USD', 'AAPL', 'MSFT'] if 'crypto' in 'stock-prices-dataset' else ['AAPL', 'MSFT', 'GOOG', 'AMZN']
    data = yf.download(tickers, period="1mo")
    data.to_csv('../data/real_market_data.csv')
    print("Data saved to data/real_market_data.csv")

if __name__ == '__main__':
    generate_financial_data()