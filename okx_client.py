"""Minimal OKX v5 REST client with HMAC signing, used by the EMA bot."""

import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone
from urllib.parse import urlencode

import requests

BASE_URL = "https://www.okx.com"


class OkxError(RuntimeError):
    def __init__(self, code, msg, data=None):
        super().__init__(f"OKX error {code}: {msg}")
        self.code = code
        self.msg = msg
        self.data = data or []


class OkxClient:
    def __init__(self, api_key, secret_key, passphrase, simulated=False, timeout=15):
        self.api_key = api_key or ""
        self.secret_key = secret_key or ""
        self.passphrase = passphrase or ""
        self.simulated = simulated
        self.timeout = timeout
        self.session = requests.Session()

    def _timestamp(self):
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def _sign(self, timestamp, method, request_path, body):
        message = f"{timestamp}{method}{request_path}{body or ''}"
        digest = hmac.new(
            self.secret_key.encode("utf-8"), message.encode("utf-8"), hashlib.sha256
        ).digest()
        return base64.b64encode(digest).decode()

    def _headers(self, method, request_path, body):
        timestamp = self._timestamp()
        headers = {
            "OK-ACCESS-KEY": self.api_key,
            "OK-ACCESS-SIGN": self._sign(timestamp, method, request_path, body),
            "OK-ACCESS-TIMESTAMP": timestamp,
            "OK-ACCESS-PASSPHRASE": self.passphrase,
            "Content-Type": "application/json",
        }
        if self.simulated:
            headers["x-simulated-trading"] = "1"
        return headers

    def _request(self, method, path, params=None, body=None, auth=True):
        request_path = path
        if params:
            request_path = f"{path}?{urlencode(params)}"

        payload = None
        headers = {"Content-Type": "application/json"}
        if auth:
            payload = json.dumps(body) if body else ""
            headers = self._headers(method, request_path, payload)

        url = f"{BASE_URL}{request_path}"
        resp = self.session.request(
            method, url, data=payload if auth else None, headers=headers, timeout=self.timeout
        )
        try:
            data = resp.json()
        except ValueError:
            raise OkxError(str(resp.status_code), f"Non-JSON response: {resp.text[:200]}")
        if data.get("code") != "0":
            raise OkxError(data.get("code"), data.get("msg"), data.get("data"))
        return data.get("data", [])

    def get_candles(self, inst_id, bar="1D", limit=100):
        """Return raw candle rows, newest first: [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]."""
        return self._request(
            "GET",
            "/api/v5/market/candles",
            params={"instId": inst_id, "bar": bar, "limit": str(limit)},
            auth=False,
        )

    def get_instrument(self, inst_id):
        rows = self._request(
            "GET",
            "/api/v5/public/instruments",
            params={"instType": "SWAP", "instId": inst_id},
            auth=False,
        )
        if not rows:
            raise OkxError("51001", f"Instrument {inst_id} not found")
        return rows[0]

    def set_leverage(self, inst_id, leverage, mgn_mode, pos_side=None):
        body = {"instId": inst_id, "lever": str(leverage), "mgnMode": mgn_mode}
        if pos_side:
            body["posSide"] = pos_side
        return self._request("POST", "/api/v5/account/set-leverage", body=body)

    def get_balance(self, ccy="USDT"):
        """Available equity for `ccy`, from the trading account."""
        data = self._request("GET", "/api/v5/account/balance", params={"ccy": ccy})
        if not data:
            raise OkxError("-1", f"No balance data for {ccy}")
        for detail in data[0].get("details", []):
            if detail.get("ccy") == ccy:
                value = detail.get("availEq") or detail.get("eq") or "0"
                return float(value)
        return 0.0

    def get_positions(self, inst_id=None):
        params = {"instType": "SWAP"}
        if inst_id:
            params["instId"] = inst_id
        return self._request("GET", "/api/v5/account/positions", params=params)

    def place_order(
        self,
        inst_id,
        side,
        sz,
        td_mode="cross",
        pos_side="net",
        reduce_only=False,
    ):
        body = {
            "instId": inst_id,
            "tdMode": td_mode,
            "side": side,
            "posSide": pos_side,
            "ordType": "market",
            "sz": str(sz),
        }
        if reduce_only:
            body["reduceOnly"] = "true"
        data = self._request("POST", "/api/v5/trade/order", body=body)
        if not data:
            raise OkxError("-1", "Empty order response")
        entry = data[0]
        if entry.get("sCode") != "0":
            raise OkxError(entry.get("sCode"), entry.get("sMsg"))
        return entry
