"""Уменьшенные копии логотипов: адреса, размер, поворот, стирание."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import thumbs  # noqa: E402

NAME = "0123456789abcdef.png"


class ThumbUrlTest(unittest.TestCase):
    def test_upload_goes_through_thumb(self):
        self.assertEqual(thumbs.thumb_url("/static/uploads/" + NAME), "/thumb/" + NAME)

    def test_other_paths_stay(self):
        for path in ("", "/static/demo/demo-center.png",
                     "/static/uploads/../secret.png", NAME):
            self.assertEqual(thumbs.thumb_url(path), path)


@unittest.skipIf(thumbs.Image is None, "нет Pillow")
class MakeThumbTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_big_picture_becomes_small(self):
        thumbs.Image.new("RGBA", (1200, 1600), (10, 90, 200, 0)).save(self.folder / NAME)
        with thumbs.Image.open(thumbs.make_thumb(self.folder, NAME)) as copy:
            self.assertEqual(copy.size, (360, 480))
            self.assertEqual(copy.mode, "RGBA")

    def test_phone_photo_is_turned(self):
        name = "0123456789abcdef.jpg"
        exif = thumbs.Image.Exif()
        exif[0x0112] = 6
        thumbs.Image.new("RGB", (800, 400)).save(self.folder / name, exif=exif)
        with thumbs.Image.open(thumbs.make_thumb(self.folder, name)) as copy:
            self.assertEqual(copy.size, (240, 480))

    def test_broken_or_foreign_file_gives_nothing(self):
        (self.folder / NAME).write_bytes(b"\x89PNG\r\n\x1a\nbroken")
        with self.assertLogs("app.thumbs", "WARNING"):
            self.assertIsNone(thumbs.make_thumb(self.folder, NAME))
        self.assertIsNone(thumbs.make_thumb(self.folder, "../" + NAME))
        self.assertEqual(list((self.folder / "thumbs").glob("*"))
                         if (self.folder / "thumbs").exists() else [], [])

    def test_removed_with_original(self):
        thumbs.Image.new("RGB", (50, 50)).save(self.folder / NAME)
        copy = thumbs.make_thumb(self.folder, NAME)
        thumbs.remove_thumb(self.folder, NAME)
        self.assertFalse(copy.exists())


if __name__ == "__main__":
    unittest.main()
