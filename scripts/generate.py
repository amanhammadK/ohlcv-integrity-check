import json, random, os, math
from pathlib import Path

HERE = Path(__file__).parent
DATA_DIR = HERE.parent / "data"

        random.seed(7); out=[]; price=150.0
        for i in range(n):
            date=f"2024-{(i//30)+1:02d}-{(i%28)+1:02d}"; o=price
            c=round(o*(1+random.uniform(-0.03,0.03)),2); h=round(max(o,c)*(1+random.uniform(0,0.02)),2)
            l=round(min(o,c)*(1-random.uniform(0,0.02)),2); v=random.randint(1000000,10000000)
            out.append({"symbol":"AAPL","date":date,"open":o,"high":h,"low":l,"close":c,"volume":v}); price=c
        return out

import json, random, os, math
from pathlib import Path

HERE = Path(__file__).parent
DATA_DIR = HERE.parent / "data"

GENERATORS = {"stock-prices-dataset": gen_stock}

def main():
    name = "stock-prices-dataset"
    func = GENERATORS[name]
    data = func()
    DATA_DIR.mkdir(exist_ok=True)
    out = DATA_DIR / "dataset.json"
    out.write_text(json.dumps(data, indent=2) + "\n")
    print(f"Wrote {len(data)} records to {out}")

if __name__ == "__main__":
    main()
