# [INPUT]: 双模型深度数组与本机统一色标。
# [OUTPUT]: 验证共用锚点、H+ 拟合状态、区域分位和强度保护。
# [POS]: 网页深度标尺的无模型推理回归测试。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import unittest

import numpy as np

from depth_scale import FUSION_STRENGTHS, PALETTE, align, calibration_tiles, color_pixels, statistics, to_score
from fusion_preset import at_strength


class DepthScaleTests(unittest.TestCase):
    def test_display_clips_and_statistics_use_unclipped_scores(self):
        raw = np.array([[0, 100, 200, 300, np.nan]], dtype=np.float32)
        score = to_score(raw, (0, 200))
        stats = statistics(score)
        np.testing.assert_allclose(stats["quantiles"], [15.0, 75.0, 135.0])
        self.assertEqual(stats["valid"], 80.0)
        colors = color_pixels(score)
        np.testing.assert_array_equal(colors[0, :4, :3], PALETTE[[0, 128, 255, 255]])
        self.assertEqual(int(colors[0, -1, 3]), 0)

    def test_fit_checks_spatial_holdout(self):
        x = np.tile(np.repeat(np.linspace(.08, .32, 24), 12), (16 * 12, 1))
        reference = 400 * x - 20
        fit = align(reference, x, 1, ())
        self.assertEqual(fit["state"], "passed")
        self.assertAlmostEqual(fit["a"], 400.0, places=5)
        self.assertAlmostEqual(fit["b"], -20.0, places=5)

        yy, xx = np.indices(x.shape)
        validation = ((xx // 12 + 3 * (yy // 12)) % 4) == 0
        x[validation] = np.median(x)
        fit = align(reference, x, 1, ())
        self.assertEqual(fit["state"], "diagnostic")
        self.assertIsNone(fit["rho"])
        self.assertGreater(fit["p90"], 15)

    def test_constant_or_invalid_hplus_is_unavailable(self):
        reference = np.tile(np.linspace(0, 100, 288), (192, 1))
        for value in [1.0, np.nan]:
            self.assertEqual(align(reference, np.full_like(reference, value), 1, ())["state"], "unavailable")

    def test_subdivided_tiles_inherit_the_parent_holdout(self):
        values = np.repeat(np.repeat(np.arange(384).reshape(16, 24), 8, axis=0), 8, axis=1)
        coarse_train, coarse_test = calibration_tiles(values, values, 1, ())
        fine_train, fine_test = calibration_tiles(values, values, 1, (), subdivisions=2)
        self.assertEqual(len(fine_train), 4 * len(coarse_train))
        self.assertEqual(len(fine_test), 4 * len(coarse_test))
        self.assertEqual(set(fine_train), set(coarse_train))
        self.assertEqual(set(fine_test), set(coarse_test))
        self.assertTrue(set(fine_train).isdisjoint(fine_test))

    def test_protected_values_match_at_both_strengths(self):
        base = np.array([[0., 2., 10.]], dtype=np.float32)
        fused = np.array([[0., 2., 15.]], dtype=np.float32)
        self.assertEqual(FUSION_STRENGTHS, (100, 140))
        self.assertIs(at_strength(base, fused, 100), fused)
        np.testing.assert_allclose(at_strength(base, fused, 140), [[0, 2, 17]])


if __name__ == "__main__":
    unittest.main()
