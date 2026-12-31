# [INPUT]: 合成的 V2 过渡、H+ 深度边缘与天空斑点。
# [OUTPUT]: 跨深度层接管、拒绝错误边缘、浮点与 PNG 前保护的回归检查。
# [POS]: 区域融合的无模型测试。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import unittest

import numpy as np

from recompute_regional import apply_regions
from regional_fusion import edge_transfer, sky_cleanup


class RegionalFusionTests(unittest.TestCase):
    def setUp(self):
        self.x = np.broadcast_to(np.arange(280, dtype=np.float32), (196, 280))
        self.base = 12 + 16 * np.clip((self.x - 109) / 62, 0, 1)
        self.light = (40 + 140 * (self.x >= 140)).astype(np.float32)
        self.hplus = (15 + 32 * np.clip((self.x - 137) / 6, 0, 1)).astype(np.float32)
        self.enabled = np.zeros_like(self.x, dtype=bool)
        self.enabled[32:-32, 85:195] = True

    def run_edge(self, signal):
        return edge_transfer(self.base, signal, self.light, self.enabled, radius=64)

    def test_far_edge_is_sharper_and_preserves_sides(self):
        new, diagnostics = self.run_edge(self.hplus)
        self.assertGreater(diagnostics["accepted"], 8)
        self.assertGreater(new[90, 144] - new[90, 136], 10)
        np.testing.assert_array_equal(new[~self.enabled], self.base[~self.enabled])
        self.assertGreaterEqual(new.min(), self.base.min())
        self.assertLessEqual(new.max(), self.base.max())
        self.assertLess(np.maximum(-np.diff(new[90]), 0).sum(), .7)

    def test_rejects_wrong_order_shift_and_invalid_pixels(self):
        for signal in (-self.hplus, np.roll(self.hplus, 22, axis=1), self.hplus * np.nan):
            with self.subTest():
                new, diagnostics = self.run_edge(signal)
                np.testing.assert_array_equal(new, self.base)
                self.assertEqual(diagnostics["accepted"], 0)

    def test_local_texture_does_not_replace_a_stronger_displaced_outline(self):
        marked = (36 + 135 * (self.x >= 116) + 13 * (self.x >= 140)).astype(np.float32)
        result, diagnostics = edge_transfer(self.base,self.hplus,marked,self.enabled,radius=64,audit=True)
        np.testing.assert_array_equal(result,self.base)
        self.assertEqual(diagnostics["accepted"],0)

    def test_only_cleans_isolated_sky_artifacts_with_blank_rgb(self):
        base = np.zeros(self.x.shape, dtype=np.float32)
        base[65:85, 74:98] = 12
        base[68:92, 165:197] = 12
        light = np.full_like(base, 247)
        light[68:92, 165:197] = 210
        sky = np.full_like(base, np.inf)
        new, islands, _ = sky_cleanup(base, sky, light)
        self.assertEqual(len(islands), 1)
        self.assertEqual(float(new[76, 82]), 0)
        self.assertEqual(float(new[78, 185]), 12)
        sky[68:85, 75:98] = 10
        new, islands, _ = sky_cleanup(base, sky, light)
        self.assertEqual(len(islands), 0)
        np.testing.assert_array_equal(new, base)

    def test_bright_sky_fringe_does_not_overwrite_the_hplus_silhouette(self):
        base = np.zeros_like(self.x)
        base[:, 120:160] = 8
        base[:, 160:] = 35
        z = np.where(self.x < 160, np.inf, 15)
        light = np.where(self.x < 160, 255, 210)
        new, _, fringe = sky_cleanup(base, z, light, bright_sky_luma=246)
        self.assertGreater(fringe, 100)
        self.assertEqual(float(new[90, 144]), 0)
        self.assertEqual(float(new[90, 159]), 8)
        self.assertEqual(float(new[90, 160]), 35)

    def test_v2_protection_overrides_an_overlapping_edge_region(self):
        regions = [
            {"kind": "edge", "box": [.23, .12, .77, .88], "radius": 64, "label": "实体边缘"},
            {"kind": "preserve", "box": [.4, .42, .6, .58], "label": "V2 保护区"},
        ]
        result, summary = apply_regions(self.base, 1 / self.hplus, self.light, (0, 100), regions)
        self.assertGreater(summary[0]["pixels"], 0)
        self.assertEqual(summary[1]["pixels"], 0)
        np.testing.assert_array_equal(result[82:114, 112:168], self.base[82:114, 112:168])


if __name__ == "__main__":
    unittest.main()
