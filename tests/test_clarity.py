"""Проверки, какие страницы попадают в Microsoft Clarity.

Запуск из корня проекта:

    python3 -m unittest discover tests
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.clarity import RECORDED_TEMPLATES, should_record  # noqa: E402


class КакиеСтраницыЗаписываются(unittest.TestCase):
    def test_каталог_и_карточка_записываются(self):
        for template in ("index.html", "provider.html", "city.html"):
            self.assertTrue(should_record(template, "GET", "", False), template)

    def test_страницы_с_личными_данными_не_записываются(self):
        for template in (
            "application_form.html", "application_sent.html",
            "privacy_request.html", "privacy_request_sent.html",
            "podbor.html", "admin/login.html", "admin/application.html",
        ):
            self.assertFalse(should_record(template, "GET", "", False), template)

    def test_номер_поиск_и_администратор_не_записываются(self):
        self.assertFalse(should_record("provider.html", "POST", "", False))
        self.assertFalse(should_record("index.html", "GET", "Иванова", False))
        self.assertFalse(should_record("index.html", "GET", "", True))

    def test_все_шаблоны_из_списка_существуют(self):
        for template in RECORDED_TEMPLATES:
            self.assertTrue((ROOT / "app" / "templates" / template).is_file(), template)


if __name__ == "__main__":
    unittest.main()
