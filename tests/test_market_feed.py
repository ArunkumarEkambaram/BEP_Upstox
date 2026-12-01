"""Upstox WebSocket market feed (market_feed.py) and its use in the engine (user, 1 Dec: CANDLE SL ~1 s after
the close instead of ~15 s)."""
import asyncio
import json
import os
import struct
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import market_feed  # noqa: E402
import market_utils  # noqa: E402
import positions  # noqa: E402
from brokers import base as bk  # noqa: E402
from common_watch import CommonWatch  # noqa: E402

IST = market_utils.IST


# ---------------------------------------------------------------------------------------------- protobuf encoding
def _key(num, wt):
    return _vi((num << 3) | wt)


def _vi(v):
    out = bytearray()
    v &= (1 << 64) - 1
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _ld(num, payload):
    return _key(num, 2) + _vi(len(payload)) + payload


def ltpc(ltp, ltt, ltq=75, cp=100.0):
    return (_key(1, 1) + struct.pack("<d", ltp) + _key(2, 0) + _vi(ltt) + _key(3, 0) + _vi(ltq)
            + _key(4, 1) + struct.pack("<d", cp))


def response(feeds, typ=1, ts=1764563400000):
    body = _key(1, 0) + _vi(typ)
    for k, feed in feeds.items():
        body += _ld(2, _ld(1, k.encode()) + _ld(2, feed))
    return body + _key(3, 0) + _vi(ts)


def _pb_classes():
    """FeedResponse built from descriptors with the protobuf runtime (no protoc), to check the hand decoder
    against real protobuf encoding."""
    from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
    F = descriptor_pb2.FieldDescriptorProto
    fp = descriptor_pb2.FileDescriptorProto(name="feed_test.proto", package="t", syntax="proto3")

    def msg(name, fields, nested=None):
        m = fp.message_type.add(name=name)
        for fname, num, ftype, label, tname, oneof in fields:
            f = m.field.add(name=fname, number=num, type=ftype, label=label or F.LABEL_OPTIONAL)
            if tname:
                f.type_name = tname
            if oneof is not None:
                f.oneof_index = oneof
        for n in nested or []:
            m.oneof_decl.add(name=n)
        return m
    msg("LTPC", [("ltp", 1, F.TYPE_DOUBLE, 0, "", None), ("ltt", 2, F.TYPE_INT64, 0, "", None),
                 ("ltq", 3, F.TYPE_INT64, 0, "", None), ("cp", 4, F.TYPE_DOUBLE, 0, "", None)])
    msg("Greeks", [("delta", 1, F.TYPE_DOUBLE, 0, "", None), ("theta", 2, F.TYPE_DOUBLE, 0, "", None)])
    msg("MarketFullFeed", [("ltpc", 1, F.TYPE_MESSAGE, 0, ".t.LTPC", None),
                           ("optionGreeks", 3, F.TYPE_MESSAGE, 0, ".t.Greeks", None),
                           ("atp", 5, F.TYPE_DOUBLE, 0, "", None), ("vtt", 6, F.TYPE_INT64, 0, "", None)])
    msg("IndexFullFeed", [("ltpc", 1, F.TYPE_MESSAGE, 0, ".t.LTPC", None)])
    msg("FullFeed", [("marketFF", 1, F.TYPE_MESSAGE, 0, ".t.MarketFullFeed", 0),
                     ("indexFF", 2, F.TYPE_MESSAGE, 0, ".t.IndexFullFeed", 0)], ["u"])
    msg("FLG", [("ltpc", 1, F.TYPE_MESSAGE, 0, ".t.LTPC", None), ("oi", 5, F.TYPE_DOUBLE, 0, "", None)])
    msg("Feed", [("ltpc", 1, F.TYPE_MESSAGE, 0, ".t.LTPC", 0), ("fullFeed", 2, F.TYPE_MESSAGE, 0, ".t.FullFeed", 0),
                 ("firstLevelWithGreeks", 3, F.TYPE_MESSAGE, 0, ".t.FLG", 0),
                 ("requestMode", 4, F.TYPE_INT32, 0, "", None)], ["u"])
    fr = msg("FeedResponse", [("type", 1, F.TYPE_INT32, 0, "", None),
                              ("feeds", 2, F.TYPE_MESSAGE, F.LABEL_REPEATED, ".t.FeedResponse.FeedsEntry", None),
                              ("currentTs", 3, F.TYPE_INT64, 0, "", None)])
    entry = fr.nested_type.add(name="FeedsEntry")
    entry.options.map_entry = True
    entry.field.add(name="key", number=1, type=F.TYPE_STRING, label=F.LABEL_OPTIONAL)
    entry.field.add(name="value", number=2, type=F.TYPE_MESSAGE, label=F.LABEL_OPTIONAL, type_name=".t.Feed")
    pool = descriptor_pool.DescriptorPool()
    pool.Add(fp)
    return message_factory.GetMessageClass(pool.FindMessageTypeByName("t.FeedResponse"))


class DecodeTest(unittest.TestCase):
    def test_hand_encoded(self):
        raw = response({"NSE_FO|45450": _ld(1, ltpc(95.45, 1764563399900)),
                        "NSE_INDEX|Nifty 50": _ld(2, _ld(2, _ld(1, ltpc(26010.5, 1764563399000))))})
        msg = market_feed.decode(raw)
        self.assertEqual(msg["type"], 1)
        self.assertEqual(msg["ts"], 1764563400000)
        self.assertEqual(msg["ltpc"]["NSE_FO|45450"], {"ltp": 95.45, "ltt": 1764563399900, "cp": 100.0})
        self.assertAlmostEqual(msg["ltpc"]["NSE_INDEX|Nifty 50"]["ltp"], 26010.5)

    def test_against_protobuf_runtime(self):
        try:
            FeedResponse = _pb_classes()
        except ImportError:
            self.skipTest("protobuf not installed")
        m = FeedResponse(type=1, currentTs=1764563400123)
        m.feeds["NSE_FO|1"].ltpc.ltp, m.feeds["NSE_FO|1"].ltpc.ltt = 101.25, 1764563399500
        f2 = m.feeds["NSE_FO|2"].fullFeed.marketFF
        f2.ltpc.ltp, f2.ltpc.ltt, f2.atp, f2.vtt = 88.05, 1764563399600, 87.1, 123456
        f2.optionGreeks.delta = 0.43
        f3 = m.feeds["NSE_FO|3"].firstLevelWithGreeks
        f3.ltpc.ltp, f3.ltpc.ltt, f3.oi = 12.5, 1764563399700, 5.0
        m.feeds["NSE_FO|4"].requestMode = 2                       # no price: not reported
        msg = market_feed.decode(m.SerializeToString())
        self.assertEqual(msg["ts"], 1764563400123)
        self.assertEqual({k: (v["ltp"], v["ltt"]) for k, v in msg["ltpc"].items()},
                         {"NSE_FO|1": (101.25, 1764563399500), "NSE_FO|2": (88.05, 1764563399600),
                          "NSE_FO|3": (12.5, 1764563399700)})

    def test_market_info_only(self):
        self.assertEqual(market_feed.decode(_key(1, 0) + _vi(2) + _key(3, 0) + _vi(5))["ltpc"], {})

    def test_garbage_raises(self):
        with self.assertRaises((ValueError, IndexError, struct.error)):
            market_feed.decode(b"\x0f\xff")


class TickStoreTest(unittest.TestCase):
    B = 1764563400.0                                            # a candle boundary (epoch s)

    def store(self):
        s = market_feed.TickStore()
        s.add("k", 99.0, (self.B - 30) * 1000, now=self.B - 30)      # seen 30 s before the boundary
        s.add("k", 95.45, (self.B - 0.2) * 1000, now=self.B - 0.1)    # the last trade before it
        return s

    def test_waits_for_the_grace_then_ok(self):
        s = self.store()
        self.assertEqual(s.close_at("k", self.B, 1.0, now=self.B + 0.5), ("wait", None))
        self.assertEqual(s.close_at("k", self.B, 1.0, now=self.B + 1.0), ("ok", 95.45))

    def test_a_trade_after_the_boundary_decides_at_once(self):
        s = self.store()
        s.add("k", 97.0, (self.B + 0.1) * 1000, now=self.B + 0.3)
        self.assertEqual(s.close_at("k", self.B, 1.0, now=self.B + 0.3), ("ok", 95.45))
        self.assertEqual(s.ltp("k"), 97.0)

    def test_not_seen_before_the_boundary(self):
        s = market_feed.TickStore()
        s.add("k", 97.0, (self.B - 5) * 1000, now=self.B + 2)        # subscribed after the boundary
        self.assertEqual(s.close_at("k", self.B, 1.0, now=self.B + 3), ("none", None))
        self.assertEqual(s.close_at("x", self.B, 1.0, now=self.B + 3), ("none", None))

    def test_older_trade_ignored_and_old_ticks_pruned(self):
        s = self.store()
        s.add("k", 50.0, (self.B - 10) * 1000, now=self.B)            # out of order: ignored
        self.assertEqual(s.ltp("k"), 95.45)
        s.add("k", 96.0, (self.B + 1000) * 1000, now=self.B + 1000)
        self.assertEqual(len(s.data["k"]["ticks"]), 1)
        s.add("k", 96.5, 0, now=self.B + 1001)                        # no trade time: the receive time
        self.assertEqual(s.ltp("k"), 96.5)


class FeedConnectionTest(unittest.TestCase):
    """The real MarketFeed.run against a local WebSocket server: subscribe message, ticks, unsubscribe, the
    disconnect clearing the store."""

    def test_end_to_end(self):
        import websockets

        got = []
        b = 1764563400.0

        async def handler(ws):
            got.append(json.loads((await ws.recv()).decode()))
            await ws.send(response({"NSE_FO|1": _ld(1, ltpc(95.45, int((b - 1) * 1000)))}))
            await ws.send(response({"NSE_FO|1": _ld(1, ltpc(97.0, int((b + 0.2) * 1000)))}))
            got.append(json.loads((await ws.recv()).decode()))       # unsub after set_keys(empty)
            await asyncio.sleep(0.3)

        async def main():
            async with websockets.serve(handler, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                logs = []
                feed = market_feed.MarketFeed(logs.append, clock=lambda: b - 2)
                feed.token = "t"
                feed.set_keys({"NSE_FO|1"})
                with mock.patch.object(feed, "_authorize", lambda: f"ws://127.0.0.1:{port}"):
                    feed.ensure(True)
                    for _ in range(100):
                        await asyncio.sleep(0.02)
                        if feed.store.ltp("NSE_FO|1") == 97.0:
                            break
                    self.assertTrue(feed.live())
                    self.assertEqual(feed.ltp("NSE_FO|1"), 97.0)
                    self.assertEqual(feed.close_at("NSE_FO|1", b), ("ok", 95.45))
                    feed.set_keys(set())
                    for _ in range(100):
                        await asyncio.sleep(0.02)
                        if len(got) == 2:
                            break
                    for _ in range(100):                             # the server closes: disconnected
                        await asyncio.sleep(0.02)
                        if not feed.connected:
                            break
                    self.assertFalse(feed.connected)
                    self.assertIsNone(feed.store.ltp("NSE_FO|1"))
                    feed.stop()
                self.assertTrue(any("connected" in x for x in logs))
        asyncio.run(main())
        self.assertEqual(got[0]["method"], "sub")
        self.assertEqual(got[0]["data"], {"mode": "ltpc", "instrumentKeys": ["NSE_FO|1"]})
        self.assertEqual(got[1]["method"], "unsub")


class FakeFeed:
    def __init__(self, result):
        self.result, self.asked = result, []

    def close_at(self, key, boundary):
        self.asked.append((key, boundary))
        return self.result

    def ltp(self, key):
        return None

    def live(self):
        return True


class FakeClient:
    def __init__(self):
        self.calls = 0

    def fetch_intraday_candles(self, ik, minutes):
        self.calls += 1
        return [], None


class EngineFeedCandleTest(unittest.TestCase):
    """26100PE on 1 Dec: 5-min SL 'close below 100', the 09:35-09:40 candle closed 95.45."""

    def setUp(self):
        self.saved = config.BROKER_MODE
        config.BROKER_MODE = "dry"

    def tearDown(self):
        config.BROKER_MODE = self.saved

    def _engine(self, feed):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        st = {"mode": "dry", "fill": 106.65, "fill_time": "09:33:23", "fill_qty": 65, "closed": "", "exit_req": "",
              "ik": "NSE_FO|26100PE"}
        e.order_log = [{"id": 1, "index": "NIFTY", "strike": 26100, "opt": "PE", "status": "DRY RUN",
                        "time": "09:33:21", "bk": json.dumps(st),
                        "c_sl": json.dumps({"type": "CANDLE", "kind": "sl", "value": 100, "tf": 5, "custom": True})}]
        e.client, e.connected, e._fast_busy, e.monitors = FakeClient(), True, False, {}
        e.logs = []
        e.log = e.logs.append
        e.notify = lambda *a, **k: None
        e.bump = lambda *a: None
        e._rewrite_orders_file = lambda: None
        e.exits = []
        e._request_exit = lambda r, reason: e.exits.append(reason) or True
        e.feed = feed
        return e

    def _run(self, e, now):
        with mock.patch.object(engine_mod, "_now", lambda: now):
            asyncio.run(e.check_candle_rules_fast())

    B = IST.localize(datetime(2026, 12, 1, 9, 40))

    def test_exit_one_second_after_the_close(self):
        e = self._engine(FakeFeed(("ok", 95.45)))
        self._run(e, self.B + timedelta(seconds=1))
        self.assertEqual(e.exits, ["Custom candle SL (5m)"])
        self.assertEqual(e.client.calls, 0)                      # no REST candle call
        self.assertEqual(e.feed.asked[0], ("NSE_FO|26100PE", self.B.timestamp()))
        self.assertTrue(any("1 s after the close, live feed" in x for x in e.logs))
        self.assertIn("(95.45)", e.order_log[0]["detail"])

    def test_close_above_no_exit_one_look(self):
        e = self._engine(FakeFeed(("ok", 101.0)))
        self._run(e, self.B + timedelta(seconds=1))
        self._run(e, self.B + timedelta(seconds=3))
        self.assertEqual(e.exits, [])
        self.assertEqual(len(e.feed.asked), 1)

    def test_wait_then_no_rest_call(self):
        e = self._engine(FakeFeed(("wait", None)))
        self._run(e, self.B + timedelta(seconds=5))
        self.assertEqual((e.exits, e.client.calls), ([], 0))

    def test_feed_without_the_data_falls_back_to_rest(self):
        e = self._engine(FakeFeed(("none", None)))
        self._run(e, self.B + timedelta(seconds=1))
        self.assertEqual(e.client.calls, 0)                      # REST only from 3 s
        self._run(e, self.B + timedelta(seconds=4))
        self.assertEqual(e.client.calls, 1)


class FeedDueTest(unittest.TestCase):
    """feed_tick runs the round early only when something is due on the feed."""

    def setUp(self):
        self.saved = config.BROKER_MODE
        config.BROKER_MODE = "dry"

    def tearDown(self):
        config.BROKER_MODE = self.saved

    def test_candle_and_exit_due(self):
        feed = FakeFeed(("wait", None))
        e = EngineFeedCandleTest._engine(self, feed)
        e.watches, e._sec_done = {}, None
        e.active = lambda: []
        b = EngineFeedCandleTest.B
        self.assertIsNone(e._feed_due(b + timedelta(seconds=0.5)))           # close not known yet
        feed.result = ("ok", 95.45)
        self.assertEqual(e._feed_due(b + timedelta(seconds=1)), "candle")
        e.order_log[0]["_fast"] = {5: b.isoformat()}                         # already looked at
        self.assertIsNone(e._feed_due(b + timedelta(seconds=1.5)))
        st = json.loads(e.order_log[0]["bk"])
        st.update(sl_id="S", sl_trg=94.65, plan={})
        e.order_log[0]["bk"], e.order_log[0]["_bk"] = json.dumps(st), None
        feed.ltp = lambda key: 94.5                                          # paper SL-M hit on the feed LTP
        self.assertEqual(e._feed_due(b + timedelta(seconds=2)), "exit")


class ExitDueTest(unittest.TestCase):
    def st(self, **kw):
        s = positions.new_state("dry", "BEP-1", "k", 65, {"sl": {"type": "POINT", "value": 12},
                                                           "tgt": {"type": "POINT", "value": 50},
                                                           "trail": None}, 106.65)
        s.update({"entry_id": "E", "entry_st": bk.COMPLETE, "fill": 106.65, "fill_qty": 65, "high": 106.65,
                  "sl_id": "S", "sl_trg": 94.65, **kw})
        return s

    def test_cases(self):
        self.assertFalse(positions.exit_due(self.st(), 100.0))
        self.assertTrue(positions.exit_due(self.st(), 156.65))                  # target
        self.assertFalse(positions.exit_due(self.st(), 94.0))                   # Live: the exchange SL fills it
        self.assertTrue(positions.exit_due(self.st(), 94.0, paper=True))        # Dry run: paper SL fills now
        self.assertTrue(positions.exit_due(self.st(sl_id="", sl_trg=None), 94.0))   # no exchange SL yet
        self.assertFalse(positions.exit_due(self.st(exit_req="Target"), 160.0))  # already exiting
        self.assertFalse(positions.exit_due(self.st(), None))

    def test_paper_entries(self):
        s = positions.new_state("dry", "BEP-2", "k", 65, {}, 110.0, etype=bk.SL, eprice=119.0, etrig=118.0)
        s.update(entry_id="E", entry_st=bk.TRIGGER_PENDING)
        self.assertFalse(positions.exit_due(s, 117.0, paper=True))
        self.assertTrue(positions.exit_due(s, 118.2, paper=True))
        self.assertFalse(positions.exit_due(s, 118.2))                          # Live: the exchange does it


class SecCandleFeedTest(unittest.TestCase):
    """10 s Pair candle (Auto order, 09:15-09:30): the close comes from the feed when it has it."""

    def row(self):
        return {"id": 7, "kind": "pair", "status": "watching", "auto_open": True, "tf_sec": 10, "tf": 1,
                "ce_strike": 26000, "pe_strike": 26000, "ce_price": 100.0, "pe_price": 100.0, "buffer": 0,
                "legs": {"CE": {}, "PE": {}}, "op": {"opens": {"CE": 95, "PE": 105}, "case": "B", "src": "test"}}

    def test_feed_close_used_and_wait_defers(self):
        cw = CommonWatch.__new__(CommonWatch)
        r = self.row()
        t0 = IST.localize(datetime(2026, 12, 1, 9, 15, 0))
        seen = []
        cw._open_close = lambda row, closes, end, lt: seen.append(dict(closes))
        price = {"CE": 100.0, "PE": 100.0}
        lt = {"CE": 99.0, "PE": 99.0}
        cw._sec_candles(r, lt, price, t0 + timedelta(seconds=1), "09:15:01")       # candle 0 starts (full)
        cw._sec_candles(r, lt, price, t0 + timedelta(seconds=9), "09:15:09")
        res = cw._sec_candles(r, {"CE": 103.0, "PE": 98.0}, price, t0 + timedelta(seconds=10.4), "09:15:10",
                              close_of=lambda s, o, end: "wait")
        self.assertEqual(res, (None, False))
        self.assertEqual(seen, [])
        cw._sec_candles(r, {"CE": 103.0, "PE": 98.0}, price, t0 + timedelta(seconds=11), "09:15:11",
                        close_of=lambda s, o, end: {"CE": 101.5, "PE": 97.0}[o])
        self.assertEqual(seen, [{"CE": 101.5, "PE": 97.0}])                       # not the 99.0 read at :09


if __name__ == "__main__":
    unittest.main()
