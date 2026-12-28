import unittest

from app.ratelimit import CONTACT_DAILY_CARDS, DailyCardLimiter, RateLimiter


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class RateLimiterTest(unittest.TestCase):
    def test_blocks_after_limit_and_recovers(self):
        clock = FakeClock()
        limiter = RateLimiter(3, 60, clock=clock)
        self.assertTrue(all(limiter.allow("a") for _ in range(3)))
        self.assertFalse(limiter.allow("a"))
        # Другой адрес не страдает.
        self.assertTrue(limiter.allow("b"))
        # Через минуту снова можно.
        clock.now = 61
        self.assertTrue(limiter.allow("a"))



class DailyCardLimiterTest(unittest.TestCase):
    def setUp(self):
        self.day = 1
        self.limiter = DailyCardLimiter(3, today=lambda: self.day)

    def open(self, ip, *cards):
        return [self.limiter.allow(ip, card) for card in cards]

    def test_limit_is_thirty(self):
        self.assertEqual(CONTACT_DAILY_CARDS, 30)

    def test_repeat_is_free_and_new_card_is_refused(self):
        self.assertEqual(self.open("1.1.1.1", 1, 1, 1, 2, 3), [True] * 5)
        self.assertEqual(self.open("1.1.1.1", 4), [False])
        # Уже открытые номера доступны и после предела.
        self.assertEqual(self.open("1.1.1.1", 1, 3), [True, True])
        # Другой адрес не страдает.
        self.assertEqual(self.open("2.2.2.2", 4), [True])

    def test_next_day_starts_again(self):
        self.open("1.1.1.1", 1, 2, 3)
        self.day = 2
        self.assertEqual(self.open("1.1.1.1", 4), [True])

    def test_ipv6_counts_whole_network(self):
        self.open("2a02:1:2:3::1", 1, 2)
        self.assertEqual(self.open("2a02:1:2:3:aaaa::9", 3, 4), [True, False])
        self.assertEqual(self.open("2a02:1:2:4::1", 4), [True])

    def test_odd_address_does_not_break(self):
        self.assertEqual(self.open("unknown", 1), [True])


if __name__ == "__main__":
    unittest.main()
