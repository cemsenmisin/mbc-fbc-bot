import csv
from pathlib import Path
from collections import defaultdict

import pandas as pd
import streamlit as st

st.set_page_config(page_title="MBC-FBC Dashboard", layout="wide")

LOG_DIR = Path("logs")
ENTRY_FILE = LOG_DIR / "entries.csv"
EXIT_FILE = LOG_DIR / "exits.csv"
EVENT_FILE = LOG_DIR / "events.csv"

START_BALANCE = 10000.0


def load_csv(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    try:
        return pd.read_csv(path)
    except Exception:
        return pd.DataFrame()


entries = load_csv(ENTRY_FILE)
exits = load_csv(EXIT_FILE)
events = load_csv(EVENT_FILE)

st.title("MBC-FBC Live Dashboard")

# -----------------------------
# Top metrics
# -----------------------------
entry_count = len(entries) if not entries.empty else 0
exit_count = len(exits) if not exits.empty else 0
open_positions = max(entry_count - exit_count, 0)

col1, col2, col3 = st.columns(3)
col1.metric("Total Entries", entry_count)
col2.metric("Total Exits", exit_count)
col3.metric("Open Positions (approx)", open_positions)

# -----------------------------
# Account summary
# -----------------------------
st.subheader("Account Summary")

if exits.empty or "pnl_pct_raw" not in exits.columns:
    st.info("No completed exits yet.")
else:
    exits_clean = exits.copy()
    exits_clean["pnl_pct_raw"] = pd.to_numeric(exits_clean["pnl_pct_raw"], errors="coerce")
    exits_clean = exits_clean.dropna(subset=["pnl_pct_raw"])

    balance = START_BALANCE
    high = START_BALANCE
    max_dd = 0.0
    equity_rows = []

    for _, row in exits_clean.iterrows():
        pnl_pct = float(row["pnl_pct_raw"])
        balance = balance * (1 + pnl_pct / 100.0)

        if balance > high:
            high = balance

        dd = ((balance - high) / high) * 100.0
        if dd < max_dd:
            max_dd = dd

        equity_rows.append({
            "symbol": row.get("symbol", ""),
            "alert_time": row.get("alert_time", ""),
            "pnl_pct_raw": pnl_pct,
            "balance": balance,
            "drawdown_pct": dd,
        })

    equity_df = pd.DataFrame(equity_rows)

    net_return = ((balance / START_BALANCE) - 1) * 100.0
    win_rate = (equity_df["pnl_pct_raw"] > 0).mean() * 100.0 if not equity_df.empty else 0.0
    avg_trade = equity_df["pnl_pct_raw"].mean() if not equity_df.empty else 0.0

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Start Balance", f"${START_BALANCE:,.2f}")
    c2.metric("End Balance", f"${balance:,.2f}")
    c3.metric("Net Return", f"{net_return:.2f}%")
    c4.metric("Win Rate", f"{win_rate:.2f}%")
    c5.metric("Max Drawdown", f"{max_dd:.2f}%")

    st.line_chart(equity_df.set_index(pd.RangeIndex(len(equity_df)))["balance"])

# -----------------------------
# Asset stats
# -----------------------------
st.subheader("Asset Stats")

if entries.empty:
    st.info("No entry logs yet.")
else:
    asset_trade_counts = entries.groupby("symbol").size().reset_index(name="entries")

    if not exits.empty and "pnl_pct_raw" in exits.columns:
        exits_stats = exits.copy()
        exits_stats["pnl_pct_raw"] = pd.to_numeric(exits_stats["pnl_pct_raw"], errors="coerce")
        asset_exit_stats = exits_stats.groupby("symbol").agg(
            avg_pnl_pct=("pnl_pct_raw", "mean"),
            exits=("symbol", "size"),
        ).reset_index()

        wins = exits_stats.assign(win=(exits_stats["pnl_pct_raw"] > 0).astype(int))
        win_stats = wins.groupby("symbol")["win"].mean().reset_index(name="win_rate")
        win_stats["win_rate"] = win_stats["win_rate"] * 100.0

        asset_table = asset_trade_counts.merge(asset_exit_stats, on="symbol", how="left")
        asset_table = asset_table.merge(win_stats, on="symbol", how="left")
    else:
        asset_table = asset_trade_counts.copy()

    st.dataframe(asset_table, use_container_width=True)

# -----------------------------
# Recent events
# -----------------------------
st.subheader("Recent Events")

if events.empty:
    st.info("No events logged yet.")
else:
    st.dataframe(events.tail(20), use_container_width=True)

# -----------------------------
# Raw logs
# -----------------------------
with st.expander("Raw Entry Logs"):
    if entries.empty:
        st.write("No entry logs.")
    else:
        st.dataframe(entries.tail(50), use_container_width=True)

with st.expander("Raw Exit Logs"):
    if exits.empty:
        st.write("No exit logs.")
    else:
        st.dataframe(exits.tail(50), use_container_width=True)