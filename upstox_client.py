"""
upstox_client.py — Upstox v2/v3 API wrapper for the CE/PE Match Alert app.

Auth model matches your other projects: paste in a pre-generated
access_token; no OAuth redirect flow implemented here.
"""
import requests
from urllib.parse import quote
from datetime import datetime, timedelta
import pytz

IST = pytz.timezone("Asia/Kolkata")

BASE_V2 = "https://api.upstox.com/v2"
BASE_V3 = "https://api.upstox.com/v3"


class UpstoxClient:
    def __init__(self, access_token: str):
        self.access_token = access_token
        self.headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        }

    # ---------------------------------------------------------- LTP
    def fetch_ltp(self, instrument_keys: list):
        """Returns ({instrument_key: ltp}, None) or (None, error_str)."""
        if not instrument_keys:
            return {}, None
        joined = ",".join(instrument_keys)
        url = f"{BASE_V2}/market-quote/ltp"
        try:
            resp = requests.get(url, headers=self.headers,
                                 params={"instrument_key": joined}, timeout=10)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            data = resp.json().get("data", {})
            result = {}
            for v in data.values():
                ik = v.get("instrument_token") or v.get("instrument_key")
                ltp = v.get("last_price")
                if ik is not None and ltp is not None:
                    result[ik] = ltp
            return result, None
        except Exception as e:
            return None, str(e)

    # ---------------------------------------------------------- instrument search (header ticker)
    def search_instruments(self, query: str, records: int = 15):
        """GET /v2/instruments/search (Upstox, beta since Mar 2026): ([{"key", "symbol", "name", "segment",
        "type", "expiry"}], None) or (None, error). Options are left out (the ticker takes index / stock / future)."""
        try:
            resp = requests.get(f"{BASE_V2}/instruments/search", headers=self.headers,
                                params={"query": query[:50], "records": max(1, min(30, int(records)))}, timeout=10)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            out = []
            for v in resp.json().get("data") or []:
                if v.get("instrument_type") in ("CE", "PE") or not v.get("instrument_key"):
                    continue
                out.append({"key": v["instrument_key"], "symbol": v.get("trading_symbol") or v.get("name") or "",
                            "name": v.get("name") or "", "segment": v.get("segment") or "",
                            "type": v.get("instrument_type") or "", "expiry": v.get("expiry") or ""})
            return out, None
        except Exception as e:
            return None, str(e)

    # ---------------------------------------------------------- full quote (LTP + net change)
    def fetch_quote(self, instrument_keys: list):
        """Full market quote (GET /v2/market-quote/quotes): {instrument_key: {"ltp", "net_change"}}, None
        or (None, error). net_change = LTP - the previous session's close (Upstox's own figure; before 09:15 and
        on holidays it is the last session's change)."""
        if not instrument_keys:
            return {}, None
        url = f"{BASE_V2}/market-quote/quotes"
        try:
            resp = requests.get(url, headers=self.headers,
                                params={"instrument_key": ",".join(instrument_keys)}, timeout=10)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            result = {}
            for v in (resp.json().get("data") or {}).values():
                ik = v.get("instrument_token") or v.get("instrument_key")
                if ik is not None and v.get("last_price") is not None:
                    result[ik] = {"ltp": v["last_price"], "net_change": v.get("net_change")}
            return result, None
        except Exception as e:
            return None, str(e)

    # ---------------------------------------------------------- expiries
    def fetch_option_expiries(self, underlying_key: str):
        """Returns (list_of_expiry_date_strings_ascending, None) or (None, error)."""
        url = f"{BASE_V2}/option/contract"
        try:
            resp = requests.get(url, headers=self.headers,
                                 params={"instrument_key": underlying_key}, timeout=10)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            contracts = resp.json().get("data", [])
            # Upstox can still list an expired series in the night after its expiry day (seen 9 Dec 2026:
            # the 8 Dec contracts at 00:00, so every option LTP of the day was read from dead contracts).
            today = datetime.now(IST).strftime("%Y-%m-%d")
            expiries = sorted({c["expiry"] for c in contracts if c.get("expiry") and c["expiry"] >= today})
            return expiries, None
        except Exception as e:
            return None, str(e)

    # ---------------------------------------------------------- option chain
    def fetch_option_chain(self, underlying_key: str, expiry_date: str):
        """
        Returns (chain, None) or (None, error). chain is a list of dicts:
        {strike_price, call_options: {market_data: {ltp,...}}, put_options: {...}}
        """
        url = f"{BASE_V2}/option/chain"
        try:
            resp = requests.get(
                url, headers=self.headers,
                params={"instrument_key": underlying_key, "expiry_date": expiry_date},
                timeout=10,
            )
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            return resp.json().get("data", []), None
        except Exception as e:
            return None, str(e)

    def fetch_ce_pe_ltp_for_strikes(self, underlying_key: str, expiry_date: str, strikes: list):
        """
        Filters the full option chain down to just the strikes we care about.
        Returns ({strike: {"CE": ltp_or_None, "PE": ltp_or_None}}, None) or (None, error).
        """
        chain, err = self.fetch_option_chain(underlying_key, expiry_date)
        if chain is None:
            return None, err

        wanted = set(strikes)
        result = {s: {"CE": None, "PE": None} for s in strikes}
        for row in chain:
            strike = row.get("strike_price")
            if strike is None or int(strike) not in wanted:
                continue
            strike = int(strike)
            ce = (row.get("call_options") or {}).get("market_data", {}) or {}
            pe = (row.get("put_options") or {}).get("market_data", {}) or {}
            result[strike]["CE"] = ce.get("ltp")
            result[strike]["PE"] = pe.get("ltp")
        return result, None

    # ---------------------------------------------------------- option contracts (for backtest)
    def fetch_option_contracts(self, underlying_key: str, expiry_date: str = None):
        """
        Returns (contracts, None) or (None, error). Each contract dict includes
        instrument_key, strike_price, expiry, instrument_type ('CE'/'PE').
        """
        url = f"{BASE_V2}/option/contract"
        params = {"instrument_key": underlying_key}
        if expiry_date:
            params["expiry_date"] = expiry_date
        try:
            resp = requests.get(url, headers=self.headers, params=params, timeout=10)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            return resp.json().get("data", []), None
        except Exception as e:
            return None, str(e)

    # ---------------------------------------------------------- minute candles (for backtest)

    def fetch_intraday_candles(self, instrument_key: str, interval_minutes: int = 5):
        """
        Today's N-minute candles (v3 intraday endpoint), including the one still
        forming. Returns (candles_oldest_first, None) or (None, error).
        Each candle: [timestamp, open, high, low, close, volume, oi].
        """
        encoded_key = quote(instrument_key, safe="")
        url = f"{BASE_V3}/historical-candle/intraday/{encoded_key}/minutes/{interval_minutes}"
        try:
            resp = requests.get(url, headers=self.headers, timeout=15)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            candles = resp.json().get("data", {}).get("candles", [])
            return sorted(candles, key=lambda c: c[0]), None
        except Exception as e:
            return None, str(e)

    def fetch_candles(self, instrument_key: str, date_str: str, interval_minutes: int = 5):
        """
        N-minute candles for ONE date (historical endpoint for past dates, intraday endpoint for
        today). Returns (candles_oldest_first, None) or (None, error). Each candle:
        [timestamp, open, high, low, close, volume, oi]. For today the list includes the candle
        still forming - the caller must ignore it.
        """
        encoded_key = quote(instrument_key, safe="")
        today_str = datetime.now(IST).strftime("%Y-%m-%d")
        if date_str == today_str:
            url = f"{BASE_V3}/historical-candle/intraday/{encoded_key}/minutes/{interval_minutes}"
        else:
            url = (f"{BASE_V3}/historical-candle/{encoded_key}/minutes/{interval_minutes}/"
                   f"{date_str}/{date_str}")
        try:
            resp = requests.get(url, headers=self.headers, timeout=15)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            candles = resp.json().get("data", {}).get("candles", [])
            return sorted(candles, key=lambda c: c[0]), None
        except Exception as e:
            return None, str(e)

    def fetch_close_before(self, instrument_key: str, date_str: str):
        """
        Close of the most recent COMPLETED daily candle dated strictly before date_str (looks
        back 10 days to cover weekends and holidays). Returns (close, None) or (None, error).
        """
        encoded_key = quote(instrument_key, safe="")
        from_date = (datetime.strptime(date_str, "%Y-%m-%d") - timedelta(days=10)).strftime("%Y-%m-%d")
        url = f"{BASE_V3}/historical-candle/{encoded_key}/days/1/{date_str}/{from_date}"
        try:
            resp = requests.get(url, headers=self.headers, timeout=15)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            candles = resp.json().get("data", {}).get("candles", [])
            for c in sorted(candles, key=lambda c: c[0], reverse=True):   # newest first
                if c[0][:10] < date_str:
                    return c[4], None
            return None, f"No completed daily candle found in the 10 days before {date_str}"
        except Exception as e:
            return None, str(e)

    def fetch_previous_day_close(self, instrument_key: str):
        """
        Close of the most recent COMPLETED daily candle, i.e. dated strictly before
        today. (Upstox can include today's still-forming candle as the newest row
        during market hours, so we skip it.) Looks back 7 days to cover weekends
        and holidays. Returns (close, None) or (None, error).
        """
        encoded_key = quote(instrument_key, safe="")
        now = datetime.now(IST)
        to_date = now.strftime("%Y-%m-%d")
        from_date = (now - timedelta(days=7)).strftime("%Y-%m-%d")
        url = f"{BASE_V3}/historical-candle/{encoded_key}/days/1/{to_date}/{from_date}"
        try:
            resp = requests.get(url, headers=self.headers, timeout=15)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            candles = resp.json().get("data", {}).get("candles", [])
            for c in sorted(candles, key=lambda c: c[0], reverse=True):  # newest first
                if c[0][:10] < to_date:
                    return c[4], None  # index 4 = close
            return None, "No completed daily candle found in the last 7 days"
        except Exception as e:
            return None, str(e)

    def fetch_daily_closes(self, instrument_key: str, days_back: int = 70):
        """
        [(date 'YYYY-MM-DD', close), ...] oldest first, COMPLETED daily candles only (dated before today), over
        the last `days_back` calendar days. Returns (list, None) or (None, error).
        """
        encoded_key = quote(instrument_key, safe="")
        now = datetime.now(IST)
        to_date = now.strftime("%Y-%m-%d")
        from_date = (now - timedelta(days=days_back)).strftime("%Y-%m-%d")
        url = f"{BASE_V3}/historical-candle/{encoded_key}/days/1/{to_date}/{from_date}"
        try:
            resp = requests.get(url, headers=self.headers, timeout=15)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            candles = resp.json().get("data", {}).get("candles", [])
            out = sorted((c[0][:10], c[4]) for c in candles if c[0][:10] < to_date)
            return out, None
        except Exception as e:
            return None, str(e)

    # ---------------------------------------------------------- OHLC quote (open / low / LTP in one call)
    def fetch_ohlc(self, instrument_keys: list, interval: str = "1d"):
        """Today's open/high/low and last price for several instruments in ONE call.
        Returns ({instrument_key: {"open", "high", "low", "ltp"}}, None) or (None, error)."""
        if not instrument_keys:
            return {}, None
        url = f"{BASE_V2}/market-quote/ohlc"
        try:
            resp = requests.get(url, headers=self.headers,
                                params={"instrument_key": ",".join(instrument_keys), "interval": interval}, timeout=5)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            out = {}
            for v in (resp.json().get("data") or {}).values():
                ik = v.get("instrument_token") or v.get("instrument_key")
                o = v.get("ohlc") or {}
                if ik:
                    out[ik] = {"open": o.get("open"), "high": o.get("high"), "low": o.get("low"),
                               "ltp": v.get("last_price")}
            return out, None
        except Exception as e:
            return None, str(e)

    # ---------------------------------------------------------- today's trades (fills)
    def fetch_trades_for_day(self):
        """Today's executed trades in this Upstox account. Returns (list, None) or (None, error).
        Each trade has instrument_token, transaction_type (BUY/SELL), quantity (units), average_price, ..."""
        url = f"{BASE_V2}/order/trades/get-trades-for-day"
        try:
            resp = requests.get(url, headers=self.headers, timeout=10)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            return resp.json().get("data") or [], None
        except Exception as e:
            return None, str(e)

    # ---------------------------------------------------------- today's orders (read only)
    def fetch_order_book(self):
        """Today's orders in this Upstox account (read only, no static IP needed). Returns (list, None) or
        (None, error). Each order has order_id, instrument_token, transaction_type, order_type, price, quantity,
        filled_quantity, average_price, status (open / complete / cancelled / rejected / ...), status_message,
        order_timestamp."""
        url = f"{BASE_V2}/order/retrieve-all"
        try:
            resp = requests.get(url, headers=self.headers, timeout=10)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:200]}"
            return resp.json().get("data") or [], None
        except Exception as e:
            return None, str(e)

    # ---------------------------------------------------------- account (read only, Dashboard)
    def fetch_funds(self):
        """Equity funds of this Upstox account (GET /v2/user/get-funds-and-margin; read only, no static IP).
        Returns ({available, used, payin}, None) or (None, error). Upstox switches the funds service off
        00:00-05:30 IST (UDAPI100072)."""
        url = f"{BASE_V2}/user/get-funds-and-margin"
        try:
            resp = requests.get(url, headers=self.headers, params={"segment": "SEC"}, timeout=10)
            if resp.status_code != 200:
                return None, _api_error(resp)
            eq = (resp.json().get("data") or {}).get("equity") or {}
            return {"available": _num(eq.get("available_margin")), "used": _num(eq.get("used_margin")),
                    "payin": _num(eq.get("payin_amount"))}, None
        except Exception as e:
            return None, str(e)

    def fetch_positions_pnl(self):
        """Today's P&L of every position in this Upstox account, as Upstox counts it (GET
        /v2/portfolio/short-term-positions, the sum of each position's `pnl`; also trades made outside this
        app). Returns ({pnl, realised, unrealised, n, open}, None) or (None, error)."""
        url = f"{BASE_V2}/portfolio/short-term-positions"
        try:
            resp = requests.get(url, headers=self.headers, timeout=10)
            if resp.status_code != 200:
                return None, _api_error(resp)
            rows = resp.json().get("data") or []
            out = {"pnl": 0.0, "realised": 0.0, "unrealised": 0.0, "n": len(rows), "open": 0}
            for r in rows:
                re_, un = _num(r.get("realised")) or 0.0, _num(r.get("unrealised")) or 0.0
                pnl = _num(r.get("pnl"))
                out["pnl"] += pnl if pnl is not None else re_ + un
                out["realised"] += re_
                out["unrealised"] += un
                out["open"] += 1 if int(_num(r.get("quantity")) or 0) != 0 else 0
            return {k: round(v, 2) if isinstance(v, float) else v for k, v in out.items()}, None
        except Exception as e:
            return None, str(e)

    # ---------------------------------------------------------- Trade P&L report (decision 85)
    def _pnl_get(self, path: str, params: dict):
        try:
            resp = requests.get(f"{BASE_V2}/trade/profit-loss/{path}", headers=self.headers, params=params,
                                timeout=20)
            if resp.status_code != 200:
                return None, _api_error(resp)
            return resp.json(), None
        except Exception as e:
            return None, str(e)

    def fetch_trade_pnl(self, date_from: str, date_to: str, segment: str = "FO"):
        """Upstox's own realised trade-wise P&L report (GET /v2/trade/profit-loss/data, read only, F&O by
        default) between two ISO dates, both included. A range over 1 April is split into financial years.
        Returns (rows, None) or (None, error). Each row: scrip_name, trade_type (OPT / FUT), quantity, buy_date,
        sell_date (dd-mm-yyyy), buy_average, sell_average, buy_amount, sell_amount."""
        rows = []
        for fy, a, b in _financial_years(date_from, date_to):
            base = {"segment": segment, "financial_year": fy, "from_date": _dmy(a), "to_date": _dmy(b)}
            meta, err = self._pnl_get("metadata", base)
            if err:
                return None, err
            m = (meta or {}).get("data") or {}
            size = int(_num(m.get("page_size_limit")) or 0) or 100
            page = 1
            while page <= 200:
                js, err = self._pnl_get("data", dict(base, page_number=page, page_size=size))
                if err:
                    return None, err
                got = (js or {}).get("data") or []
                rows.extend(got)
                if len(got) < size:
                    break
                page += 1
        return rows, None

    def fetch_trade_charges(self, date_from: str, date_to: str, segment: str = "FO"):
        """Total charges Upstox booked on the trades of the range (GET /v2/trade/profit-loss/charges: brokerage +
        taxes + exchange / clearing charges). Returns (total, None) or (None, error)."""
        total = 0.0
        for fy, a, b in _financial_years(date_from, date_to):
            js, err = self._pnl_get("charges", {"segment": segment, "financial_year": fy,
                                                "from_date": _dmy(a), "to_date": _dmy(b)})
            if err:
                return None, err
            total += _num((((js or {}).get("data") or {}).get("charges_breakdown") or {}).get("total")) or 0.0
        return round(total, 2), None


def _num(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _dmy(iso: str) -> str:
    return datetime.strptime(iso, "%Y-%m-%d").strftime("%d-%m-%Y")


def _financial_years(date_from: str, date_to: str) -> list:
    """[(fy "2526", from_iso, to_iso)] splitting the range at each 1 April (Upstox wants one financial year a call)."""
    a = datetime.strptime(date_from, "%Y-%m-%d").date()
    z = datetime.strptime(date_to, "%Y-%m-%d").date()
    out = []
    while a <= z:
        y = a.year if a.month >= 4 else a.year - 1
        end = min(z, datetime(y + 1, 3, 31).date())
        out.append((f"{y % 100:02d}{(y + 1) % 100:02d}", a.isoformat(), end.isoformat()))
        a = end + timedelta(days=1)
    return out


def _api_error(resp) -> str:
    """'UDAPI100072: The Funds service is accessible from 5:30 AM ...' from an Upstox error reply."""
    try:
        e = (resp.json().get("errors") or [{}])[0]
        if e.get("message"):
            return f"{e.get('errorCode') or ('HTTP ' + str(resp.status_code))}: {e['message']}"
    except Exception:
        pass
    return f"HTTP {resp.status_code}: {resp.text[:200]}"


def test_connection(access_token: str):
    """Quick sanity check the token works — hits the user profile endpoint."""
    url = f"{BASE_V2}/user/profile"
    headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
    try:
        resp = requests.get(url, headers=headers, timeout=10)
        if resp.status_code == 200:
            data = resp.json().get("data", {})
            return True, data.get("user_name", "Connected")
        return False, f"HTTP {resp.status_code}: {resp.text[:150]}"
    except Exception as e:
        return False, str(e)
