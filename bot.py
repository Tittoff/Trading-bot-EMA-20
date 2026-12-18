"""OKX perpetual swap bot: long when price is above its EMA, flat when below.

Reads configuration from environment variables (or a .env file), computes the
EMA on closed candles only, and sends market orders through the OKX v5 API.
"""

import logging
import math
import os
import sys
import time
from pathlib import Path

from okx_client import OkxClient, OkxError
from strategy import ema, target_position

log = logging.getLogger("ema-bot")


def load_env(path=".env"):
    env_file = Path(__file__).resolve().parent / path
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        os.environ.setdefault(key, value)


def load_config():
    return {
        "api_key": os.environ.get("OKX_API_KEY", ""),
        "secret_key": os.environ.get("OKX_SECRET_KEY", ""),
        "passphrase": os.environ.get("OKX_PASSPHRASE", ""),
        "simulated": os.environ.get("OKX_SIMULATED", "true").lower() in ("1", "true", "yes"),
        "inst_id": os.environ.get("OKX_INST_ID", "BTC-USDT-SWAP"),
        "bar": os.environ.get("OKX_BAR", "1Dutc"),
        "ema_period": int(os.environ.get("EMA_PERIOD", "20")),
        "size_mode": os.environ.get("SIZE_MODE", "margin_pct"),
        "size_usdt": float(os.environ.get("SIZE_USDT", "100")),
        "margin_pct": float(os.environ.get("MARGIN_PCT", "50")),
        "leverage": int(os.environ.get("LEVERAGE", "2")),
        "td_mode": os.environ.get("TD_MODE", "isolated"),
        "allow_short": os.environ.get("ALLOW_SHORT", "true").lower() in ("1", "true", "yes"),
        "position_mode": os.environ.get("POSITION_MODE", "long_short"),
        "run_mode": os.environ.get("RUN_MODE", "once"),
        "check_interval": int(os.environ.get("CHECK_INTERVAL", "300")),
    }


def candles_to_closes(rows):
    """Keep only confirmed candles, oldest first, and return their close prices."""
    confirmed = [row for row in rows if row[8] == "1"]
    return [float(row[4]) for row in reversed(confirmed)]


def compute_size(instrument, price, notional_usdt):
    ct_val = float(instrument["ctVal"])
    lot_sz = float(instrument["lotSz"])
    min_sz = float(instrument["minSz"])
    raw = notional_usdt / (ct_val * price)
    sz = math.floor(raw / lot_sz) * lot_sz
    if sz < min_sz:
        raise ValueError(
            f"notional {notional_usdt} USDT too small: {sz} contracts < minSz {min_sz} "
            f"(ctVal={ct_val}, price={price})"
        )
    return round(sz, 8)


def position_notional(config, client):
    """Notional to deploy, in USDT.

    margin_pct: a fixed fraction of the available balance is locked as isolated
    margin, multiplied by the leverage. fixed_usdt: a constant notional.
    """
    if config["size_mode"] == "fixed_usdt":
        return config["size_usdt"]
    balance = client.get_balance("USDT")
    margin = balance * config["margin_pct"] / 100
    return margin * config["leverage"]


def find_position(positions, inst_id, position_mode):
    """Return (side, size): side is 'long', 'short' or 'flat'."""
    for pos in positions:
        if pos.get("instId") != inst_id:
            continue
        if position_mode == "long_short":
            size = float(pos.get("pos") or 0.0)
            if pos.get("posSide") == "long" and size > 0:
                return "long", size
            if pos.get("posSide") == "short" and size > 0:
                return "short", size
        else:
            size = float(pos.get("pos") or 0.0)
            if size > 0:
                return "long", size
            if size < 0:
                return "short", -size
    return "flat", 0.0


class Bot:
    def __init__(self, config):
        self.config = config
        self.client = OkxClient(
            api_key=config["api_key"],
            secret_key=config["secret_key"],
            passphrase=config["passphrase"],
            simulated=config["simulated"],
        )
        self.instrument = None

    def setup(self):
        self.instrument = self.client.get_instrument(self.config["inst_id"])
        log.info(
            "Instrument %s: ctVal=%s %s, lotSz=%s, minSz=%s",
            self.config["inst_id"],
            self.instrument["ctVal"],
            self.instrument["ctValCcy"],
            self.instrument["lotSz"],
            self.instrument["minSz"],
        )
        if self.config["leverage"] != 1:
            if self.config["position_mode"] == "long_short":
                for pos_side in ("long", "short"):
                    self.client.set_leverage(
                        self.config["inst_id"], self.config["leverage"], self.config["td_mode"], pos_side
                    )
            else:
                self.client.set_leverage(
                    self.config["inst_id"], self.config["leverage"], self.config["td_mode"]
                )
        log.info(
            "Leverage %sx in %s margin, sizing %s, short %s",
            self.config["leverage"],
            self.config["td_mode"],
            self.config["size_mode"],
            "enabled" if self.config["allow_short"] else "disabled",
        )

    def current_position(self):
        positions = self.client.get_positions(self.config["inst_id"])
        return find_position(positions, self.config["inst_id"], self.config["position_mode"])

    def open_long(self, price):
        notional = position_notional(self.config, self.client)
        sz = compute_size(self.instrument, price, notional)
        pos_side = "long" if self.config["position_mode"] == "long_short" else "net"
        log.info(
            "OPEN LONG %.8f contracts (notional ~%.2f USDT) at ~%s", sz, notional, price
        )
        result = self.client.place_order(
            self.config["inst_id"],
            side="buy",
            sz=sz,
            td_mode=self.config["td_mode"],
            pos_side=pos_side,
        )
        log.info("Order accepted: ordId=%s", result.get("ordId"))

    def open_short(self, price):
        notional = position_notional(self.config, self.client)
        sz = compute_size(self.instrument, price, notional)
        pos_side = "short" if self.config["position_mode"] == "long_short" else "net"
        log.info(
            "OPEN SHORT %.8f contracts (notional ~%.2f USDT) at ~%s", sz, notional, price
        )
        result = self.client.place_order(
            self.config["inst_id"],
            side="sell",
            sz=sz,
            td_mode=self.config["td_mode"],
            pos_side=pos_side,
        )
        log.info("Order accepted: ordId=%s", result.get("ordId"))

    def close_long(self, size, price):
        lot_sz = float(self.instrument["lotSz"])
        sz = math.floor(size / lot_sz) * lot_sz
        if sz <= 0:
            log.warning("Position size %s rounds to 0, skipping close", size)
            return
        pos_side = "long" if self.config["position_mode"] == "long_short" else "net"
        reduce_only = self.config["position_mode"] != "long_short"
        log.info("CLOSE LONG %.8f contracts at ~%s", sz, price)
        result = self.client.place_order(
            self.config["inst_id"],
            side="sell",
            sz=sz,
            td_mode=self.config["td_mode"],
            pos_side=pos_side,
            reduce_only=reduce_only,
        )
        log.info("Order accepted: ordId=%s", result.get("ordId"))

    def close_short(self, size, price):
        lot_sz = float(self.instrument["lotSz"])
        sz = math.floor(size / lot_sz) * lot_sz
        if sz <= 0:
            log.warning("Position size %s rounds to 0, skipping close", size)
            return
        pos_side = "short" if self.config["position_mode"] == "long_short" else "net"
        reduce_only = self.config["position_mode"] != "long_short"
        log.info("CLOSE SHORT %.8f contracts at ~%s", sz, price)
        result = self.client.place_order(
            self.config["inst_id"],
            side="buy",
            sz=sz,
            td_mode=self.config["td_mode"],
            pos_side=pos_side,
            reduce_only=reduce_only,
        )
        log.info("Order accepted: ordId=%s", result.get("ordId"))

    def run_once(self):
        rows = self.client.get_candles(
            self.config["inst_id"], bar=self.config["bar"], limit=max(60, self.config["ema_period"] * 3)
        )
        closes = candles_to_closes(rows)
        if len(closes) < self.config["ema_period"] + 2:
            log.warning("Not enough closed candles yet (%s)", len(closes))
            return

        ema_values = ema(closes, self.config["ema_period"])
        price = closes[-1]
        avg = ema_values[-1]
        side, size = self.current_position()
        target = target_position(closes, ema_values, self.config["allow_short"])

        log.info(
            "%s close=%s EMA%s=%s position=%s target=%s",
            self.config["inst_id"],
            price,
            self.config["ema_period"],
            round(avg, 2) if avg else avg,
            side if side == "flat" else f"{side} ({size})",
            target,
        )
        if target == "hold" or target == side:
            return

        if side == "long":
            self.close_long(size, price)
            time.sleep(2)
        elif side == "short":
            self.close_short(size, price)
            time.sleep(2)
        if target == "long":
            self.open_long(price)
        elif target == "short":
            self.open_short(price)

    def run(self):
        if self.config["run_mode"] == "once":
            self.run_single()
            return
        log.info(
            "Starting bot in loop mode: %s bar=%s EMA=%s mode=%s",
            self.config["inst_id"],
            self.config["bar"],
            self.config["ema_period"],
            "DEMO" if self.config["simulated"] else "LIVE",
        )
        self.setup()
        while True:
            try:
                self.run_once()
            except OkxError as exc:
                log.error("OKX error: %s", exc)
            except Exception:
                log.exception("Unexpected error in cycle")
            time.sleep(self.config["check_interval"])

    def run_single(self):
        """One decision cycle then exit: meant to be called once per day by cron,
        shortly after the daily candle close."""
        log.info(
            "Single run: %s bar=%s EMA=%s mode=%s",
            self.config["inst_id"],
            self.config["bar"],
            self.config["ema_period"],
            "DEMO" if self.config["simulated"] else "LIVE",
        )
        try:
            self.setup()
            self.run_once()
        except Exception:
            log.exception("Single run failed")
            sys.exit(1)


def main():
    load_env()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    config = load_config()
    if not all([config["api_key"], config["secret_key"], config["passphrase"]]):
        log.error(
            "Missing OKX API keys. Demo mode: create them on OKX in Demo Trading > API "
            "and fill OKX_API_KEY, OKX_SECRET_KEY, OKX_PASSPHRASE."
        )
        sys.exit(1)
    Bot(config).run()


if __name__ == "__main__":
    main()
