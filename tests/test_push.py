"""Проверки уведомлений и кружка на ярлыке админки (app/push.py).

В сеть тест не выходит. Шифрование сверяется с примером из RFC 8291: если
оно разойдётся со стандартом, телефон молча отбросит уведомление, и по сайту
этого будет не видно. Без пакета `cryptography` эти проверки пропускаются.
"""

import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import crud, database, push  # noqa: E402

АДРЕС = "https://web.push.apple.com/QGuQyavXutnMH"
P256DH = ("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcx"
          "aOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4")
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"

нужен_пакет = unittest.skipUnless(push.is_available(), "нет пакета cryptography")


class СвояБаза(unittest.TestCase):
    def setUp(self):
        папка = tempfile.TemporaryDirectory()
        self.addCleanup(папка.cleanup)
        подмена = mock.patch.object(database, "DB_PATH", Path(папка.name) / "t.db")
        подмена.start()
        self.addCleanup(подмена.stop)
        database.init_db()


class Подписка(unittest.TestCase):
    def test_настоящая_подходит(self):
        self.assertTrue(push.valid_subscription(АДРЕС, P256DH, AUTH))

    def test_чужие_адреса_не_принимаются(self):
        for адрес in (
            "http://web.push.apple.com/x", "https://127.0.0.1/x",
            "https://web.push.apple.com.example.com/x", "https://evilpush.apple.com/x",
            "https://web.push.apple.com:8000/x", "https://web.push.apple.com:порт/x",
            "https://example.com/?web.push.apple.com", "", None,
        ):
            with self.subTest(адрес=адрес):
                self.assertFalse(push.valid_subscription(адрес, P256DH, AUTH))

    def test_кривые_ключи_не_принимаются(self):
        self.assertFalse(push.valid_subscription(АДРЕС, "коротко", AUTH))
        self.assertFalse(push.valid_subscription(АДРЕС, P256DH, None))


@нужен_пакет
class Шифрование(СвояБаза):
    def test_совпадает_с_примером_из_стандарта(self):
        """RFC 8291, раздел 5 и приложение A."""
        from cryptography.hazmat.primitives.asymmetric import ec
        число = int.from_bytes(
            push.unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big")
        тело = push.encrypt(
            b"When I grow up, I want to be a watermelon", P256DH, AUTH,
            salt=push.unb64("DGv6ra1nlYgDCS1FRnbzlw"),
            sender=ec.derive_private_key(число, ec.SECP256R1()),
        )
        self.assertEqual(push.b64(тело), (
            "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
            "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
            "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"))

    def test_подпись_сервера_проверяется_его_ключом(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec, utils
        заголовок = push.authorization(АДРЕС, "https://erekshe.kz", now=1000)
        жетон, ключ = заголовок[len("vapid t="):].split(", k=")
        self.assertEqual(ключ, push.public_key())
        текст, подпись = жетон.rsplit(".", 1)
        байты = push.unb64(подпись)
        push.server_key().public_key().verify(
            utils.encode_dss_signature(
                int.from_bytes(байты[:32], "big"), int.from_bytes(байты[32:], "big")),
            текст.encode(), ec.ECDSA(hashes.SHA256()))
        данные = json.loads(push.unb64(текст.split(".")[1]))
        self.assertEqual(данные["aud"], "https://web.push.apple.com")
        self.assertLessEqual(данные["exp"] - 1000, 24 * 60 * 60)


class Отправка(СвояБаза):
    def setUp(self):
        super().setUp()
        with database.db_session() as conn:
            crud.save_push_subscription(conn, АДРЕС, P256DH, AUTH)
            crud.save_push_subscription(conn, АДРЕС, P256DH, AUTH)

    def подписки(self):
        with database.db_session() as conn:
            return len(crud.push_subscriptions(conn))

    def test_повторная_подписка_не_двоится(self):
        self.assertEqual(self.подписки(), 1)

    def test_пропавшая_подписка_убирается(self):
        with mock.patch.object(push, "send", return_value=(False, 410)):
            self.assertEqual(push.send_all("review", "https://erekshe.kz"), 0)
        self.assertEqual(self.подписки(), 0)

    def test_временный_сбой_подписку_не_трогает(self):
        with mock.patch.object(push, "send", return_value=(False, 0)):
            push.send_all("review", "https://erekshe.kz")
        self.assertEqual(self.подписки(), 1)

    def test_только_на_одно_устройство(self):
        with mock.patch.object(push, "send", return_value=(True, 201)) as send:
            self.assertEqual(push.send_all("test", "x", only="другое"), 0)
            send.assert_not_called()
            self.assertEqual(push.send_all("test", "x", only=АДРЕС), 1)

    @нужен_пакет
    def test_обрыв_и_отказ_не_выпускают_исключение(self):
        with database.db_session() as conn:
            подписка = crud.push_subscriptions(conn)[0]
        отказ = urllib.error.HTTPError(АДРЕС, 410, "Gone", {}, None)
        for ошибка, код in ((OSError("сеть"), 0), (отказ, 410)):
            with mock.patch.object(push._opener, "open", side_effect=ошибка):
                self.assertEqual(
                    push.send(подписка, push.message("test", 1), "x"), (False, код))


class Текст(unittest.TestCase):
    def test_число_и_строка_совпадают(self):
        self.assertEqual(push.message("application", 3), {
            "title": "Новая заявка", "body": "Ждут проверки: 3", "count": 3})
        self.assertEqual(push.message("test", 0)["body"], "Всё проверено.")


if __name__ == "__main__":
    unittest.main()
