# [INPUT]: 合成素材、短视频事件序列、已提交的 PNG 和受控推理替身。
# [OUTPUT]: 检查时间戳、分段、断点、色标与合成格式。
# [POS]: 桌面与命令行共享任务引擎的回归测试。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

from fractions import Fraction
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import av
import numpy as np
from PIL import Image

from hanis_deflicker import depth_lookup, foreground_shift, smooth_corrections
from hanis_models import probe_device, select_device
from hanis_task import Cancelled, Job, fingerprint
from hanis_video import assemble, inspect_video, require_space, run_video, segments


class StubDepth:
    def focal(self, images):
        return 150

    def photo_inverse(self, rgb, focal):
        height, width = rgb.shape[:2]
        return np.tile(np.linspace(.01, 1.2, width, dtype=np.float32), (height, 1))

    def video_inverse(self, images, window, focal):
        for rgb in images:
            yield self.photo_inverse(rgb, focal)


def make_clip(path, fps=50, count=14, size=(96, 64), cut=7, codec="libx264"):
    with av.open(str(path), "w") as output:
        track = output.add_stream(codec, rate=Fraction(fps))
        track.width, track.height, track.pix_fmt = *size, "yuv420p"
        for index in range(count):
            rgb = np.zeros((size[1], size[0], 3), dtype=np.uint8)
            rgb[:] = 25 if index < cut else 205
            rgb[:, index:index + 7] = 90
            for packet in track.encode(av.VideoFrame.from_ndarray(rgb, "rgb24")):
                output.mux(packet)
        for packet in track.encode():
            output.mux(packet)


class HanisTests(unittest.TestCase):
    def test_windows_cuda_auto_reports_missing_driver_instead_of_falling_back(self):
        with patch("hanis_models.sys.platform", "win32"), patch("hanis_models.torch.version.cuda", "13.2"), \
                patch("hanis_models.torch.cuda.is_available", return_value=False), \
                patch("hanis_models.torch.cuda.init", side_effect=RuntimeError("no driver")):
            self.assertEqual(select_device("auto"), "cuda")
            with self.assertRaisesRegex(RuntimeError, "CUDA 13.2.*no driver"):
                probe_device(select_device("auto"))
            self.assertEqual(probe_device(select_device("cpu"))["device"], "cpu")

    def test_cuda_rejects_cpu_wheel_and_mac_auto_keeps_mps(self):
        with patch("hanis_models.sys.platform", "darwin"), patch("hanis_models.torch.version.cuda", None), \
                patch("hanis_models.torch.cuda.is_available", return_value=False), \
                patch("hanis_models.torch.backends.mps.is_available", return_value=True):
            self.assertEqual(select_device("auto"), "mps")
            with self.assertRaisesRegex(RuntimeError, "不含 CUDA"):
                probe_device("cuda")

    def test_partition_has_no_overlap_and_warms_only_within_shots(self):
        blocks = list(segments([0, 103, 307], 4))
        self.assertEqual(blocks, [(0, 0, 96, 0, 102), (0, 96, 103, 90, 103),
                                  (1, 103, 199, 103, 205), (1, 199, 295, 193, 301),
                                  (1, 295, 307, 289, 307)])

    def test_resume_and_lossless_reassembly(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            source = folder / "input.mp4"
            make_clip(source)
            project = folder / "result"
            index = inspect_video(source, lambda: None)
            self.assertEqual((index["rate"], index["cuts"]), (50, [0, 7, 14]))
            job = Job.open(project, source, "video", {"window":4, "lossless":True}, {"stub":"v1"})
            seen = []

            def cancel_on_commit(stage, done=0, total=0):
                if stage == "推理" and done == 7:
                    (project / ".cancel").touch()
                seen.append((stage,done))

            with self.assertRaises(Cancelled):
                run_video(job, StubDepth(), cancel_on_commit)
            first = next((project / "frames").glob("*/depth_00000001.png"))
            committed = fingerprint(first)
            (project / ".cancel").unlink()
            run_video(job, StubDepth(), lambda *args: None)
            self.assertEqual(fingerprint(first), committed)
            outputs = assemble(job, lambda *args: None, lossless=True)
            self.assertEqual(outputs["frames"]["count"], 14)
            with Image.open(first) as image:
                source_pixels = np.asarray(image)
                self.assertEqual(image.mode, "I;16")
            with av.open(str(project / outputs["lossless"]["path"])) as archive:
                decoded = list(archive.decode(video=0))
                np.testing.assert_array_equal(decoded[0].to_ndarray(format="gray16le"), source_pixels)
                self.assertEqual(len(decoded), 14)
            source.rename(folder / "old-source.mp4")
            rebuilt = assemble(job, lambda *args: None, source_preview=False)
            self.assertEqual(rebuilt["frames"]["count"],14)
            self.assertNotEqual(rebuilt["preview"]["path"],outputs["preview"]["path"])
            filtered = assemble(job, lambda *args: None, source_preview=False, deflicker=True)
            manifest = json.loads((project / filtered["frames"]["manifest"]).read_text())
            self.assertEqual(manifest["preset"], "light-v1")
            self.assertEqual(manifest["rate"], 50)
            self.assertEqual(manifest["size"], [96, 64])
            self.assertEqual([row["index"] for row in manifest["frames"]], list(range(14)))
            self.assertTrue((project / filtered["baseline"]["path"]).exists())
            self.assertNotEqual(project / manifest["frames"][0]["file"], first)
            self.assertEqual(fingerprint(first), committed)
            self.assertTrue((project / outputs["lossless"]["path"]).exists())
            with av.open(str(project / filtered["lossless"]["path"])) as archive:
                for frame, row in zip(archive.decode(video=0), manifest["frames"], strict=True):
                    with Image.open(project / row["file"]) as image:
                        self.assertEqual(image.mode, "I;16")
                        np.testing.assert_array_equal(frame.to_ndarray(format="gray16le"), np.asarray(image))
            plain = assemble(job, lambda *args: None, source_preview=False)
            self.assertNotIn("baseline", plain)
            self.assertEqual(plain["frames"]["path"], "frames")

    def test_light_deflicker_limits_correction_and_keeps_depth_order(self):
        depth = np.tile(np.linspace(61, 90, 72, dtype=np.float32), (60, 1))
        self.assertAlmostEqual(foreground_shift(depth, depth + 0.8), 0.8, places=4)
        spikes = np.zeros(30)
        spikes[14:16] = (1, -1)
        curve = smooth_corrections(spikes)
        self.assertLess(abs(spikes[14] + curve[14] - curve[13]), .5)
        self.assertEqual((curve[0], curve[-1]), (0, 0))
        self.assertEqual(smooth_corrections([0]).tolist(), [0])
        for offset in (-1, 0, 1):
            table = depth_lookup(offset).astype(np.int32)
            self.assertTrue(np.all(np.diff(table) >= 0))
            np.testing.assert_array_equal(table[:16384], np.arange(16384))
            self.assertEqual(table[-1], 65535)
            self.assertLessEqual(np.max(np.abs(table - np.arange(65536))), 656)

    def test_project_refuses_changed_source(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            source = folder / "source.png"
            source.write_bytes(b"initial")
            Job.open(folder / "out", source, "photo", {"mode":"v2"}, {"stub":"v1"})
            source.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "指纹"):
                Job.open(folder / "out", source, "photo", {"mode":"v2"}, {"stub":"v1"})

    def test_portrait_24_fps_keeps_frame_rate_and_lossless_timestamps(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            source = folder / "portrait.mp4"
            make_clip(source, fps=24, count=9, size=(64, 96))
            job = Job.open(folder / "out", source, "video", {"window":4,"lossless":True}, {"stub":"v1"})
            run_video(job, StubDepth(), lambda *args: None)
            paths = assemble(job, lambda *args: None, lossless=True)
            self.assertEqual(job.record["media"]["size"],[64,96])
            self.assertEqual(job.record["media"]["rate"],24)
            self.assertEqual(paths["frames"]["count"],9)
            for version in ("preview","lossless"):
                with av.open(str(job.root / paths[version]["path"])) as video:
                    self.assertEqual(video.streams.video[0].average_rate,24)
                    self.assertEqual(len(list(video.decode(video=0))),9)

    def test_local_import_has_no_one_gib_upload_limit(self):
        with TemporaryDirectory() as temp:
            source = Path(temp) / "local.mp4"
            make_clip(source, fps=25, count=4)
            padding = 1024**3 + 4096
            with source.open("r+b") as stream:
                stream.seek(0, 2)
                stream.write(struct.pack(">I4s", padding, b"free"))
                stream.truncate(stream.tell() + padding - 8)
            self.assertGreater(source.stat().st_size, 1024**3)
            self.assertEqual(inspect_video(source, lambda: None)["rate"],25)

    def test_disk_check_stops_before_writing_a_segment(self):
        with patch("hanis_video.shutil.disk_usage") as usage:
            usage.return_value.free = 16 * 1024**2
            with self.assertRaisesRegex(OSError, "续算"):
                require_space(Path("."), (3840,2160),96)


if __name__ == "__main__":
    unittest.main()
