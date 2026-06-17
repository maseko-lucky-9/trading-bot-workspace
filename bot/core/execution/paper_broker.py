"""
PaperBroker — simulates fills against live bridge tick prices.

All fill logic migrated verbatim from OrderManager (US-002).

Resilience guarantees (added 2026-04-29, hardened 2026-05-07):
- Fail-closed pricing: a stale or symbol-mismatched bridge tick raises
  ``StaleTickError`` rather than returning a hard-coded fallback price. A
  short last-known-good cache (``LKG_TTL_SECONDS``) softens transient blips.
- Layered freshness validation (v5 fix for fake-fill bug at 1.10002):
    A) reject when ``/state.connected`` is False (EA heartbeat stale);
    B) reject when ``tick["time"]`` is older than ``LKG_TTL_SECONDS``;
    C) require explicit ``tick["symbol"]`` match (no defensive fallback);
    D) ±5% sanity band against a per-symbol reference price seeded from
       the first valid live tick (persisted across restarts).
- Restart-safe state: ``_ticket_seq``, ``_positions``, and
  ``_reference_price`` persist to ``checkpoints/paper_broker.json`` so bot
  restarts neither collide ticket numbers nor orphan open trades in
  ``logs/trades.csv``.
"""
from __future__ import annotations

import csv
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from core.bridge.http_client import MT5BridgeClient

TRADE_CSV_COLUMNS = [
    "ticket",
    "symbol",
    "type",
    "volume",
    "open_price",
    "open_time",
    "close_price",
    "close_time",
    "profit",
    "sl",
    "tp",
]

PIP_VALUE_USD_PER_LOT = 10.0
PIP_SIZE = 0.0001


class StaleTickError(RuntimeError):
    """Raised when no fresh tick is available for the requested symbol."""


def _utc_now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


class PaperBroker:
    """Simulates paper fills against live bridge tick prices.

    Parameters
    ----------
    bridge : MT5BridgeClient
        Used only to fetch tick prices.
    log_path : Path | None
        CSV journal path; defaults to ``logs/trades.csv`` relative to bot root.
    state_path : Path | None
        JSON state file for ticket counter + open positions; defaults to
        ``checkpoints/paper_broker.json`` relative to bot root.
    """

    LKG_TTL_SECONDS = 5.0
    INITIAL_TICKET = 1_000_000
    SANITY_BAND = 0.05  # reject fills > ±5% from per-symbol reference price

    def __init__(
        self,
        bridge: MT5BridgeClient,
        log_path: Path | None = None,
        state_path: Path | None = None,
    ) -> None:
        self.bridge = bridge
        bot_root = Path(__file__).resolve().parents[2]
        self.log_path = log_path or bot_root / "logs" / "trades.csv"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_csv_header()

        self.state_path = state_path or bot_root / "checkpoints" / "paper_broker.json"
        self.state_path.parent.mkdir(parents=True, exist_ok=True)

        self._positions: dict[int, dict] = {}
        self._closed: list[dict] = []
        self._ticket_seq_value = self.INITIAL_TICKET
        # _last_tick value: (bid, ask, tick_time_epoch) where tick_time_epoch
        # is the bridge-reported tick "time" field, NOT the local fetch time.
        self._last_tick: dict[str, tuple[float, float, float]] = {}
        # Per-symbol reference price (mid) seeded from the first validated
        # live tick. Persisted so a restart does not lose the guard band.
        self._reference_price: dict[str, float] = {}
        self._lock = threading.Lock()

        self._load_state()

    # ------------------------------------------------------------------ #
    # CSV journal                                                        #
    # ------------------------------------------------------------------ #

    def _ensure_csv_header(self) -> None:
        if not self.log_path.exists() or self.log_path.stat().st_size == 0:
            with self.log_path.open("w", newline="") as f:
                csv.writer(f).writerow(TRADE_CSV_COLUMNS)

    def _journal(self, row: dict) -> None:
        with self.log_path.open("a", newline="") as f:
            csv.writer(f).writerow([row.get(c, "") for c in TRADE_CSV_COLUMNS])

    # ------------------------------------------------------------------ #
    # Persistence                                                        #
    # ------------------------------------------------------------------ #

    def _save_state(self) -> None:
        payload = {
            "ticket_seq": self._ticket_seq_value,
            "positions": {str(k): v for k, v in self._positions.items()},
            "reference_price": dict(self._reference_price),
        }
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload))
        os.replace(tmp, self.state_path)

    def _load_state(self) -> None:
        if not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text())
            self._ticket_seq_value = int(data["ticket_seq"])
            self._positions = {int(k): v for k, v in (data.get("positions") or {}).items()}
            self._reference_price = {
                str(k): float(v) for k, v in (data.get("reference_price") or {}).items()
            }
        except Exception as exc:
            print(
                f"WARN: paper_broker state file unreadable ({exc!r}); "
                f"re-seeding from {self.log_path.name}",
            )
            self._ticket_seq_value = self._reseed_ticket_seq_from_csv()
            self._positions = {}

    def _reseed_ticket_seq_from_csv(self) -> int:
        if not self.log_path.exists():
            return self.INITIAL_TICKET
        try:
            with self.log_path.open() as f:
                reader = csv.DictReader(f)
                tickets = [int(row["ticket"]) for row in reader if row.get("ticket")]
            return (max(tickets) + 1) if tickets else self.INITIAL_TICKET
        except Exception:
            return self.INITIAL_TICKET

    def _next_ticket(self) -> int:
        # Caller must hold self._lock.
        t = self._ticket_seq_value
        self._ticket_seq_value += 1
        return t

    # ------------------------------------------------------------------ #
    # Pricing                                                            #
    # ------------------------------------------------------------------ #

    def _current_prices(self, symbol: str) -> tuple[float, float]:
        """Return (bid, ask) for ``symbol`` after layered freshness checks.

        A tick is considered live only when ALL of the following hold:
            A) the bridge ``/state.connected`` flag is True;
            B) ``tick["time"]`` (epoch seconds) is within
               ``LKG_TTL_SECONDS`` of local time;
            C) ``tick["symbol"]`` matches ``symbol`` exactly;
            D) the mid price is within ``±SANITY_BAND`` of the per-symbol
               reference price (seeded once from the first valid tick).

        On a transient blip a previously-cached LKG tick may be reused if
        its own ``tick["time"]`` is still within ``LKG_TTL_SECONDS``.
        Otherwise ``StaleTickError`` is raised — never a fallback price.
        """
        try:
            state = self.bridge.get_state() or {}
        except Exception:
            state = {}
        tick = state.get("tick") or {}
        connected = bool(state.get("connected"))
        bid = float(tick.get("bid") or 0.0)
        ask = float(tick.get("ask") or 0.0)
        tick_symbol = tick.get("symbol")
        tick_time = float(tick.get("time") or 0.0)
        now = time.time()
        tick_age = now - tick_time if tick_time > 0 else float("inf")

        live = (
            connected
            and bid > 0.0
            and ask > 0.0
            and tick_symbol == symbol
            and tick_time > 0.0
            and tick_age <= self.LKG_TTL_SECONDS
        )

        if live:
            mid = (bid + ask) / 2.0
            ref = self._reference_price.get(symbol)
            if ref is not None and abs(mid - ref) / ref > self.SANITY_BAND:
                raise StaleTickError(
                    f"price {mid} for {symbol} outside ±{self.SANITY_BAND:.0%} "
                    f"of reference {ref}"
                )
            if ref is None:
                self._reference_price[symbol] = mid
                self._save_state()
            self._last_tick[symbol] = (bid, ask, tick_time)
            return bid, ask

        cached = self._last_tick.get(symbol)
        if cached is not None and (now - cached[2]) <= self.LKG_TTL_SECONDS:
            return cached[0], cached[1]

        raise StaleTickError(
            f"no fresh tick for {symbol} "
            f"(connected={connected}, tick_symbol={tick_symbol!r}, "
            f"bid={bid}, ask={ask}, tick_age={tick_age:.1f}s)"
        )

    @staticmethod
    def _pnl(side: str, volume: float, open_price: float, close_price: float) -> float:
        delta_pips = (close_price - open_price) / PIP_SIZE
        if side == "SELL":
            delta_pips = -delta_pips
        return round(delta_pips * PIP_VALUE_USD_PER_LOT * volume, 2)

    # ------------------------------------------------------------------ #
    # Broker interface                                                   #
    # ------------------------------------------------------------------ #

    def place_order(
        self,
        symbol: str,
        side: str,
        volume: float,
        sl: float = 0.0,
        tp: float = 0.0,
    ) -> dict:
        bid, ask = self._current_prices(symbol)
        fill = ask if side == "BUY" else bid
        now = _utc_now()
        with self._lock:
            ticket = self._next_ticket()
            position = {
                "ticket": ticket,
                "symbol": symbol,
                "type": side,
                "volume": float(volume),
                "open_price": fill,
                "open_time": now,
                "close_price": "",
                "close_time": "",
                "profit": 0.0,
                "sl": float(sl),
                "tp": float(tp),
            }
            self._positions[ticket] = position
            self._save_state()
        self._journal({**position, "close_price": "", "close_time": "", "profit": ""})
        return dict(position)

    def close_position(self, ticket: int) -> dict:
        with self._lock:
            pos = self._positions.pop(ticket, None)
        if pos is None:
            raise KeyError(f"unknown ticket {ticket}")
        try:
            bid, ask = self._current_prices(pos["symbol"])
        except StaleTickError:
            with self._lock:
                self._positions[ticket] = pos
            raise
        close_price = bid if pos["type"] == "BUY" else ask
        profit = self._pnl(pos["type"], pos["volume"], pos["open_price"], close_price)
        pos["close_price"] = close_price
        pos["close_time"] = _utc_now()
        pos["profit"] = profit
        with self._lock:
            self._closed.append(pos)
            self._save_state()
        self._journal(pos)
        return dict(pos)

    def partial_close(self, ticket: int, fraction: float) -> dict:
        """Close a fraction of an open position and reduce its volume in place.

        Returns a summary dict with closed_volume, remaining_volume, profit.
        The position stays open at the reduced volume.
        """
        if not (0 < fraction < 1):
            raise ValueError(f"fraction must be in (0, 1), got {fraction}")
        with self._lock:
            pos = self._positions.get(ticket)
            if pos is None:
                raise KeyError(f"unknown ticket {ticket}")
            close_volume = round(pos["volume"] * fraction, 2)
            remaining = round(pos["volume"] - close_volume, 2)
        try:
            bid, ask = self._current_prices(pos["symbol"])
        except StaleTickError:
            raise
        close_price = bid if pos["type"] == "BUY" else ask
        profit = self._pnl(pos["type"], close_volume, pos["open_price"], close_price)
        now = _utc_now()
        partial_row = {
            **pos,
            "volume": close_volume,
            "close_price": close_price,
            "close_time": now,
            "profit": profit,
            "type": pos["type"] + "_PARTIAL",
        }
        with self._lock:
            self._positions[ticket]["volume"] = remaining
            self._closed.append(dict(partial_row))
            self._save_state()
        self._journal(partial_row)
        return {
            "ticket": ticket,
            "closed_volume": close_volume,
            "remaining_volume": remaining,
            "close_price": close_price,
            "profit": profit,
        }

    def modify_sl(self, ticket: int, new_sl: float) -> dict:
        """Update the stop-loss of an open position."""
        with self._lock:
            pos = self._positions.get(ticket)
            if pos is None:
                raise KeyError(f"unknown ticket {ticket}")
            self._positions[ticket]["sl"] = float(new_sl)
            self._save_state()
        return {"ticket": ticket, "sl": float(new_sl)}

    def get_positions(self) -> list[dict]:
        with self._lock:
            return [dict(p) for p in self._positions.values()]

    def get_closed(self) -> list[dict]:
        with self._lock:
            return [dict(p) for p in self._closed]

    def get_account(self) -> dict:
        try:
            acct = self.bridge.get_account() or {}
            if acct:
                return acct
        except Exception:
            pass
        return {"balance": 10_000.0, "equity": 10_000.0}
