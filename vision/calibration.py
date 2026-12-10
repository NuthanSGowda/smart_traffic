"""Ground-plane calibration from 4 clicked corners of a real rectangle on the road (e.g. a lane width x a marked length).
A homography keeps speed and queue length honest under perspective; a single metres-per-pixel value cannot."""
from __future__ import annotations
import cv2
import numpy as np


class CalibrationError(ValueError):
    pass


def four_point(image_points, width_m: float, length_m: float) -> dict:
    """image_points: 4 corners as seen, in order top-left, top-right, bottom-right, bottom-left (the far edge is 'top')."""
    if len(image_points) != 4:
        raise CalibrationError("need exactly 4 points")
    if width_m <= 0 or length_m <= 0:
        raise CalibrationError("width and length must be positive")
    img = np.float32(image_points)
    quad = img.reshape(-1, 1, 2)
    if cv2.contourArea(quad) < 200 or not cv2.isContourConvex(quad):
        raise CalibrationError("the 4 points must form a convex quadrilateral in the order top-left, top-right, bottom-right, bottom-left")
    world = np.float32([[0, 0], [width_m, 0], [width_m, length_m], [0, length_m]])
    H = cv2.getPerspectiveTransform(img, world)
    if not np.isfinite(H).all():
        raise CalibrationError("degenerate points")
    return {"image_points": img.round(1).tolist(), "world_points_m": world.tolist(),
            "meters_per_pixel": float(np.sqrt(width_m * length_m / cv2.contourArea(quad)))}
