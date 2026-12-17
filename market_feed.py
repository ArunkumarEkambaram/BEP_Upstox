"""
market_feed.py - Upstox market data feed V3 (WebSocket) for the option LTPs (user, 1 Dec 2026).

Why: a CANDLE SL waited ~15 s for Upstox to publish the closing minute through the REST candle API (1 Dec:
26100PE, 5-min close 95.45 < 100 at 09:40:00, exit requested 09:40:15). The feed pushes every trade, so the app
knows the last trade before a candle boundary about 1 s after it.

What it does:
  - one WebSocket connection (read-only, no static IP), mode "ltpc" (LTP, last trade time, last qty, close),
    for the option keys the engine asks for (set_keys); subscribe / unsubscribe follow the set;
  - ltp(key) = the latest LTP while the feed is live (the engine falls back to the 2 s REST LTP otherwise);
  - close_at(key, boundary) = the last trade BEFORE the boundary (a candle close), decided once a trade at or
    after the boundary has come in or FEED_CLOSE_GRACE_SEC after the boundary;
  - reconnects with a back-off; on every disconnect the stored ticks are dropped (a close is only given when
    the connection saw the whole time up to the boundary).

The feed messages are protobuf (MarketDataFeedV3.proto). Only the few fields needed are read with a small
wire-format decoder below, so no protobuf package or generated code is needed:

  message FeedResponse { Type type = 1; map<string, Feed> feeds = 2; int64 currentTs = 3; MarketInfo marketInfo = 4; }
  message Feed { oneof FeedUnion { LTPC ltpc = 1; FullFeed fullFeed = 2; FirstLevelWithGreeks firstLevelWithGreeks = 3; }
                 RequestMode requestMode = 4; }
  message FullFeed { oneof FullFeedUnion { MarketFullFeed marketFF = 1; IndexFullFeed indexFF = 2; } }
  message MarketFullFeed { LTPC ltpc = 1; ... }   message IndexFullFeed { LTPC ltpc = 1; ... }
  message FirstLevelWithGreeks { LTPC ltpc = 1; ... }
  message LTPC { double ltp = 1; int64 ltt = 2; int64 ltq = 3; double cp = 4; }   (ltt = epoch milliseconds)

No NiceGUI here: the engine starts run() as an asyncio task and reads the state.
"""
import asyncio
import json
import struct
import time
import uuid
from collections import deque

import requests

AUTHORIZE_URL = "https://api.upstox.com/v3/feed/market-data-feed/authorize"
KEEP_SEC = 400            # ticks kept per key (> the longest candle, 5 min); the newest one is always kept
BACKOFF = (1, 2, 5, 10, 30)


# ---------------------------------------------------------------------------------------------- protobuf decoding
def _varint(buf, i):
    shift = result = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7
        if shift > 70:
            raise ValueError("bad varint")


def _fields(buf):
    """Yields (field number, wire type, value) of one message; value = int (varint / fixed) or bytes."""
    i, n = 0, len(buf)
    while i < n:
        key, i = _varint(buf, i)
        num, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(buf, i)
        elif wt == 1:
            v, i = buf[i:i + 8], i + 8
        elif wt == 2:
            ln, i = _varint(buf, i)
            v, i = buf[i:i + ln], i + ln
        elif wt == 5:
            v, i = buf[i:i + 4], i + 4
        else:
            raise ValueError(f"wire type {wt}")
        yield num, wt, v


def _ltpc(buf) -> dict:
    out = {}
    for num, wt, v in _fields(buf):
        if num == 1 and wt == 1:
            out["ltp"] = struct.unpack("<d", v)[0]
        elif num == 2 and wt == 0:
            out["ltt"] = v - (1 << 64) if v >= 1 << 63 else v
        elif num == 4 and wt == 1:
            out["cp"] = struct.unpack("<d", v)[0]
    return out


def _first_ltpc(buf):
    """The LTPC (field 1) inside MarketFullFeed / IndexFullFeed / FirstLevelWithGreeks."""
    for num, wt, v in _fields(buf):
        if num == 1 and wt == 2:
            return _ltpc(v)
    return None


def _feed(buf):
    for num, wt, v in _fields(buf):
        if wt != 2:
            continue
        if num == 1:                                       # ltpc
            return _ltpc(v)
        if num == 2:                                       # fullFeed -> marketFF / indexFF -> ltpc
            for n2, w2, v2 in _fields(v):
                if n2 in (1, 2) and w2 == 2:
                    return _first_ltpc(v2)
        if num == 3:                                       # firstLevelWithGreeks -> ltpc
            return _first_ltpc(v)
    return None


def decode(buf: bytes) -> dict:
    """FeedResponse -> {"type": int, "ts": ms, "ltpc": {instrument_key: {"ltp", "ltt", "cp"}}}."""
    out = {"type": 0, "ts": 0, "ltpc": {}}
    for num, wt, v in _fields(buf):
        if num == 1 and wt == 0:
            out["type"] = v
        elif num == 3 and wt == 0:
            out["ts"] = v
        elif num == 2 and wt == 2:                         # map entry: key = 1 (string), value = 2 (Feed)
            key, feed = None, None
            for n2, w2, v2 in _fields(v):
                if n2 == 1 and w2 == 2:
                    key = v2.decode("utf-8", "replace")
                elif n2 == 2 and w2 == 2:
                    feed = _feed(v2)
            if key and feed and feed.get("ltp") is not None:
                out["ltpc"][key] = feed
    return out


# ---------------------------------------------------------------------------------------------- tick store
class TickStore:
    """Per instrument key: the recent trades (ltt ms, ltp) and when this connection first saw the key."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.data = {}                                     # key -> {"since": s, "at": s, "ticks": deque[(ltt, ltp)]}

    def clear(self):
        self.data = {}

    def drop(self, keys):
        """Forgets keys no longer subscribed: a key that comes back later starts fresh (no old LTP, and no candle
        close for a time this connection did not watch it; decision 41)."""
        for k in keys:
            self.data.pop(k, None)

    def add(self, key, ltp, ltt, now=None):
        now = self.clock() if now is None else now
        d = self.data.get(key)
        if d is None:
            d = self.data[key] = {"since": now, "at": now, "ticks": deque()}
        d["at"] = now
        ticks = d["ticks"]
        ltt = int(ltt or 0) or int(now * 1000)
        if ticks and ltt < ticks[-1][0]:
            return                                         # an older trade than the one kept: ignore
        if ticks and ltt == ticks[-1][0]:
            ticks[-1] = (ltt, float(ltp))
        else:
            ticks.append((ltt, float(ltp)))
        while len(ticks) > 1 and ticks[0][0] < ltt - KEEP_SEC * 1000:
            ticks.popleft()

    def ltp(self, key):
        d = self.data.get(key)
        return d["ticks"][-1][1] if d and d["ticks"] else None

    def since(self, key, after_ms):
        """Trades of `key` after `after_ms` (ltt, epoch ms), oldest first: [(ltt, ltp)]."""
        d = self.data.get(key)
        if not d:
            return []
        return [(t, p) for t, p in d["ticks"] if t > after_ms]

    def last_ltt(self, key):
        d = self.data.get(key)
        return d["ticks"][-1][0] if d and d["ticks"] else None

    def close_at(self, key, boundary: float, grace: float, now=None):
        """The last trade before `boundary` (epoch seconds). Returns ("ok", price), ("wait", None) until it can be
        known, or ("none", None) when this connection did not see the time before the boundary."""
        now = self.clock() if now is None else now
        d = self.data.get(key)
        if not d or not d["ticks"] or d["since"] > boundary:
            return "none", None
        b_ms = boundary * 1000
        ticks = d["ticks"]
        if ticks[-1][0] < b_ms and now < boundary + grace:
            return "wait", None                            # no trade after the boundary yet: give it the grace
        for ltt, ltp in reversed(ticks):
            if ltt < b_ms:
                return "ok", ltp
        return "none", None                                # only trades after the boundary are kept


# ---------------------------------------------------------------------------------------------- the connection
class MarketFeed:
    def __init__(self, log=print, clock=time.time, grace=1.0, stale=15.0):
        self.log = log
        self.clock = clock
        self.grace = float(grace)
        self.stale = float(stale)
        self.store = TickStore(clock)
        self.token = ""
        self.want = set()                                  # keys the engine wants
        self.subscribed = set()
        self.connected = False
        self.last_msg = 0.0
        self.task = None
        self.ws = None
        self.error = ""
        self.since = None                                  # this connection's start (epoch s)
        self._stop = False
        self._fails = 0
        self.on_ticks = None                               # optional: called with the keys of every message's trades

    # ---- engine side
    def set_token(self, token: str):
        if token != self.token:
            self.token = token or ""
            self.restart()

    def set_keys(self, keys):
        self.want = {k for k in keys if k}

    def live(self) -> bool:
        return self.connected and self.clock() - self.last_msg <= self.stale

    def ltp(self, key):
        return self.store.ltp(key) if self.live() else None

    def ticks_since(self, key, after_ms):
        """Every trade of `key` after `after_ms` while the feed is live (Dry run fills, decision 38), else []."""
        return self.store.since(key, after_ms) if self.live() else []

    def last_ltt(self, key):
        return self.store.last_ltt(key) if self.live() else None

    def close_at(self, key, boundary: float):
        if not self.live():
            return "none", None
        return self.store.close_at(key, boundary, self.grace)

    def status_text(self) -> str:
        if self.live():
            return f"live feed · {len(self.subscribed)} options"
        if self.task and not self.task.done():
            return "feed connecting" + (f" ({self.error})" if self.error else "")
        return "feed off" + (f" ({self.error})" if self.error else "")

    def ensure(self, on: bool):
        """Starts / stops the connection task (call from the event loop)."""
        running = self.task is not None and not self.task.done()
        if on and not running and self.token:
            self._stop = False
            self.task = asyncio.get_running_loop().create_task(self.run())
        elif not on and running:
            self.stop()

    def stop(self):
        self._stop = True
        if self.task and not self.task.done():
            self.task.cancel()
        self.task = None
        self._down()

    def restart(self):
        running = self.task is not None and not self.task.done()
        if running:
            self.stop()

    # ---- connection
    def _down(self):
        if self.connected:
            self.log("Live feed disconnected: LTPs from the 2 s Upstox call until it is back.")
        self.connected = False
        self.subscribed = set()
        self.store.clear()
        self.ws = None

    def _authorize(self):
        r = requests.get(AUTHORIZE_URL, headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"},
                         timeout=10)
        if r.status_code != 200:
            raise RuntimeError(f"authorize HTTP {r.status_code}: {r.text[:150]}")
        uri = ((r.json() or {}).get("data") or {}).get("authorized_redirect_uri")
        if not uri:
            raise RuntimeError("authorize: no URL in the answer")
        return uri

    @staticmethod
    def _msg(method, keys) -> bytes:
        return json.dumps({"guid": uuid.uuid4().hex[:20], "method": method,
                           "data": {"mode": "ltpc", "instrumentKeys": sorted(keys)}}).encode("utf-8")

    async def _sync_subs(self, ws):
        add, drop = self.want - self.subscribed, self.subscribed - self.want
        if drop:
            await ws.send(self._msg("unsub", drop))
            self.subscribed -= drop
            self.store.drop(drop)
        if add:
            await ws.send(self._msg("sub", add))
            self.subscribed |= add

    async def run(self):
        import websockets                                  # only needed while the feed runs
        while not self._stop:
            try:
                uri = await asyncio.to_thread(self._authorize)
                async with websockets.connect(uri, max_size=2 ** 22, ping_interval=20, open_timeout=15) as ws:
                    self.ws, self.connected, self.error = ws, True, ""
                    self.since = self.last_msg = self.clock()
                    self.subscribed = set()
                    self.log("Live feed connected (Upstox WebSocket): option LTPs and candle closes from the feed.")
                    self._fails = 0
                    await self._sync_subs(ws)
                    while not self._stop:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        except asyncio.TimeoutError:
                            await self._sync_subs(ws)
                            continue
                        now = self.clock()
                        self.last_msg = now
                        if isinstance(raw, (bytes, bytearray)):
                            try:
                                msg = decode(bytes(raw))
                            except (ValueError, IndexError, struct.error) as ex:
                                self.error = f"bad message: {ex}"
                                continue
                            for key, f in msg["ltpc"].items():
                                self.store.add(key, f["ltp"], f.get("ltt"), now)
                            if self.on_ticks and msg["ltpc"]:
                                try:
                                    self.on_ticks(list(msg["ltpc"]))
                                except Exception as ex:    # never break the feed for a listener's error
                                    self.error = f"on_ticks: {ex}"
                        await self._sync_subs(ws)
            except asyncio.CancelledError:
                break
            except Exception as ex:                          # network / auth: log once per streak, back off
                self.error = str(ex)[:160]
                if self._fails == 0:
                    self.log(f"Live feed error: {self.error} - retrying; LTPs from the 2 s Upstox call meanwhile.")
            self._down()
            if self._stop:
                break
            delay = BACKOFF[min(self._fails, len(BACKOFF) - 1)]
            self._fails += 1
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                break
        self._down()
