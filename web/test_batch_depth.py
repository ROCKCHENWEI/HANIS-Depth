# [INPUT]: JPEG 路径和已生成的批次目录。
# [OUTPUT]: 验证规划、路径隔离和续跑指纹。
# [POS]: 批处理回归测试。使用临时目录。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from batch_depth import inventory, check_signature, sha256


class BatchDepthTests(unittest.TestCase):
    def test_preserve_subfolders_and_reject_collision(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "A").mkdir()
            (root / "A/picture.jpg").touch()
            (root / "A/file.txt").touch()
            self.assertEqual(inventory(root), [(root / "A/picture.jpg", Path("A/picture"))])
            (root / "A/Picture.JPEG").touch()
            with self.assertRaises(ValueError):
                inventory(root)

    def test_resume_requires_the_same_source_bytes(self):
        with TemporaryDirectory() as folder:
            image = Path(folder) / "example.jpg"
            image.write_bytes(b"first")
            record = {"status": "ok", "input_sha256": sha256(image)}
            check_signature(record, sha256(image))
            image.write_bytes(b"second")
            with self.assertRaises(ValueError):
                check_signature(record, sha256(image))
