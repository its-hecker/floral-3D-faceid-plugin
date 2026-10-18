# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import face_callback


class FaceCallbackTests(unittest.TestCase):
    def test_preserves_customizations_newlines_and_repeat(self):
        original = ("// local edit\n" + face_callback.ORIGINAL_METHOD + "// after\n").replace("\n", "\r\n").encode()
        fixed = face_callback.transform(original)
        self.assertEqual(fixed, original.replace(face_callback.BEFORE.encode(),
                                               face_callback.AFTER.replace("\n", "\r\n").encode()))
        self.assertEqual(face_callback.transform(fixed), fixed)

    def test_unknown_or_ambiguous_source_is_refused(self):
        for original in [face_callback.ORIGINAL_METHOD.replace("getContext()", "otherContext()"),
                         face_callback.ORIGINAL_METHOD * 2,
                         face_callback.ORIGINAL_METHOD + face_callback.FIXED_METHOD]:
            with self.subTest(original=original[:40]), self.assertRaisesRegex(ValueError, "Review"):
                face_callback.transform(original.encode())

    def test_backup_mode_and_idempotence(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / face_callback.SOURCE
            path.parent.mkdir(parents=True)
            path.write_text(face_callback.ORIGINAL_METHOD)
            path.chmod(0o640)
            self.assertEqual(face_callback.configure(root), "patch available")
            self.assertFalse((root / "out").exists())
            self.assertTrue(face_callback.configure(root, True).startswith("configured"))
            backups = list((root / "out/floral-face-callback").glob("*.original"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(), face_callback.ORIGINAL_METHOD)
            self.assertEqual(path.read_text(), face_callback.FIXED_METHOD)
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            before = path.stat().st_mtime_ns
            self.assertEqual(face_callback.configure(root, True), "already configured")
            self.assertEqual(path.stat().st_mtime_ns, before)

    def test_symlink_source_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / face_callback.SOURCE
            path.parent.mkdir(parents=True)
            target = root / "source.java"
            target.write_text(face_callback.ORIGINAL_METHOD)
            path.symlink_to(target)
            with self.assertRaisesRegex(ValueError, "symlinked"):
                face_callback.configure(root, True)
            self.assertEqual(target.read_text(), face_callback.ORIGINAL_METHOD)


if __name__ == "__main__":
    unittest.main()
