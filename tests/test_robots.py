"""Живой robots.txt: поиск открыт, роботы обучения ИИ закрыты.

На стенде сайт закрыт целиком, поэтому живой вариант проверяется только здесь.
"""

import sys
import unittest
from pathlib import Path
from urllib.robotparser import RobotFileParser

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.robots import AI_TRAINING_BOTS, robots_txt  # noqa: E402

САЙТ = "https://erekshe.kz"
ПОИСК = (
    "Googlebot", "Googlebot-Image", "Google-Extended", "Bingbot", "YandexBot",
    "Applebot", "DuckDuckBot", "OAI-SearchBot", "ChatGPT-User",
    "Claude-SearchBot", "Claude-User", "PerplexityBot", "Perplexity-User",
    "meta-webindexer", "facebookexternalhit", "Amzn-SearchBot",
)


class RobotsTest(unittest.TestCase):
    def setUp(self):
        self.текст = robots_txt(САЙТ, closed=False)
        self.правила = RobotFileParser()
        self.правила.parse(self.текст.splitlines())

    def test_поиск_открыт(self):
        for робот in ПОИСК:
            for путь in ("/", "/kk/", "/providers/5", "/sitemap.xml"):
                self.assertTrue(self.правила.can_fetch(робот, САЙТ + путь), (робот, путь))

    def test_служебное_закрыто_всем(self):
        for робот in ПОИСК:
            for путь in ("/admin", "/go/whatsapp/5", "/kk/go/whatsapp/5", "/ad/x"):
                self.assertFalse(self.правила.can_fetch(робот, САЙТ + путь), (робот, путь))

    def test_обучение_ии_закрыто(self):
        self.assertIn("GPTBot", AI_TRAINING_BOTS)
        for робот in AI_TRAINING_BOTS:
            for путь in ("/", "/kk/", "/providers/5"):
                self.assertFalse(self.правила.can_fetch(робот, САЙТ + путь), (робот, путь))

    def test_карта_сайта_на_месте(self):
        self.assertIn("Sitemap: https://erekshe.kz/sitemap.xml\n", self.текст)

    def test_стенд_закрыт_целиком(self):
        self.assertEqual(robots_txt(САЙТ, closed=True), "User-agent: *\nDisallow: /\n")


if __name__ == "__main__":
    unittest.main()
