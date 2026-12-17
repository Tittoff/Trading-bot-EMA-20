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
from strategy import ema, signal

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
        "bar": os.environ.get("OKX_BAR", "1D"),
        "ema_period": int(os.environ.get("EMA_PERIOD", "20")),
        "size_usdt": float(os.environ.get("SIZE_USDT", "100")),
        "leverage": int(os.environ.get("LEVERAGE", "1")),
        "td_mode": os.environ.get("TD_MODE", "cross"),
        "position_mode": os.environ.get("POSITION_MODE", "long_short"),
        "check_interval": int(os.environ.get("CHECK_INTERVAL", "300")),
    }


def candles_to_closes(rows):
    """Keep only confirmed candles, oldest first, and return their close prices."""
    confirmed = [row for row in rows if row[8] == "1"]
    return [float(row[4]) for row in reversed(confirmed)]


def compute_size(instrument, price, size_usdt):
    ct_val = float(instrument["ctVal"])
    lot_sz = float(instrument["lotSz"])
    min_sz = float(instrument["minSz"])
    raw = size_usdt / (ct_val * price)
    sz = math.floor(raw / lot_sz) * lot_sz
    if sz < min_sz:
        raise ValueError(
            f"SIZE_USDT={size_usdt} too small: {sz} contracts < minSz {min_sz} "
            f"(ctVal={ct_val}, price={price})"
        )
    return round(sz, 8)


def find_long_position(positions, inst_id, position_mode):
    for pos in positions:
        if pos.get("instId") != inst_id:
            continue
        if position_mode == "long_short":
            if pos.get("posSide") == "long":
                return float(pos.get("pos") or 0.0)
        else:
            return float(pos.get("pos") or 0.0)
    return 0.0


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
        if self.config["leverage"] > 1:
            pos_side = "long" if self.config["position_mode"] == "long_short" else None
            self.client.set_leverage(
                self.config["inst_id"], self.config["leverage"], self.config["td_mode"], pos_side
            )
            log.info("Leverage set to %sx", self.config["leverage"])

    def current_long_size(self):
        positions = self.client.get_positions(self.config["inst_id"])
        return find_long_position(positions, self.config["inst_id"], self.config["position_mode"])

    def open_long(self, price):
        sz = compute_size(self.instrument, price, self.config["size_usdt"])
        pos_side = "long" if self.config["position_mode"] == "long_short" else "net"
        log.info("OPEN LONG %.8f contracts (~%.2f USDT) at ~%s", sz, sz * price, price)
        result = self.client.place_order(
            self.config["inst_id"],
            side="buy",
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
        in_position = self.current_long_size() > 0
        decision = signal(closes, ema_values, in_position)

        log.info(
            "%s close=%s EMA%s=%s position=%s -> %s",
            self.config["inst_id"],
            price,
            self.config["ema_period"],
            round(avg, 2) if avg else avg,
            "LONG" if in_position else "flat",
            decision,
        )

        if decision == "open_long":
            self.open_long(price)
        elif decision == "close_long":
            size = self.current_long_size()
            self.close_long(size, price)

    def run(self):
        log.info(
            "Starting bot: %s bar=%s EMA=%s mode=%s",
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


def main():
    load_env()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    config = load_config()
    if not config["simulated"] and not all(
        [config["api_key"], config["secret_key"], config["passphrase"]]
    ):
        log.error(
            "Live mode requires OKX_API_KEY, OKX_SECRET_KEY and OKX_PASSPHRASE "
            "(or set OKX_SIMULATED=true for the demo environment)."
        )
        sys.exit(1)
    if config["simulated"] and not all(
        [config["api_key"], config["secret_key"], config["passphrase"]]
    ):
        log.error(
            "Demo mode still needs OKX demo API keys: create them on OKX in "
            "Demo Trading > API, then fill OKX_API_KEY, OKX_SECRET_KEY, OKX_PASSPHRASE."
        )
        sys.exit(1)
    Bot(config).run()


if __name__ == "__main__":
    main()
