"""Unit tests for angle-aware collinear OBB merging and rotated-OBB NMS."""

import math
from unittest import TestCase

import numpy as np

from startrails.op.startrails.obb_merge import (
    merge_collinear_obbs,
    nms_rotated_obbs,
    quad_to_canonical_rbox,
    rbox_to_quad,
)


class ObbMergeTests(TestCase):
    def test_crossing_streaks_remain_separate_across_thresholds(self):
        streak_a = rbox_to_quad(500.0, 500.0, 320.0, 20.0, math.radians(4.0))
        streak_b = rbox_to_quad(510.0, 505.0, 300.0, 22.0, math.radians(114.0))
        items = [(streak_a, 0.92), (streak_b, 0.88)]

        for ios_thresh in (0.05, 0.2, 0.5):
            with self.subTest(ios_thresh=ios_thresh):
                merged = merge_collinear_obbs(items, ios_thresh=ios_thresh)
                self.assertEqual(len(merged), 2)
                widths = [quad_to_canonical_rbox(q)[3] for q, _ in merged]
                self.assertLess(max(widths), 30.0)

    def test_acute_crossing_exceeding_angle_tolerance_remains_separate(self):
        streak_a = rbox_to_quad(400.0, 400.0, 250.0, 18.0, math.radians(10.0))
        streak_b = rbox_to_quad(400.0, 400.0, 250.0, 18.0, math.radians(25.0))
        merged = merge_collinear_obbs([(streak_a, 0.9), (streak_b, 0.8)], ios_thresh=0.2)
        self.assertEqual(len(merged), 2)

    def test_tiled_collinear_chain_merges_with_bounded_width(self):
        # 4 overlapping/adjacent segments along a 3.5-deg line with slight jitter and <= 4 px gaps.
        base_ang = math.radians(3.5)
        ux, uy = math.cos(base_ang), math.sin(base_ang)
        jitters = (0.2, -0.15, 0.1, -0.2)
        confs = (0.91, 0.87, 0.89, 0.85)
        items = []
        for idx, (jitter_deg, conf) in enumerate(zip(jitters, confs)):
            dist = idx * 404.0
            cx = 200.0 + dist * ux
            cy = 500.0 + dist * uy
            items.append((rbox_to_quad(cx, cy, 400.0, 20.0, base_ang + math.radians(jitter_deg)), conf))

        merged = merge_collinear_obbs(items, ios_thresh=0.2)
        self.assertEqual(len(merged), 1)
        _cx, _cy, length, width, _ang = quad_to_canonical_rbox(merged[0][0])
        self.assertGreater(length, 1500.0)
        self.assertLessEqual(width, 20.0 * 1.25 + 1e-3)
        self.assertAlmostEqual(merged[0][1], 0.91)

    def test_parallel_nearby_streaks_do_not_merge_laterally(self):
        ang = math.radians(4.0)
        perp_x, perp_y = -math.sin(ang), math.cos(ang)
        streak_a = rbox_to_quad(500.0, 500.0, 300.0, 18.0, ang)
        streak_b = rbox_to_quad(500.0 + 40.0 * perp_x, 500.0 + 40.0 * perp_y, 300.0, 18.0, ang)

        merged = merge_collinear_obbs([(streak_a, 0.9), (streak_b, 0.85)], ios_thresh=0.2)
        self.assertEqual(len(merged), 2)

    def test_zero_180_branch_cut_wraparound_merges_cleanly(self):
        seg_a = rbox_to_quad(200.0, 300.0, 200.0, 18.0, math.radians(1.0))
        seg_b = rbox_to_quad(404.0, 301.0, 200.0, 18.0, math.radians(179.0))

        merged = merge_collinear_obbs([(seg_a, 0.9), (seg_b, 0.85)], ios_thresh=0.2)
        self.assertEqual(len(merged), 1)
        _cx, _cy, length, width, _ang = quad_to_canonical_rbox(merged[0][0])
        self.assertGreater(length, 380.0)
        self.assertLess(width, 25.0)

    def test_containment_collapse_preserves_outer_geometry_and_max_conf(self):
        outer = rbox_to_quad(500.0, 500.0, 400.0, 20.0, math.radians(15.0))
        inner = rbox_to_quad(500.0, 500.0, 80.0, 16.0, math.radians(15.5))

        merged = merge_collinear_obbs([(inner, 0.95), (outer, 0.80)], ios_thresh=0.2)
        # Inner has higher confidence, but outer is larger so outer should still absorb or remain;
        # when outer is seeded first it collapses inner with max(conf) and zero width expansion.
        merged_outer_first = merge_collinear_obbs([(outer, 0.95), (inner, 0.80)], ios_thresh=0.2)
        self.assertEqual(len(merged_outer_first), 1)
        np.testing.assert_allclose(merged_outer_first[0][0], outer, atol=1e-6)
        self.assertAlmostEqual(merged_outer_first[0][1], 0.95)
        self.assertEqual(len(merged), 1)

    def test_degenerate_inputs_do_not_raise_or_emit_nan(self):
        self.assertEqual(merge_collinear_obbs([]), [])

        single = rbox_to_quad(100.0, 100.0, 120.0, 20.0, math.radians(30.0))
        out_single = merge_collinear_obbs([(single, 0.7)])
        self.assertEqual(len(out_single), 1)
        self.assertTrue(np.all(np.isfinite(out_single[0][0])))

        # Near-square boxes with gap should not merge via gap_tol_px.
        sq1 = rbox_to_quad(100.0, 100.0, 21.0, 20.0, 0.0)
        sq2 = rbox_to_quad(125.0, 100.0, 21.0, 20.0, 0.0)
        self.assertEqual(len(merge_collinear_obbs([(sq1, 0.8), (sq2, 0.7)], ios_thresh=0.2)), 2)

        # Zero-area quad should not crash.
        zero_quad = np.array([[10.0, 10.0], [10.0, 10.0], [10.0, 10.0], [10.0, 10.0]])
        out_zero = merge_collinear_obbs([(zero_quad, 0.5), (single, 0.9)])
        self.assertTrue(all(np.all(np.isfinite(q)) for q, _ in out_zero))

    def test_nms_rotated_obbs_keeps_crossing_and_suppresses_duplicates(self):
        streak_a = rbox_to_quad(500.0, 500.0, 320.0, 20.0, math.radians(4.0))
        streak_a_dup = rbox_to_quad(502.0, 501.0, 315.0, 20.0, math.radians(4.2))
        streak_b = rbox_to_quad(500.0, 500.0, 320.0, 20.0, math.radians(114.0))

        kept = nms_rotated_obbs(
            [(streak_a, 0.95), (streak_a_dup, 0.80), (streak_b, 0.90)],
            iou_thresh=0.1,
        )
        self.assertEqual(len(kept), 2)
        self.assertEqual([conf for _, conf in kept], [0.95, 0.90])
