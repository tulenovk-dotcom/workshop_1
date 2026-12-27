"""Личная ссылка для фото и документов (app/card_files.py).

Проверяется весь путь: администратор создал ссылку, специалист прислал
файлы, на сайте их ещё нет, администратор принял или отклонил.
Без пакета `httpx` (нужен только тестам) проверки страниц пропускаются.
"""

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_папка = tempfile.TemporaryDirectory()
os.environ.setdefault("UPLOAD_DIR", str(Path(_папка.name) / "uploads"))

from app import card_files, crud, database, documents, push  # noqa: E402

try:
    from fastapi.testclient import TestClient
    from app import main
except (ImportError, RuntimeError):
    TestClient = main = None

JPG = b"\xff\xd8\xff" + b"0" * 50
PDF = b"%PDF-1.4 " + b"0" * 50


@unittest.skipUnless(TestClient, "нет пакета httpx")
class ЛичнаяСсылка(unittest.TestCase):
    def setUp(self):
        папка = tempfile.TemporaryDirectory()
        self.addCleanup(папка.cleanup)
        корень = Path(папка.name)
        self.загрузки = корень / "uploads"
        self.закрытая = корень / "documents"
        for подмена in (
            mock.patch.object(database, "DB_PATH", корень / "t.db"),
            mock.patch.object(documents, "DOCS_DIR", self.закрытая),
            mock.patch.object(main, "UPLOAD_DIR", self.загрузки),
            mock.patch.object(main, "ADMIN_LOGIN", "a"),
            mock.patch.object(main, "ADMIN_PASSWORD", "b"),
            mock.patch.object(main, "ADMIN_ENABLED", True),
            mock.patch.object(push, "notify"),
        ):
            подмена.start()
            self.addCleanup(подмена.stop)
        for счётчик in (main.files_limiter, main.wrong_code_limiter):
            счётчик._hits.clear()
        database.init_db()
        with database.db_session() as conn:
            for имя in ("Айгуль", "Чужая"):
                conn.execute(
                    "INSERT INTO providers (provider_type, name, city, whatsapp, created_at)"
                    " VALUES ('specialist', ?, 'Алматы', '+7 701 111 22 33', '2026-12-12')",
                    (имя,),
                )
            card_files.create_link(conn, 1, "2026-12-27", "k" * 32)
        self.адрес = "/files/" + "k" * 32
        self.гость = TestClient(main.app, follow_redirects=False)
        self.админ = TestClient(main.app, follow_redirects=False)
        ответ = self.админ.post("/admin/login", data={"login": "a", "password": "b"})
        self.assertEqual(ответ.status_code, 303)

    def послать(self, файлы, согласие="1", адрес=None):
        return self.гость.post(
            адрес or self.адрес, files=файлы, data={"consent": согласие} if согласие else {}
        )

    def ждут(self, карточка=1):
        with database.db_session() as conn:
            return [dict(f) for f in card_files.waiting(conn, карточка)]

    def карточка(self):
        with database.db_session() as conn:
            return dict(crud.get_provider(conn, 1)), crud.list_documents(conn, 1)

    def файлов(self):
        return len(list(self.закрытая.glob("*"))) if self.закрытая.exists() else 0

    def test_страница_открывается_на_двух_языках_и_закрыта_от_поиска(self):
        for адрес, слово in ((self.адрес, "Отправить на проверку"),
                             ("/kk" + self.адрес, "Тексеруге жіберу")):
            ответ = self.гость.get(адрес)
            self.assertEqual(ответ.status_code, 200)
            self.assertIn(слово, ответ.text)
            self.assertIn("noindex", ответ.headers["x-robots-tag"])
            self.assertEqual(ответ.headers["referrer-policy"], "no-referrer")
            self.assertNotIn("111 22 33", ответ.text)
        with database.db_session() as conn:
            n = conn.execute("SELECT COUNT(*) FROM visit_log").fetchone()[0]
        self.assertEqual(n, 0)

    def test_присланное_не_видно_на_сайте_до_проверки(self):
        ответ = self.послать([("logo", ("я.jpg", JPG)), ("documents", ("диплом.pdf", PDF))])
        self.assertEqual(ответ.status_code, 303)
        self.assertEqual([f["kind"] for f in self.ждут()], ["photo", "document"])
        карточка, документы = self.карточка()
        self.assertEqual(карточка["logo_path"], "")
        self.assertEqual(len(документы), 0)
        self.assertFalse(self.загрузки.exists() and any(self.загрузки.iterdir()))
        with database.db_session() as conn:
            self.assertEqual(crud.waiting_count(conn), 2)
            self.assertIsNotNone(crud.get_consent(conn, "card_files", 1))

    def test_приняли_фото_и_документ(self):
        self.послать([("logo", ("я.jpg", JPG)), ("documents", ("диплом.pdf", PDF))])
        for файл in self.ждут():
            ответ = self.админ.get(f"/admin/files/{файл['id']}/file")
            self.assertEqual(ответ.status_code, 200)
            for _ in range(2):  # двойное нажатие второго документа не заводит
                self.админ.post(f"/admin/files/{файл['id']}/accept")
        карточка, документы = self.карточка()
        имя = карточка["logo_path"].rsplit("/", 1)[-1]
        self.assertEqual((self.загрузки / имя).read_bytes(), JPG)
        self.assertEqual([d["status"] for d in документы], ["checked"])
        self.assertIsNotNone(documents.document_path(документы[0]["file_name"]))
        self.assertEqual(self.ждут(), [])
        self.assertEqual(self.файлов(), 1)

    def test_отклонили_файл_стёрт(self):
        self.послать([("documents", ("диплом.pdf", PDF))])
        self.админ.post(f"/admin/files/{self.ждут()[0]['id']}/reject")
        self.assertEqual((self.ждут(), self.файлов()), ([], 0))
        self.assertEqual(len(self.карточка()[1]), 0)

    def test_без_входа_файл_не_открыть_и_не_принять(self):
        self.послать([("logo", ("я.jpg", JPG))])
        n = self.ждут()[0]["id"]
        self.assertEqual(self.гость.get(f"/admin/files/{n}/file").status_code, 303)
        self.гость.post(f"/admin/files/{n}/accept")
        self.гость.post("/admin/providers/1/files-link")
        self.assertEqual(self.карточка()[0]["logo_path"], "")
        self.assertEqual(self.гость.get(self.адрес).status_code, 200)

    def test_новое_фото_заменяет_непроверенное(self):
        self.послать([("logo", ("1.jpg", JPG))])
        self.послать([("logo", ("2.jpg", JPG))])
        self.assertEqual([f["original_name"] for f in self.ждут()], ["2.jpg"])
        self.assertEqual(self.файлов(), 1)

    def test_ошибки_ничего_не_сохраняют(self):
        for файлы, согласие, текст in (
            ([], "1", "Выберите фото или документ"),
            ([("logo", ("x.jpg", b"<html>"))], "1", "Фото не принято"),
            ([("logo", ("x.pdf", PDF))], "1", "Фото не принято"),
            ([("documents", ("x.pdf", b"MZ"))], "1", "Документ не принят"),
            ([("logo", ("x.jpg", JPG))], "", "Отметьте согласие"),
            ([("documents", ("x.pdf", PDF))] * 6, "1", "не больше пяти"),
        ):
            with self.subTest(текст=текст):
                self.assertIn(текст, self.послать(файлы, согласие).text)
        self.assertEqual((self.ждут(), self.файлов()), ([], 0))

    def test_больше_пяти_документов_не_ждут(self):
        self.послать([("documents", ("x.pdf", PDF))] * 5)
        self.assertIn("не больше пяти", self.послать([("documents", ("x.pdf", PDF))]).text)
        self.assertEqual(len(self.ждут()), 5)

    def test_смена_ссылки_закрывает_старую(self):
        self.админ.post("/admin/providers/1/files-link")
        self.assertEqual(self.гость.get(self.адрес).status_code, 404)
        страница = self.админ.get("/admin/providers/1/edit").text
        код = re.search(r"/files/([\w-]{32})", страница).group(1)
        self.assertEqual(self.гость.get("/files/" + код).status_code, 200)

    def test_неверный_код_и_перебор(self):
        коды = [self.гость.get(f"/files/{'x' * 30}{n:02}").status_code for n in range(22)]
        self.assertEqual((коды[0], коды[-1]), (404, 429))
        self.assertEqual(self.послать([("logo", ("x.jpg", JPG))], адрес="/files/нет").status_code, 429)
        self.assertEqual(self.гость.get(self.адрес).status_code, 200)

    def test_частые_отправки_останавливаются(self):
        for _ in range(10):
            self.послать([("logo", ("x.jpg", JPG))])
        self.assertEqual(self.послать([("logo", ("x.jpg", JPG))]).status_code, 429)

    def test_удалили_карточку_файлы_стёрты(self):
        self.послать([("logo", ("я.jpg", JPG))])
        self.админ.post("/admin/providers/1/delete")
        self.assertEqual(self.файлов(), 0)
        self.assertEqual(self.гость.get(self.адрес).status_code, 404)

    def test_видно_в_админке(self):
        self.послать([("documents", ("диплом.pdf", PDF))])
        self.assertIn("Файлы от специалистов (1)", self.админ.get("/admin").text)
        self.assertIn("Принять, поставить значок", self.админ.get("/admin/providers/1/edit").text)


if __name__ == "__main__":
    unittest.main()
