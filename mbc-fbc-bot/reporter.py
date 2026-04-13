import csv
from pathlib import Path
from collections import defaultdict

LOG_DIR = Path("logs")
ENTRY_FILE = LOG_DIR / "entries.csv"
EXIT_FILE = LOG_DIR / "exits.csv"
EVENT_FILE = LOG_DIR / "events.csv"


def load_csv(path):
    if not path.exists():
        return []
    with path.open() as f:
        return list(csv.DictReader(f))


entries = load_csv(ENTRY_FILE)
exits = load_csv(EXIT_FILE)
events = load_csv(EVENT_FILE)

print("\n==============================")
print("MBC-FBC PERFORMANCE REPORT")
print("==============================\n")

# -----------------------------------
# BASIC STATS
# -----------------------------------
print("TOTAL ENTRIES:", len(entries))
print("TOTAL EXITS:", len(exits))
print("OPEN POSITIONS (approx):", len(entries) - len(exits))

# -----------------------------------
# ASSET STATS
# -----------------------------------
asset_trades = defaultdict(int)
asset_pnl = defaultdict(list)

for e in entries:
    asset_trades[e["symbol"]] += 1

for e in exits:
    if e["pnl_pct_raw"] != "":
        asset_pnl[e["symbol"]].append(float(e["pnl_pct_raw"]))

print("\n--- ASSET STATS ---")

for asset in asset_trades:
    trades = asset_trades[asset]
    pnl_list = asset_pnl.get(asset, [])

    avg_pnl = sum(pnl_list) / len(pnl_list) if pnl_list else 0
    win_rate = (
        len([x for x in pnl_list if x > 0]) / len(pnl_list) * 100
        if pnl_list else 0
    )

    print(f"{asset} | Trades: {trades} | Avg PnL: {round(avg_pnl, 3)}% | WinRate: {round(win_rate, 1)}%")

# -----------------------------------
# GLOBAL PNL
# -----------------------------------
all_pnl = []
for e in exits:
    if e["pnl_pct_raw"] != "":
        all_pnl.append(float(e["pnl_pct_raw"]))

if all_pnl:
    avg = sum(all_pnl) / len(all_pnl)
    winrate = len([x for x in all_pnl if x > 0]) / len(all_pnl) * 100

    print("\n--- GLOBAL STATS ---")
    print("Avg PnL per trade:", round(avg, 3), "%")
    print("Win Rate:", round(winrate, 2), "%")
else:
    print("\nNo completed trades yet.")

# -----------------------------------
# LAST EVENTS
# -----------------------------------
print("\n--- LAST 10 EVENTS ---")

for e in events[-10:]:
    print(
        e.get("logged_at_utc"),
        e.get("event_type"),
        e.get("symbol"),
        e.get("message")
    )

print("\n==============================\n")