from __future__ import annotations

import csv
import hashlib
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
logger = logging.getLogger("mbc_fbc_bridge")

app = FastAPI(title="MBC-FBC Execution Bridge", version="1.2.0")


@dataclass(frozen=True)
class Settings:
    webhook_secret: str = os.getenv("WEBHOOK_SECRET", "CHANGE_ME_SECRET")
    telegram_bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    telegram_chat_id: str = os.getenv("TELEGRAM_CHAT_ID", "")

    allowed_strategy: str = os.getenv("ALLOWED_STRATEGY", "MBC_FBC_2H")
    allowed_timeframes: Tuple[str, ...] = tuple(
        os.getenv("ALLOWED_TIMEFRAMES", "2H").split(",")
    )
    allowed_assets: Tuple[str, ...] = tuple(
        os.getenv(
            "ALLOWED_ASSETS",
            "FETUSDT,INJUSDT,SOLUSDT,LINKUSDT,AVAXUSDT,SUIUSDT,ADAUSDT,ETHUSDT",
        ).split(",")
    )

    max_concurrent_positions: int = int(os.getenv("MAX_CONCURRENT_POSITIONS", "3"))
    risk_per_trade_pct: float = float(os.getenv("RISK_PER_TRADE_PCT", "0.5"))
    account_balance: float = float(os.getenv("ACCOUNT_BALANCE", "10000"))


SETTINGS = Settings()


class TVAlert(BaseModel):
    secret: str = Field(...)
    strategy: str = Field(...)
    symbol: str = Field(...)
    exchange: Optional[str] = Field(default=None)
    timeframe: str = Field(...)
    event: str = Field(...)
    side: str = Field(...)
    price: float = Field(...)
    time: str = Field(...)
    volatility_regime: Optional[str] = Field(default=None)
    risk_pct: Optional[float] = Field(default=None)
    signal_id: Optional[str] = Field(default=None)
    stop_price: Optional[float] = Field(default=None)


class BridgeResponse(BaseModel):
    ok: bool
    message: str
    accepted: bool
    duplicate: bool = False
    order_id: Optional[str] = None


SEEN_SIGNALS: Set[str] = set()
OPEN_POSITIONS: Dict[str, Dict[str, Any]] = {}

LOG_DIR = Path("logs")
LOG_DIR.mkdir(parents=True, exist_ok=True)

ENTRY_LOG = LOG_DIR / "entries.csv"
EXIT_LOG = LOG_DIR / "exits.csv"
EVENT_LOG = LOG_DIR / "events.csv"


def append_csv_row(path: Path, fieldnames: List[str], row: Dict[str, Any]) -> None:
    file_exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def log_event(
    event_type: str,
    symbol: str,
    message: str,
    extra: Optional[Dict[str, Any]] = None
) -> None:
    row = {
        "logged_at_utc": datetime.now(timezone.utc).isoformat(),
        "event_type": event_type,
        "symbol": symbol,
        "message": message,
    }
    if extra:
        row.update(extra)
    append_csv_row(EVENT_LOG, list(row.keys()), row)


def log_entry_event(symbol: str, alert: TVAlert, order_id: str, sizing: Dict[str, Any]) -> None:
    row = {
        "logged_at_utc": datetime.now(timezone.utc).isoformat(),
        "symbol": symbol,
        "strategy": alert.strategy,
        "timeframe": alert.timeframe,
        "event": alert.event,
        "side": alert.side,
        "price": alert.price,
        "stop_price": alert.stop_price if alert.stop_price is not None else "",
        "alert_time": alert.time,
        "exchange": alert.exchange or "",
        "volatility_regime": alert.volatility_regime or "",
        "risk_pct": alert.risk_pct if alert.risk_pct is not None else SETTINGS.risk_per_trade_pct,
        "order_id": order_id,
        "risk_amount": sizing.get("risk_amount", ""),
        "qty": sizing.get("qty", ""),
        "notional": sizing.get("notional", ""),
        "stop_distance_pct": sizing.get("stop_distance_pct", ""),
    }
    append_csv_row(ENTRY_LOG, list(row.keys()), row)


def log_exit_event(symbol: str, alert: TVAlert, existing: Optional[Dict[str, Any]]) -> None:
    entry_price = existing.get("entry_price") if existing else None
    entry_side = existing.get("side") if existing else None
    order_id = existing.get("order_id") if existing else ""

    pnl_pct_raw: Any = ""
    if entry_price is not None and entry_price != 0:
        if entry_side == "short":
            pnl_pct_raw = round(((entry_price - alert.price) / entry_price) * 100.0, 6)
        elif entry_side == "long":
            pnl_pct_raw = round(((alert.price - entry_price) / entry_price) * 100.0, 6)

    row = {
        "logged_at_utc": datetime.now(timezone.utc).isoformat(),
        "symbol": symbol,
        "strategy": alert.strategy,
        "timeframe": alert.timeframe,
        "event": alert.event,
        "side": alert.side,
        "entry_price": entry_price if entry_price is not None else "",
        "exit_price": alert.price,
        "alert_time": alert.time,
        "exchange": alert.exchange or "",
        "order_id": order_id,
        "pnl_pct_raw": pnl_pct_raw,
    }
    append_csv_row(EXIT_LOG, list(row.keys()), row)


def normalize_symbol(symbol: str) -> str:
    return symbol.replace(".P", "").replace("/", "").upper().strip()


def make_signal_fingerprint(alert: TVAlert) -> str:
    raw = (
        "%s|%s|%s|%s|%s|%s|%s"
        % (
            alert.strategy,
            alert.symbol,
            alert.timeframe,
            alert.event,
            alert.side,
            alert.time,
            alert.price,
        )
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def validate_alert(alert: TVAlert) -> None:
    if alert.secret != SETTINGS.webhook_secret:
        raise HTTPException(status_code=403, detail="Invalid webhook secret")

    if alert.strategy != SETTINGS.allowed_strategy:
        raise HTTPException(status_code=400, detail="Unexpected strategy: %s" % alert.strategy)

    symbol = normalize_symbol(alert.symbol)

    if symbol not in SETTINGS.allowed_assets:
        raise HTTPException(status_code=400, detail="Symbol not allowed: %s" % symbol)

    if alert.timeframe not in SETTINGS.allowed_timeframes:
        raise HTTPException(status_code=400, detail="Timeframe not allowed: %s" % alert.timeframe)

    if alert.event not in {"entry", "exit"}:
        raise HTTPException(status_code=400, detail="Unexpected event: %s" % alert.event)

    if alert.side not in {"long", "short"}:
        raise HTTPException(status_code=400, detail="Unexpected side: %s" % alert.side)

    if alert.event == "entry":
        allowed_regimes = {"HIGH", "high", "70+", None}
        if alert.volatility_regime not in allowed_regimes:
            raise HTTPException(status_code=400, detail="Entry rejected: volatility regime is not HIGH")

        if alert.stop_price is None:
            raise HTTPException(status_code=400, detail="Entry rejected: stop_price is required for sizing")


def current_open_count() -> int:
    return len(OPEN_POSITIONS)


def calculate_position_size(alert: TVAlert) -> Dict[str, Any]:
    entry_price = alert.price
    stop_price = alert.stop_price
    risk_pct = alert.risk_pct if alert.risk_pct is not None else SETTINGS.risk_per_trade_pct
    balance = SETTINGS.account_balance

    if stop_price is None:
        raise HTTPException(status_code=400, detail="stop_price missing")

    if alert.side == "short":
        stop_distance = stop_price - entry_price
    else:
        stop_distance = entry_price - stop_price

    if stop_distance <= 0:
        raise HTTPException(status_code=400, detail="Invalid stop distance for sizing")

    risk_amount = balance * (risk_pct / 100.0)
    qty = risk_amount / stop_distance
    notional = qty * entry_price
    stop_distance_pct = (abs(stop_distance) / entry_price) * 100.0

    return {
        "balance": round(balance, 2),
        "risk_pct": round(risk_pct, 4),
        "risk_amount": round(risk_amount, 4),
        "qty": round(qty, 6),
        "notional": round(notional, 4),
        "stop_distance": round(stop_distance, 6),
        "stop_distance_pct": round(stop_distance_pct, 4),
        "entry_price": round(entry_price, 6),
        "stop_price": round(stop_price, 6),
    }


def send_telegram_message(text: str) -> None:
    if not SETTINGS.telegram_bot_token or not SETTINGS.telegram_chat_id:
        logger.warning("Telegram not configured; skipping notification")
        return

    url = "https://api.telegram.org/bot{}/sendMessage".format(SETTINGS.telegram_bot_token)
    payload = {"chat_id": SETTINGS.telegram_chat_id, "text": text}
    response = requests.post(url, json=payload, timeout=10)
    response.raise_for_status()


def format_entry_message(alert: TVAlert, sizing: Dict[str, Any]) -> str:
    symbol = normalize_symbol(alert.symbol)
    return (
        "MBC-FBC ENTRY\n"
        "Asset: {}\n"
        "TF: {}\n"
        "Side: {}\n"
        "Entry: {}\n"
        "Stop: {}\n"
        "Time: {}\n"
        "Vol Regime: {}\n"
        "Balance: ${}\n"
        "Risk: {}% (${:.2f})\n"
        "Stop Dist: {}%\n"
        "Qty: {}\n"
        "Notional: ${}".format(
            symbol,
            alert.timeframe,
            alert.side.upper(),
            sizing["entry_price"],
            sizing["stop_price"],
            alert.time,
            alert.volatility_regime or "N/A",
            sizing["balance"],
            sizing["risk_pct"],
            sizing["risk_amount"],
            sizing["stop_distance_pct"],
            sizing["qty"],
            sizing["notional"],
        )
    )


def format_exit_message(alert: TVAlert) -> str:
    symbol = normalize_symbol(alert.symbol)
    return (
        "MBC-FBC EXIT\n"
        "Asset: {}\n"
        "TF: {}\n"
        "Side: {}\n"
        "Price: {}\n"
        "Time: {}".format(
            symbol,
            alert.timeframe,
            alert.side.upper(),
            alert.price,
            alert.time,
        )
    )


def place_order_stub(alert: TVAlert) -> str:
    return "MOCK-{}".format(datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"))


@app.get("/health")
def health() -> Dict[str, Any]:
    return {
        "ok": True,
        "strategy": SETTINGS.allowed_strategy,
        "allowed_assets": SETTINGS.allowed_assets,
        "allowed_timeframes": SETTINGS.allowed_timeframes,
        "open_positions": current_open_count(),
        "account_balance": SETTINGS.account_balance,
        "time": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/webhook/tradingview", response_model=BridgeResponse)
async def tradingview_webhook(request: Request) -> BridgeResponse:
    try:
        raw = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload: {}".format(exc))

    alert = TVAlert(**raw)
    validate_alert(alert)

    symbol = normalize_symbol(alert.symbol)
    fingerprint = alert.signal_id or make_signal_fingerprint(alert)

    if fingerprint in SEEN_SIGNALS:
        log_event(
            event_type="duplicate_signal",
            symbol=symbol,
            message="Duplicate signal ignored",
            extra={
                "timeframe": alert.timeframe,
                "side": alert.side,
                "price": alert.price,
            },
        )
        return BridgeResponse(ok=True, message="Duplicate signal ignored", accepted=False, duplicate=True)

    SEEN_SIGNALS.add(fingerprint)

    if alert.event == "entry":
        if current_open_count() >= SETTINGS.max_concurrent_positions:
            send_telegram_message(
                "MBC-FBC ENTRY BLOCKED\nAsset: {}\nReason: max concurrent positions reached".format(symbol)
            )
            log_event(
                event_type="entry_blocked_max_concurrent",
                symbol=symbol,
                message="Blocked by max concurrent positions",
                extra={"timeframe": alert.timeframe, "side": alert.side, "price": alert.price},
            )
            return BridgeResponse(ok=True, message="Blocked by max concurrent positions", accepted=False)

        if symbol in OPEN_POSITIONS:
            send_telegram_message(
                "MBC-FBC ENTRY BLOCKED\nAsset: {}\nReason: existing open position on same asset".format(symbol)
            )
            log_event(
                event_type="entry_blocked_same_asset",
                symbol=symbol,
                message="Blocked by same-asset open position",
                extra={"timeframe": alert.timeframe, "side": alert.side, "price": alert.price},
            )
            return BridgeResponse(ok=True, message="Blocked by same-asset open position", accepted=False)

        sizing = calculate_position_size(alert)
        order_id = place_order_stub(alert)

        OPEN_POSITIONS[symbol] = {
            "side": alert.side,
            "entry_time": alert.time,
            "entry_price": alert.price,
            "timeframe": alert.timeframe,
            "order_id": order_id,
            "stop_price": alert.stop_price,
            "qty": sizing["qty"],
            "notional": sizing["notional"],
        }

        send_telegram_message(format_entry_message(alert, sizing))
        log_entry_event(symbol, alert, order_id, sizing)
        log_event(
            event_type="entry_accepted",
            symbol=symbol,
            message="Entry accepted",
            extra={
                "order_id": order_id,
                "timeframe": alert.timeframe,
                "side": alert.side,
                "price": alert.price,
                "qty": sizing["qty"],
                "notional": sizing["notional"],
            },
        )
        logger.info("Accepted entry for %s | order_id=%s", symbol, order_id)

        return BridgeResponse(ok=True, message="Entry accepted", accepted=True, order_id=order_id)

    if alert.event == "exit":
        existing = OPEN_POSITIONS.pop(symbol, None)

        send_telegram_message(format_exit_message(alert))
        log_exit_event(symbol, alert, existing)
        log_event(
            event_type="exit_processed",
            symbol=symbol,
            message="Exit processed",
            extra={
                "timeframe": alert.timeframe,
                "side": alert.side,
                "price": alert.price,
                "had_position": bool(existing),
                "order_id": existing.get("order_id") if existing else "",
            },
        )
        logger.info("Processed exit for %s | had_position=%s", symbol, bool(existing))

        return BridgeResponse(
            ok=True,
            message="Exit processed",
            accepted=True,
            order_id=existing.get("order_id") if existing else None,
        )

    raise HTTPException(status_code=400, detail="Unhandled event type")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)