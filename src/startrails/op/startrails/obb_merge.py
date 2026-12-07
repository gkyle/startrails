"""Angle-aware collinear OBB merging and rotated-OBB NMS for streak detection."""

from __future__ import annotations

import math
from typing import Sequence

import cv2
import numpy as np
from shapely.geometry import Polygon

DEFAULT_IOS_THRESH = 0.3
DEFAULT_NMS_IOU_THRESH = 0.5
DEFAULT_ANGLE_TOL_DEG = 4.0
DEFAULT_LATERAL_FACTOR = 0.6
DEFAULT_GAP_TOL_PX = 8.0
DEFAULT_MAX_WIDTH_INFLATION = 1.25
DEFAULT_CONTAIN_IOS = 0.85
DEFAULT_MIN_ASPECT_FOR_GAP = 1.15
_MIN_POLY_AREA = 1e-6


def quad_to_canonical_rbox(quad: np.ndarray) -> tuple[float, float, float, float, float]:
    """Convert a 4x2 quad to canonical ``(cx, cy, length, width, angle_rad)``.

    Enforces ``length >= width`` and normalizes ``angle_rad`` in ``[0, pi)``
    along the streak's long axis.
    """
    pts = np.asarray(quad, dtype=np.float32).reshape(4, 2)
    (cx, cy), (w, h), deg = cv2.minAreaRect(pts)
    ang = math.radians(deg)
    if w < h:
        length, width = float(h), float(w)
        ang += math.pi / 2.0
    else:
        length, width = float(w), float(h)
    ang = ang % math.pi
    return float(cx), float(cy), length, width, ang


def rbox_to_quad(cx: float, cy: float, length: float, width: float, angle: float) -> np.ndarray:
    """Reconstruct a ``(4, 2)`` float64 quad from canonical rotated box parameters."""
    c, s = math.cos(angle), math.sin(angle)
    dx = length * 0.5
    dy = width * 0.5
    pts = np.array([[-dx, -dy], [dx, -dy], [dx, dy], [-dx, dy]], dtype=np.float64)
    rot = np.array([[c, s], [-s, c]], dtype=np.float64)
    return pts @ rot + np.array([cx, cy], dtype=np.float64)


def _quad_aabb(quad: np.ndarray) -> tuple[float, float, float, float]:
    return (
        float(quad[:, 0].min()),
        float(quad[:, 1].min()),
        float(quad[:, 0].max()),
        float(quad[:, 1].max()),
    )


def _aabbs_within_gap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    gap: float,
) -> bool:
    return not (
        a[2] + gap < b[0]
        or b[2] + gap < a[0]
        or a[3] + gap < b[1]
        or b[3] + gap < a[1]
    )


def _make_valid_polygon(quad: np.ndarray) -> Polygon:
    poly = Polygon(quad)
    if not poly.is_valid:
        poly = poly.buffer(0)
    return poly


def _prepare_pool(items: Sequence[tuple[np.ndarray, float]]) -> list[dict]:
    order = sorted(range(len(items)), key=lambda i: -float(items[i][1]))
    pool: list[dict] = []
    for idx in order:
        raw_quad, conf = items[idx]
        quad = np.asarray(raw_quad, dtype=np.float64).reshape(4, 2)
        if not np.all(np.isfinite(quad)):
            continue
        rbox = quad_to_canonical_rbox(quad)
        poly = _make_valid_polygon(quad)
        pool.append({
            "quad": quad,
            "conf": float(conf),
            "rbox": rbox,
            "poly": poly,
            "aabb": _quad_aabb(quad),
            "used": False,
        })
    return pool


def merge_collinear_obbs(
    items: Sequence[tuple[np.ndarray, float]],
    *,
    ios_thresh: float = DEFAULT_IOS_THRESH,
    angle_tol_deg: float = DEFAULT_ANGLE_TOL_DEG,
    lateral_factor: float = DEFAULT_LATERAL_FACTOR,
    gap_tol_px: float = DEFAULT_GAP_TOL_PX,
    max_width_inflation: float = DEFAULT_MAX_WIDTH_INFLATION,
    contain_ios: float = DEFAULT_CONTAIN_IOS,
    min_aspect_for_gap: float = DEFAULT_MIN_ASPECT_FOR_GAP,
) -> list[tuple[np.ndarray, float]]:
    """Merge overlapping or collinear rotated OBBs while keeping crossing streaks separate."""
    if not items:
        return []

    pool = _prepare_pool(items)
    if not pool:
        return []

    angle_tol = math.radians(angle_tol_deg)
    merged: list[tuple[np.ndarray, float]] = []

    for i in range(len(pool)):
        if pool[i]["used"]:
            continue
        pool[i]["used"] = True
        cur_conf = pool[i]["conf"]
        cx, cy, length, width, ang = pool[i]["rbox"]
        cur_quad = pool[i]["quad"]
        cur_poly = pool[i]["poly"]
        cur_aabb = pool[i]["aabb"]

        changed = True
        while changed:
            changed = False
            for j in range(len(pool)):
                if pool[j]["used"]:
                    continue

                if not _aabbs_within_gap(cur_aabb, pool[j]["aabb"], gap_tol_px):
                    continue

                cx2, cy2, len2, w2, ang2 = pool[j]["rbox"]
                dtheta = abs((ang2 - ang + math.pi / 2.0) % math.pi - math.pi / 2.0)
                if dtheta > angle_tol:
                    continue

                # Weighted mean orientation mod pi, resolving the 0/180-deg branch cut.
                u1 = np.array([math.cos(ang), math.sin(ang)], dtype=np.float64)
                u2 = np.array([math.cos(ang2), math.sin(ang2)], dtype=np.float64)
                if float(u1 @ u2) < 0.0:
                    u2 = -u2
                wt1 = max(length * cur_conf, 1.0)
                wt2 = max(len2 * pool[j]["conf"], 1.0)
                u_mean = u1 * wt1 + u2 * wt2
                u_norm = float(np.linalg.norm(u_mean))
                u_mean = u_mean / max(u_norm, 1e-8)
                v_mean = np.array([-u_mean[1], u_mean[0]], dtype=np.float64)

                dc = np.array([cx2 - cx, cy2 - cy], dtype=np.float64)
                lat_sep = abs(float(dc @ v_mean))
                if lat_sep > lateral_factor * max(width, w2):
                    continue

                p1_u = cur_quad @ u_mean
                p2_u = pool[j]["quad"] @ u_mean
                gap = max(float(p1_u.min()), float(p2_u.min())) - min(float(p1_u.max()), float(p2_u.max()))

                ios = 0.0
                if cur_poly.is_valid and pool[j]["poly"].is_valid:
                    min_a = min(cur_poly.area, pool[j]["poly"].area)
                    if min_a > _MIN_POLY_AREA:
                        ios = cur_poly.intersection(pool[j]["poly"]).area / min_a

                if ios >= contain_ios and pool[j]["poly"].area <= cur_poly.area:
                    cur_conf = max(cur_conf, pool[j]["conf"])
                    pool[j]["used"] = True
                    changed = True
                    continue

                aspect1 = length / max(width, 1e-6)
                aspect2 = len2 / max(w2, 1e-6)
                effective_gap_tol = (
                    gap_tol_px
                    if (aspect1 >= min_aspect_for_gap and aspect2 >= min_aspect_for_gap and ios_thresh < 0.99)
                    else 0.0
                )
                if gap <= effective_gap_tol or ios >= ios_thresh:
                    both = np.vstack([cur_quad, pool[j]["quad"]])
                    bu = both @ u_mean
                    bv = both @ v_mean
                    span_v = float(bv.max() - bv.min())
                    if span_v <= max(width, w2) * max_width_inflation:
                        new_u_mid = 0.5 * float(bu.min() + bu.max())
                        new_v_mid = 0.5 * float(bv.min() + bv.max())
                        new_center = new_u_mid * u_mean + new_v_mid * v_mean
                        new_len = float(bu.max() - bu.min())
                        new_w = span_v
                        new_ang = math.atan2(float(u_mean[1]), float(u_mean[0])) % math.pi
                        cur_quad = rbox_to_quad(
                            float(new_center[0]),
                            float(new_center[1]),
                            new_len,
                            new_w,
                            new_ang,
                        )
                        cur_poly = _make_valid_polygon(cur_quad)
                        cur_aabb = _quad_aabb(cur_quad)
                        cx, cy, length, width, ang = (
                            float(new_center[0]),
                            float(new_center[1]),
                            new_len,
                            new_w,
                            new_ang,
                        )
                        cur_conf = max(cur_conf, pool[j]["conf"])
                        pool[j]["used"] = True
                        changed = True

        merged.append((cur_quad, cur_conf))

    return merged


def nms_rotated_obbs(
    items: Sequence[tuple[np.ndarray, float]],
    *,
    iou_thresh: float = DEFAULT_NMS_IOU_THRESH,
) -> list[tuple[np.ndarray, float]]:
    """Suppress duplicate rotated OBBs using true rotated-polygon IoU."""
    if not items:
        return []

    pool = _prepare_pool(items)
    kept: list[tuple[np.ndarray, float]] = []

    for i in range(len(pool)):
        if pool[i]["used"]:
            continue
        pool[i]["used"] = True
        p1 = pool[i]["poly"]
        aabb1 = pool[i]["aabb"]
        kept.append((pool[i]["quad"], pool[i]["conf"]))

        if not p1.is_valid or p1.area <= _MIN_POLY_AREA:
            continue

        for j in range(i + 1, len(pool)):
            if pool[j]["used"]:
                continue
            if not _aabbs_within_gap(aabb1, pool[j]["aabb"], 0.0):
                continue
            p2 = pool[j]["poly"]
            if not p2.is_valid or p2.area <= _MIN_POLY_AREA:
                continue
            inter_area = p1.intersection(p2).area
            if inter_area <= 0.0:
                continue
            union_area = p1.area + p2.area - inter_area
            if union_area > _MIN_POLY_AREA and (inter_area / union_area) >= iou_thresh:
                pool[j]["used"] = True

    return kept
