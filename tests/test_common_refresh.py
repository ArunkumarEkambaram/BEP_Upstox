"""Common price page refresh on a 5-minute clock grid (user, 9 Dec): 09:10, 09:15, ... (decision 72)."""
import unittest
from datetime import datetime

import bs_pages
import config
from market_utils import IST


def at(h, m, s=0):
    return datetime(2026, 12, 10, h, m, s, tzinfo=IST)


class NextSlotTest(unittest.TestCase):
    def test_grid(self):
        self.assertEqual(bs_pages.next_slot(at(9, 8), 300), at(9, 10))
        self.assertEqual(bs_pages.next_slot(at(9, 12, 30), 300), at(9, 15))
        self.assertEqual(bs_pages.next_slot(at(12, 44, 59), 300), at(12, 45))

    def test_on_the_slot_goes_to_the_next(self):
        self.assertEqual(bs_pages.next_slot(at(9, 15), 300), at(9, 20))

    def test_keeps_ist_and_day(self):
        n = bs_pages.next_slot(at(23, 58), 300)
        self.assertEqual((n.day, n.hour, n.minute), (11, 0, 0))
        self.assertEqual(n.utcoffset(), at(9, 0).utcoffset())

    def test_config(self):
        self.assertEqual(config.BS_COMMON_REFRESH_SECONDS, 300)
        self.assertEqual(config.BS_REFRESH_SECONDS, 5)           # Strike calculator unchanged


if __name__ == "__main__":
    unittest.main()
