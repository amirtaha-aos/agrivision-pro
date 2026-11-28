"""Shared image-quality and preprocessing utilities for AgriVision.

The goal of this module is to keep all RGB-only agronomic vision paths honest
and consistent: enhance frames once, score their reliability the same way, and
build plant/stress masks from one explainable implementation.
"""

from typing import Dict, List, Tuple
import base64

import cv2
import numpy as np


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def normalize_uint8(values: np.ndarray) -> np.ndarray:
    normalized = cv2.normalize(values, None, 0, 255, cv2.NORM_MINMAX)
    return normalized.astype(np.uint8)


def compute_excess_green(frame: np.ndarray) -> np.ndarray:
    frame_f = frame.astype(np.float32)
    b, g, r = cv2.split(frame_f)
    return 2.0 * g - r - b


def clean_mask(mask: np.ndarray, open_size: int = 5, close_size: int = 9) -> np.ndarray:
    opened = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((open_size, open_size), np.uint8))
    return cv2.morphologyEx(opened, cv2.MORPH_CLOSE, np.ones((close_size, close_size), np.uint8))


def encode_image_to_base64(frame: np.ndarray, quality: int = 88) -> str:
    ok, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("Failed to encode image")
    return base64.b64encode(buffer.tobytes()).decode("utf-8")


class FramePreprocessor:
    """Illumination, color, and contrast normalization for field imagery."""

    def enhance(self, frame: np.ndarray) -> Tuple[np.ndarray, Dict]:
        balanced, wb_meta = self._gray_world_balance(frame)
        lab = cv2.cvtColor(balanced, cv2.COLOR_BGR2LAB)
        l_channel, a_channel, b_channel = cv2.split(lab)

        clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
        l_channel = clahe.apply(l_channel)
        enhanced = cv2.cvtColor(cv2.merge([l_channel, a_channel, b_channel]), cv2.COLOR_LAB2BGR)

        hsv_value = cv2.cvtColor(enhanced, cv2.COLOR_BGR2HSV)[:, :, 2]
        brightness = float(np.mean(hsv_value))
        gamma = 1.0
        if brightness < 80:
            gamma = 0.78
        elif brightness > 190:
            gamma = 1.16

        corrected = self._adjust_gamma(enhanced, gamma)
        denoised = cv2.bilateralFilter(corrected, 5, 36, 36)
        blurred = cv2.GaussianBlur(denoised, (0, 0), 1.8)
        sharpened = cv2.addWeighted(denoised, 1.16, blurred, -0.16, 0)

        return sharpened, {
            "gamma": round(gamma, 3),
            "clahe_clip_limit": 2.2,
            "white_balance": wb_meta,
            "denoise": "bilateral_5_36",
            "sharpening": "unsharp_1.16"
        }

    def _gray_world_balance(self, frame: np.ndarray) -> Tuple[np.ndarray, Dict]:
        frame_f = frame.astype(np.float32)
        channel_means = np.mean(frame_f, axis=(0, 1))
        gray_mean = float(np.mean(channel_means))
        scale = gray_mean / np.maximum(channel_means, 1.0)
        scale = np.clip(scale, 0.72, 1.34)

        # Agricultural frames are often intentionally green-dominant. A plain
        # gray-world correction can over-neutralize healthy canopy and make it
        # look chlorotic, so keep the green channel mostly intact in those
        # scenes while still correcting camera casts.
        if channel_means[1] > max(channel_means[0], channel_means[2]) * 1.18:
            scale[1] = max(scale[1], 0.94)
            scale[0] = min(scale[0], 1.18)
            scale[2] = min(scale[2], 1.15)

        balanced = frame_f * scale
        return np.clip(balanced, 0, 255).astype(np.uint8), {
            "method": "gray_world_clamped",
            "bgr_scale": [round(float(value), 3) for value in scale]
        }

    def _adjust_gamma(self, frame: np.ndarray, gamma: float) -> np.ndarray:
        inv_gamma = 1.0 / max(gamma, 1e-6)
        table = np.array(
            [((idx / 255.0) ** inv_gamma) * 255 for idx in range(256)],
            dtype=np.uint8
        )
        return cv2.LUT(frame, table)


class FrameQualityAnalyzer:
    """Estimate whether a frame is reliable enough for agronomic inference."""

    def analyze(self, frame: np.ndarray) -> Dict:
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        brightness = float(np.mean(hsv[:, :, 2]))
        contrast = float(np.std(gray))
        saturation = float(np.mean(hsv[:, :, 1]))
        blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        glare_pct = float(np.mean((hsv[:, :, 2] > 245) & (hsv[:, :, 1] < 45)) * 100.0)
        shadow_pct = float(np.mean(hsv[:, :, 2] < 35) * 100.0)
        dynamic_range = float(np.percentile(gray, 95) - np.percentile(gray, 5))
        color_cast = float(np.std(np.mean(frame.astype(np.float32), axis=(0, 1))))
        blockiness = self._estimate_blockiness(gray)

        issues: List[str] = []
        if blur_score < 120:
            issues.append("soft_focus")
        if brightness < 65:
            issues.append("underexposed")
        elif brightness > 205:
            issues.append("overexposed")
        if glare_pct > 4:
            issues.append("glare")
        if shadow_pct > 22:
            issues.append("heavy_shadow")
        if contrast < 32:
            issues.append("low_contrast")
        if color_cast > 34:
            issues.append("color_cast")
        if blockiness > 18:
            issues.append("compression_artifacts")

        sharpness_score = clamp((blur_score / 320.0) * 100.0, 0.0, 100.0)
        exposure_score = clamp(100.0 - abs(brightness - 145.0) * 0.9, 0.0, 100.0)
        contrast_score = clamp((contrast / 58.0) * 100.0, 0.0, 100.0)
        glare_score = clamp(100.0 - glare_pct * 11.0, 0.0, 100.0)
        shadow_score = clamp(100.0 - shadow_pct * 2.8, 0.0, 100.0)
        dynamic_score = clamp((dynamic_range / 145.0) * 100.0, 0.0, 100.0)
        color_score = clamp(100.0 - color_cast * 1.35, 0.0, 100.0)
        compression_score = clamp(100.0 - blockiness * 2.2, 0.0, 100.0)

        quality_score = (
            0.24 * sharpness_score +
            0.20 * exposure_score +
            0.16 * contrast_score +
            0.11 * glare_score +
            0.09 * shadow_score +
            0.08 * dynamic_score +
            0.07 * color_score +
            0.05 * compression_score
        )

        return {
            "quality_score": round(float(quality_score), 2),
            "brightness": round(brightness, 2),
            "contrast": round(contrast, 2),
            "saturation": round(saturation, 2),
            "blur_score": round(blur_score, 2),
            "glare_percentage": round(glare_pct, 2),
            "shadow_percentage": round(shadow_pct, 2),
            "dynamic_range": round(dynamic_range, 2),
            "color_cast_score": round(color_cast, 2),
            "blockiness_score": round(blockiness, 2),
            "issues": issues,
            "usable_for_detection": quality_score >= 45.0
        }

    def _estimate_blockiness(self, gray: np.ndarray) -> float:
        if gray.shape[0] < 16 or gray.shape[1] < 16:
            return 0.0
        vertical = np.mean(np.abs(gray[:, 8::8].astype(np.float32) - gray[:, 7:-1:8].astype(np.float32)))
        horizontal = np.mean(np.abs(gray[8::8, :].astype(np.float32) - gray[7:-1:8, :].astype(np.float32)))
        return float((vertical + horizontal) / 2.0)


class VegetationStressSegmenter:
    """Explainable RGB segmentation for canopy, stress, and necrosis cues."""

    def segment(self, frame: np.ndarray) -> Dict:
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
        exg = normalize_uint8(compute_excess_green(frame))

        green_hsv = cv2.inRange(hsv, np.array([28, 30, 28]), np.array([96, 255, 255]))
        _, exg_otsu = cv2.threshold(exg, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        lab_green = cv2.inRange(lab[:, :, 1], 0, 122)
        vegetation = cv2.bitwise_or(cv2.bitwise_and(green_hsv, exg_otsu), cv2.bitwise_and(green_hsv, lab_green))
        vegetation = clean_mask(vegetation, open_size=5, close_size=11)

        yellow = cv2.inRange(hsv, np.array([15, 34, 42]), np.array([42, 255, 255]))
        brown = cv2.inRange(hsv, np.array([4, 38, 22]), np.array([24, 255, 185]))
        red = cv2.bitwise_or(
            cv2.inRange(hsv, np.array([0, 52, 35]), np.array([10, 255, 255])),
            cv2.inRange(hsv, np.array([168, 52, 35]), np.array([180, 255, 255]))
        )
        pale = cv2.inRange(hsv, np.array([35, 12, 92]), np.array([92, 118, 248]))
        low_vigor = cv2.inRange(exg, 0, 105)

        candidate_stress = clean_mask(cv2.bitwise_or(cv2.bitwise_or(yellow, red), pale), 4, 9)
        necrotic_candidate = clean_mask(cv2.bitwise_or(brown, cv2.bitwise_and(red, low_vigor)), 4, 9)

        # Stress colors alone are not plant evidence; soil and dry background can
        # be yellow/brown too. Anchor stress to nearby green canopy so healthy
        # backgrounds do not become false disease regions.
        vegetation_context = cv2.dilate(vegetation, np.ones((15, 15), np.uint8), iterations=1)
        stressed = cv2.bitwise_and(candidate_stress, vegetation_context)
        necrotic = cv2.bitwise_and(necrotic_candidate, vegetation_context)
        support = clean_mask(cv2.bitwise_or(vegetation, cv2.bitwise_or(stressed, necrotic)), 5, 13)
        healthy = cv2.bitwise_and(vegetation, cv2.bitwise_not(cv2.bitwise_or(stressed, necrotic)))

        total_pixels = frame.shape[0] * frame.shape[1]
        plant_pixels = max(int(np.sum(support > 0)), 1)
        metrics = {
            "vegetation_percentage": round(float(np.sum(support > 0) / max(total_pixels, 1) * 100.0), 2),
            "healthy_canopy_percentage": round(float(np.sum(healthy > 0) / plant_pixels * 100.0), 2),
            "stressed_canopy_percentage": round(float(np.sum(stressed > 0) / plant_pixels * 100.0), 2),
            "necrotic_canopy_percentage": round(float(np.sum(necrotic > 0) / plant_pixels * 100.0), 2),
            "stressed_coverage_percentage": round(float(np.sum(stressed > 0) / max(total_pixels, 1) * 100.0), 2),
            "necrotic_coverage_percentage": round(float(np.sum(necrotic > 0) / max(total_pixels, 1) * 100.0), 2)
        }

        return {
            "hsv": hsv,
            "exg": exg,
            "vegetation_mask": support,
            "healthy_mask": healthy,
            "stressed_mask": stressed,
            "necrotic_mask": necrotic,
            "metrics": metrics,
            "hotspots": self.hotspots(stressed, necrotic)
        }

    def hotspots(self, stressed_mask: np.ndarray, necrotic_mask: np.ndarray) -> List[Dict]:
        combined = cv2.bitwise_or(stressed_mask, necrotic_mask)
        contours, _ = cv2.findContours(combined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        frame_area = combined.shape[0] * combined.shape[1]
        regions: List[Dict] = []

        for contour in contours:
            area = cv2.contourArea(contour)
            if area < frame_area * 0.0008 or area > frame_area * 0.35:
                continue
            x, y, w, h = cv2.boundingRect(contour)
            region_mask = np.zeros_like(combined)
            cv2.drawContours(region_mask, [contour], -1, 255, -1)
            region_pixels = max(int(np.sum(region_mask > 0)), 1)
            necrotic_ratio = float(np.sum((necrotic_mask > 0) & (region_mask > 0)) / region_pixels)
            severity = "severe" if necrotic_ratio > 0.28 else "moderate" if area > frame_area * 0.01 else "mild"
            regions.append({
                "bbox": [int(x), int(y), int(x + w), int(y + h)],
                "area": round(float(area), 2),
                "area_percentage": round(float(area / max(frame_area, 1) * 100.0), 3),
                "severity": severity,
                "necrotic_ratio": round(necrotic_ratio, 3)
            })

        regions.sort(key=lambda item: item["area"], reverse=True)
        return regions[:18]


# Backward-compatible names used by the older modules.
_clamp = clamp
_normalize_to_uint8 = normalize_uint8
_normalize_uint8 = normalize_uint8
_compute_excess_green = compute_excess_green
_clean_mask = clean_mask
