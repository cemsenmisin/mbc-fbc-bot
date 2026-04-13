import csv
from pathlib import Path

LOG_DIR = Path("logs")
EXIT_FILE = LOG_DIR / "exits.csv"

START_BALANCE = 10000.0

def load_csv(path):
    if not path.exists():
        return []
    with path.open() as f:
        return list(csv.DictReader(f))

exits = load_csv(EXIT_FILE)

print("\n==============================")
print("MBC-FBC ACCOUNT REPORT")
print("==============================\n")

if not exits:
    print("No exits found yet.")
    print("\n==============================\n")
    exit()

balance = START_BALANCE
high = START_BALANCE
max_dd = 0
wins = 0

for row in exits:
    pnl = float(row["pnl_pct_raw"])

    if pnl > 0:
        wins += 1

    balance = balance * (1 + pnl / 100)

    if balance > high:
        high = balance

    dd = (balance - high) / high * 100
    if dd < max_dd:
        max_dd = dd

net = (balance / START_BALANCE - 1) * 100
winrate = wins / len(exits) * 100

print(f"Start Balance: ${START_BALANCE}")
print(f"End Balance:   ${round(balance,2)}")
print(f"Return:        {round(net,2)}%")
print(f"Trades:        {len(exits)}")
print(f"Win Rate:      {round(winrate,2)}%")
print(f"Max DD:        {round(max_dd,2)}%")

print("\n==============================\n")