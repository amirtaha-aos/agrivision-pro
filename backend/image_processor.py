"""
Dual-Mode Agricultural Image Processing System
Supports YOLO detection and Traditional CV analysis with API integration
For use with AgriVision Pro Dashboard and Pixhawk drone
"""

import cv2
import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, UploadFile, File, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import Optional, Literal, Dict, List, Tuple
import asyncio
import json
import base64
import tempfile
import os
from datetime import datetime
from pathlib import Path
import threading
import math
import time
from functools import wraps
from io import BytesIO
from monitoring_api import MAX_IMAGE, MAX_VIDEO, decode_upload_bytes, make_monitoring_router
from vision_core import (
    FramePreprocessor,
    FrameQualityAnalyzer,
    VegetationStressSegmenter,
    _clamp,
    _compute_excess_green,
    _normalize_to_uint8,
    encode_image_to_base64,
)

# Initialize FastAPI app for image processing
app = FastAPI(title="AgriVision Image Processor")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def _image_to_base64(frame: np.ndarray, quality: int = 88) -> str:
    return encode_image_to_base64(frame, quality=quality)


_upload_slots = threading.BoundedSemaphore(2)


def _bounded_upload(handler):
    """FastAPI dispatches these synchronous handlers to its worker pool."""
    @wraps(handler)
    def run(*args, **kwargs):
        if not _upload_slots.acquire(blocking=False):
            raise HTTPException(429, 'Image processor is busy. Retry shortly.')
        try:
            return handler(*args, **kwargs)
        finally:
            _upload_slots.release()
    return run


def _read_upload_image(file: UploadFile) -> np.ndarray:
    return decode_upload_bytes(file.file.read(MAX_IMAGE + 1))


# =====================================================================
# YOLO ANALYZER
# =====================================================================

class YOLOAnalyzer:
    """
    YOLO-based crop health detection
    """
    
    def __init__(self, model_path='models/crop_health.pt'):
        self._inference_lock = threading.Lock()
        self.model_path = model_path
        self.model = None
        self.enabled = False
        self.domain_specific = False
        self.engine = 'cv_region_fallback'
        self.fallback_strategy = 'stress_region_proposals'
        
        # Class definitions
        self.classes = {
            0: 'healthy',
            1: 'defective'
        }
        
        self.colors = {
            'healthy': (0, 255, 0),
            'defective': (0, 0, 255)
        }
        
        # Statistics
        self.stats = {
            'healthy_count': 0,
            'defective_count': 0,
            'total_processed': 0,
            'engine': self.engine,
            'domain_specific': self.domain_specific,
            'model_loaded': False
        }
        
        # Try to load model
        self.load_model()
    
    def load_model(self):
        """Load YOLO model if available"""
        try:
            if Path(self.model_path).exists():
                print(f"Loading YOLO model from {self.model_path}...")
                from ultralytics import YOLO
                self.model = YOLO(self.model_path)
                self.enabled = True
                self.domain_specific = True
                self.engine = 'custom_yolo'
                self.fallback_strategy = None
                print("✓ YOLO model loaded successfully")
            else:
                print(f"⚠ YOLO model not found at {self.model_path}")
                print("  Falling back to stress-region proposals instead of generic COCO classes")
                self.model = None
                self.enabled = False
                self.domain_specific = False
                self.engine = 'cv_region_fallback'
        except Exception as e:
            print(f"✗ Failed to load YOLO model: {e}")
            self.enabled = False
            self.domain_specific = False
            self.engine = 'cv_region_fallback'
            self.fallback_strategy = 'stress_region_proposals'
    
    def detect(self, frame, confidence=0.45):
        # The predictor and the statistics drawn on its output are shared.
        with self._inference_lock:
            return self._detect(frame, confidence)

    def _detect(self, frame, confidence):
        """
        Run YOLO detection on frame
        
        Returns:
            annotated_frame, detections_list
        """
        if not self.enabled or self.model is None:
            return self._fallback_detect(frame)
        
        # Run inference
        results = self.model(
            frame,
            conf=confidence,
            iou=0.45,
            imgsz=960,
            max_det=200,
            verbose=False
        )
        
        detections = []
        annotated = frame.copy()
        
        # Process detections
        for result in results:
            boxes = result.boxes
            
            for box in boxes:
                x1, y1, x2, y2 = map(int, box.xyxy[0].cpu().numpy())
                conf = float(box.conf[0])
                area = max(1, (x2 - x1) * (y2 - y1))
                frame_area = frame.shape[0] * frame.shape[1]
                if area < frame_area * 0.0006 or area > frame_area * 0.45:
                    continue

                cls_id = int(box.cls[0])
                cls_name = self.classes.get(cls_id, 'unknown')
                
                # Update stats
                self.stats[f'{cls_name}_count'] += 1
                self.stats['total_processed'] += 1
                
                # Store detection
                detections.append({
                    'class': cls_name,
                    'confidence': round(conf, 3),
                    'bbox': [x1, y1, x2, y2],
                    'engine': self.engine
                })
                
                # Draw box
                color = self.colors.get(cls_name, (255, 255, 255))
                cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
                
                # Draw label
                label = f"{cls_name.upper()}: {conf:.2f}"
                label_size, _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
                cv2.rectangle(annotated, (x1, y1 - label_size[1] - 10),
                            (x1 + label_size[0], y1), color, -1)
                cv2.putText(annotated, label, (x1, y1 - 5),
                          cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        
        # Draw stats overlay
        self._draw_stats(annotated)
        self.stats['engine'] = self.engine
        self.stats['domain_specific'] = self.domain_specific
        self.stats['model_loaded'] = True
        
        return annotated, {
            'engine': self.engine,
            'model_loaded': True,
            'domain_specific': self.domain_specific,
            'fallback_strategy': None,
            'detections': detections
        }

    def _fallback_detect(self, frame):
        annotated = frame.copy()
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        exg = _normalize_to_uint8(_compute_excess_green(frame))

        yellow_mask = cv2.inRange(hsv, np.array([15, 35, 35]), np.array([40, 255, 255]))
        brown_mask = cv2.inRange(hsv, np.array([5, 45, 20]), np.array([20, 255, 180]))
        low_vigor_mask = cv2.inRange(exg, 0, 95)

        candidate_mask = cv2.bitwise_or(yellow_mask, brown_mask)
        candidate_mask = cv2.bitwise_or(candidate_mask, low_vigor_mask)
        candidate_mask = cv2.morphologyEx(
            candidate_mask,
            cv2.MORPH_OPEN,
            np.ones((5, 5), np.uint8)
        )
        candidate_mask = cv2.morphologyEx(
            candidate_mask,
            cv2.MORPH_CLOSE,
            np.ones((9, 9), np.uint8)
        )

        detections = []
        frame_area = frame.shape[0] * frame.shape[1]
        contours, _ = cv2.findContours(candidate_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < frame_area * 0.001 or area > frame_area * 0.35:
                continue

            x, y, w, h = cv2.boundingRect(contour)
            roi_hsv = hsv[y:y + h, x:x + w]
            roi_brown = cv2.inRange(roi_hsv, np.array([5, 45, 20]), np.array([20, 255, 180]))
            necrotic_ratio = float(np.mean(roi_brown > 0))
            label = 'necrotic_region' if necrotic_ratio > 0.18 else 'stress_region'
            confidence = round(_clamp(0.45 + (area / max(frame_area * 0.08, 1.0)), 0.45, 0.88), 3)

            detections.append({
                'class': label,
                'confidence': confidence,
                'bbox': [x, y, x + w, y + h],
                'engine': self.engine
            })

            color = (0, 64, 255) if label == 'necrotic_region' else (0, 180, 255)
            cv2.rectangle(annotated, (x, y), (x + w, y + h), color, 2)
            cv2.putText(
                annotated,
                f"{label.replace('_', ' ')} {confidence:.2f}",
                (x, max(20, y - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                color,
                2
            )

        self.stats['healthy_count'] = 0
        self.stats['defective_count'] = len(detections)
        self.stats['total_processed'] = len(detections)
        self.stats['engine'] = self.engine
        self.stats['domain_specific'] = False
        self.stats['model_loaded'] = False
        self._draw_stats(annotated)

        return annotated, {
            'engine': self.engine,
            'model_loaded': False,
            'domain_specific': False,
            'fallback_strategy': self.fallback_strategy,
            'detections': detections
        }
    
    def _draw_stats(self, frame):
        """Draw statistics overlay"""
        overlay = frame.copy()
        cv2.rectangle(overlay, (10, 10), (400, 150), (0, 0, 0), -1)
        cv2.addWeighted(overlay, 0.6, frame, 0.4, 0, frame)
        
        y = 40
        label = "CUSTOM YOLO" if self.engine == 'custom_yolo' else "STRESS PROPOSALS"
        cv2.putText(frame, label, (20, y),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
        
        y += 35
        cv2.putText(frame, f"Healthy: {self.stats['healthy_count']}", 
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
        
        y += 30
        cv2.putText(frame, f"Defective: {self.stats['defective_count']}", 
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
        
        y += 30
        total = self.stats['total_processed']
        defect_rate = (self.stats['defective_count'] / max(1, total)) * 100
        cv2.putText(frame, f"Defect Rate: {defect_rate:.1f}%", 
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 0), 2)
    
    def get_stats(self):
        """Get current statistics"""
        return self.stats.copy()
    
    def reset_stats(self):
        """Reset statistics"""
        self.stats = {
            'healthy_count': 0,
            'defective_count': 0,
            'total_processed': 0,
            'engine': self.engine,
            'domain_specific': self.domain_specific,
            'model_loaded': self.enabled and self.model is not None
        }


# =====================================================================
# TRADITIONAL CV ANALYZER
# =====================================================================

class TraditionalCVAnalyzer:
    """
    Traditional computer vision analysis (no YOLO required)
    """
    
    def __init__(self):
        self.segmenter = VegetationStressSegmenter()
        # HSV color thresholds
        self.healthy_green_lower = np.array([35, 40, 40])
        self.healthy_green_upper = np.array([85, 255, 255])
        
        self.yellow_stress_lower = np.array([20, 40, 40])
        self.yellow_stress_upper = np.array([35, 255, 255])
        
        self.brown_dead_lower = np.array([10, 40, 20])
        self.brown_dead_upper = np.array([20, 255, 200])
        self.red_stress_lower_1 = np.array([0, 55, 35])
        self.red_stress_upper_1 = np.array([8, 255, 255])
        self.red_stress_lower_2 = np.array([170, 55, 35])
        self.red_stress_upper_2 = np.array([180, 255, 255])

    def _clean_mask(self, mask: np.ndarray, open_size: int = 5, close_size: int = 9) -> np.ndarray:
        opened = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((open_size, open_size), np.uint8))
        return cv2.morphologyEx(opened, cv2.MORPH_CLOSE, np.ones((close_size, close_size), np.uint8))
    
    def analyze(self, frame, quality_metrics: Optional[Dict] = None, preprocessing_metadata: Optional[Dict] = None):
        """
        Perform traditional CV analysis
        
        Returns:
            annotated_frame, analysis_results
        """
        segmentation = self.segmenter.segment(frame)
        exg = segmentation["exg"]
        plant_support_mask = segmentation["vegetation_mask"]
        healthy_mask = segmentation["healthy_mask"]
        stressed_mask = segmentation["stressed_mask"]
        dead_mask = segmentation["necrotic_mask"]
        hotspot_regions = segmentation["hotspots"]

        total_pixels = frame.shape[0] * frame.shape[1]
        healthy_pct = (np.sum(healthy_mask > 0) / total_pixels) * 100
        stressed_pct = (np.sum(stressed_mask > 0) / total_pixels) * 100
        dead_pct = (np.sum(dead_mask > 0) / total_pixels) * 100
        vegetation_pct = (np.sum(plant_support_mask > 0) / total_pixels) * 100
        plant_pixels = max(int(np.sum(plant_support_mask > 0)), 1)
        healthy_canopy_pct = (np.sum(healthy_mask > 0) / plant_pixels) * 100.0
        stressed_canopy_pct = (np.sum(stressed_mask > 0) / plant_pixels) * 100.0
        dead_canopy_pct = (np.sum(dead_mask > 0) / plant_pixels) * 100.0
        
        ndvi = self._calculate_ndvi(frame)
        gndvi = self._calculate_gndvi(frame)
        texture_score = self._analyze_texture(frame)
        canopy_uniformity = self._estimate_canopy_uniformity(exg, plant_support_mask)
        quality_score = (quality_metrics or {}).get('quality_score', 72.0)

        health_score = self._calculate_health_score(
            healthy_canopy_pct,
            stressed_canopy_pct,
            dead_canopy_pct,
            ndvi,
            texture_score,
            vegetation_pct,
            canopy_uniformity,
            quality_score,
            len(hotspot_regions)
        )
        disease_risk = self._calculate_disease_risk_score(
            stressed_pct=stressed_pct,
            dead_pct=dead_pct,
            vegetation_pct=vegetation_pct,
            hotspot_regions=hotspot_regions,
            quality_score=quality_score
        )

        analysis_confidence = _clamp(
            0.45 * quality_score +
            0.25 * _clamp(vegetation_pct * 2.2, 0.0, 100.0) +
            0.15 * canopy_uniformity +
            0.15 * _clamp(texture_score, 0.0, 100.0),
            0.0,
            100.0
        )
        yield_risk = self._estimate_yield_risk(
            health_score=health_score,
            disease_risk=disease_risk,
            canopy_density=vegetation_pct,
            analysis_confidence=analysis_confidence
        )

        results = {
            'color_analysis': {
                'healthy_percentage': round(healthy_pct, 2),
                'stressed_percentage': round(stressed_pct, 2),
                'dead_percentage': round(dead_pct, 2),
                'healthy_canopy_percentage': round(healthy_canopy_pct, 2),
                'stressed_canopy_percentage': round(stressed_canopy_pct, 2),
                'dead_canopy_percentage': round(dead_canopy_pct, 2)
            },
            'vegetation_indices': {
                'ndvi': round(ndvi, 3),
                'gndvi': round(gndvi, 3)
            },
            'texture_score': round(texture_score, 2),
            'canopy_density': round(vegetation_pct, 2),
            'analysis_confidence': round(analysis_confidence, 2),
            'overall_health_score': round(health_score, 2),
            'health_status': self._classify_health(health_score),
            'quality_metrics': quality_metrics or {},
            'preprocessing': preprocessing_metadata or {},
            'vegetation_analysis': {
                'vegetation_percentage': round(vegetation_pct, 2),
                'canopy_uniformity': round(canopy_uniformity, 2),
                'stress_hotspot_count': len(hotspot_regions)
            },
            'agronomic_risk': {
                'disease_risk_score': round(disease_risk, 2),
                'disease_risk_level': self._classify_risk(disease_risk),
                'yield_risk_score': round(yield_risk, 2),
                'yield_risk_level': self._classify_risk(yield_risk)
            },
            'stress_hotspots': hotspot_regions
        }
        
        annotated = self._create_visualization(frame, results, healthy_mask, stressed_mask, dead_mask)
        
        return annotated, results
    
    def _calculate_ndvi(self, frame):
        """Calculate NDVI"""
        b, g, r = cv2.split(frame)
        numerator = g.astype(float) - r.astype(float)
        denominator = g.astype(float) + r.astype(float)
        denominator[denominator == 0] = 1
        ndvi = numerator / denominator
        return float(np.mean(ndvi))
    
    def _calculate_gndvi(self, frame):
        """Calculate GNDVI"""
        b, g, r = cv2.split(frame)
        numerator = g.astype(float) - r.astype(float)
        denominator = g.astype(float) + r.astype(float)
        denominator[denominator == 0] = 1
        gndvi = numerator / denominator
        return float(np.mean(gndvi))
    
    def _analyze_texture(self, frame):
        """Analyze texture quality"""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        sobelx = cv2.Sobel(blurred, cv2.CV_64F, 1, 0, ksize=3)
        sobely = cv2.Sobel(blurred, cv2.CV_64F, 0, 1, ksize=3)
        sobel = np.sqrt(sobelx**2 + sobely**2)
        
        variance = np.var(gray)
        edge_density = np.mean(sobel)
        
        texture_score = 100 - (variance / 10) - (edge_density / 5)
        return max(0, min(100, texture_score))
    
    def _calculate_health_score(
        self,
        healthy_pct,
        stressed_pct,
        dead_pct,
        ndvi,
        texture,
        vegetation_pct,
        canopy_uniformity,
        quality_score,
        hotspot_count
    ):
        """Calculate overall health score"""
        color_score = healthy_pct - (stressed_pct * 0.35) - (dead_pct * 1.65)
        color_score = max(0, min(100, color_score))
        
        ndvi_score = ((ndvi + 1) / 2) * 100
        coverage_score = _clamp(vegetation_pct * 2.0, 0.0, 100.0)
        hotspot_penalty = min(hotspot_count * 2.4, 34.0)

        health_score = (
            0.42 * color_score +
            0.14 * ndvi_score +
            0.08 * _clamp(texture, 0.0, 100.0) +
            0.12 * coverage_score +
            0.12 * canopy_uniformity +
            0.12 * quality_score
        ) - hotspot_penalty
        return _clamp(float(health_score), 0.0, 100.0)

    def _calculate_disease_risk_score(
        self,
        stressed_pct: float,
        dead_pct: float,
        vegetation_pct: float,
        hotspot_regions: List[Dict],
        quality_score: float
    ) -> float:
        """Estimate agronomic disease pressure from extent, severity, and confidence."""
        if vegetation_pct <= 0:
            return 0.0

        stressed_in_canopy = _clamp((stressed_pct / vegetation_pct) * 100.0, 0.0, 100.0)
        dead_in_canopy = _clamp((dead_pct / vegetation_pct) * 100.0, 0.0, 100.0)
        severity_weight = {
            'mild': 0.35,
            'moderate': 0.68,
            'severe': 1.0
        }
        hotspot_pressure = min(
            sum(severity_weight.get(h.get('severity'), 0.45) for h in hotspot_regions) * 9.5,
            60.0
        )
        quality_factor = _clamp(quality_score / 100.0, 0.35, 1.0)
        risk = (
            0.42 * stressed_in_canopy +
            0.78 * dead_in_canopy +
            hotspot_pressure
        ) * quality_factor
        return _clamp(float(risk), 0.0, 100.0)

    def _estimate_yield_risk(
        self,
        health_score: float,
        disease_risk: float,
        canopy_density: float,
        analysis_confidence: float
    ) -> float:
        """Forecast relative yield risk from health, canopy coverage, disease pressure, and confidence."""
        canopy_penalty = _clamp(55.0 - canopy_density, 0.0, 55.0) * 0.42
        health_penalty = _clamp(100.0 - health_score, 0.0, 100.0) * 0.46
        confidence_penalty = _clamp(70.0 - analysis_confidence, 0.0, 70.0) * 0.18
        risk = health_penalty + 0.36 * disease_risk + canopy_penalty + confidence_penalty
        return _clamp(float(risk), 0.0, 100.0)

    def _classify_risk(self, score: float) -> str:
        if score >= 75:
            return "Very High"
        if score >= 55:
            return "High"
        if score >= 35:
            return "Moderate"
        if score >= 18:
            return "Low"
        return "Minimal"
    
    def _classify_health(self, score):
        """Classify health status"""
        if score >= 80:
            return "Healthy"
        elif score >= 60:
            return "Mild Stress"
        elif score >= 40:
            return "Moderate Stress"
        elif score >= 20:
            return "Severe Stress"
        else:
            return "Critical"
    
    def _create_visualization(self, frame, results, healthy_mask, stressed_mask, dead_mask):
        """Create annotated visualization"""
        annotated = frame.copy()
        h, w = frame.shape[:2]
        
        # Mask overlay in corner
        mask_viz = np.zeros((h//4, w//4, 3), dtype=np.uint8)
        mask_viz[:,:,1] = cv2.resize(healthy_mask, (w//4, h//4))
        mask_viz[:,:,0] = cv2.resize(dead_mask, (w//4, h//4))
        mask_viz[:,:,2] = cv2.resize(stressed_mask, (w//4, h//4))
        annotated[10:10+h//4, w-10-w//4:w-10] = mask_viz
        
        # Text overlay
        overlay = annotated.copy()
        cv2.rectangle(overlay, (10, 10), (450, 240), (0, 0, 0), -1)
        cv2.addWeighted(overlay, 0.6, annotated, 0.4, 0, annotated)
        
        y = 40
        score = results['overall_health_score']
        status = results['health_status']
        color = self._get_health_color(score)
        
        cv2.putText(annotated, f"HEALTH SCORE: {score:.1f}/100", 
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
        
        y += 35
        cv2.putText(annotated, f"Status: {status}", 
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
        
        y += 35
        cv2.putText(annotated, "COLOR ANALYSIS:", 
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
        
        y += 25
        cv2.putText(annotated, f"Healthy: {results['color_analysis']['healthy_percentage']:.1f}%", 
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
        
        y += 25
        cv2.putText(annotated, f"Stressed: {results['color_analysis']['stressed_percentage']:.1f}%", 
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        
        y += 25
        cv2.putText(annotated, f"Dead: {results['color_analysis']['dead_percentage']:.1f}%", 
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1)
        
        y += 30
        cv2.putText(annotated, f"NDVI: {results['vegetation_indices']['ndvi']:.3f}", 
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)

        y += 25
        cv2.putText(annotated, f"Confidence: {results['analysis_confidence']:.1f}%",
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)

        y += 25
        cv2.putText(annotated, f"Hotspots: {results['vegetation_analysis']['stress_hotspot_count']}",
                   (20, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
        
        return annotated

    def _extract_stress_hotspots(self, stressed_mask: np.ndarray, dead_mask: np.ndarray) -> List[Dict]:
        combined = cv2.bitwise_or(stressed_mask, dead_mask)
        contours, _ = cv2.findContours(combined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        hotspot_regions: List[Dict] = []
        frame_area = combined.shape[0] * combined.shape[1]

        for contour in contours:
            area = cv2.contourArea(contour)
            if area < frame_area * 0.0008:
                continue

            x, y, w, h = cv2.boundingRect(contour)
            region_mask = np.zeros_like(combined)
            cv2.drawContours(region_mask, [contour], -1, 255, -1)
            necrotic_ratio = float(np.sum((dead_mask > 0) & (region_mask > 0)) / max(np.sum(region_mask > 0), 1))
            severity = 'severe' if necrotic_ratio > 0.25 else 'moderate' if area > frame_area * 0.01 else 'mild'

            hotspot_regions.append({
                'bbox': [int(x), int(y), int(w), int(h)],
                'area': round(float(area), 2),
                'severity': severity,
                'necrotic_ratio': round(necrotic_ratio, 3)
            })

        hotspot_regions.sort(key=lambda item: item['area'], reverse=True)
        return hotspot_regions[:12]

    def _estimate_canopy_uniformity(self, exg_map: np.ndarray, vegetation_mask: np.ndarray) -> float:
        active_pixels = exg_map[vegetation_mask > 0]
        if active_pixels.size == 0:
            return 0.0

        normalized = cv2.normalize(active_pixels.astype(np.float32), None, 0, 1, cv2.NORM_MINMAX)
        return float(_clamp(100.0 - np.std(normalized) * 180.0, 0.0, 100.0))
    
    def _get_health_color(self, score):
        """Get color for health score"""
        if score >= 80:
            return (0, 255, 0)
        elif score >= 60:
            return (0, 255, 255)
        elif score >= 40:
            return (0, 165, 255)
        else:
            return (0, 0, 255)


# =====================================================================
# PLANT ORGAN + EARLY STRESS ANALYZER
# =====================================================================

class PlantOrganAnalyzer:
    """Detect plant material, fruit-like objects, stems, and early stress cues.

    This is an explainable CV layer for frames where fruit may be missing,
    immature, hidden, or not yet grown. It does not pretend to be a trained
    disease classifier; it highlights agronomic risk regions for review.
    """

    def __init__(self):
        self.reference_samples = self._load_reference_samples()

    def analyze(self, frame: np.ndarray, quality_metrics: Optional[Dict] = None) -> Tuple[np.ndarray, Dict]:
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        exg = _normalize_to_uint8(_compute_excess_green(frame))

        green_mask = cv2.inRange(hsv, np.array([30, 35, 35]), np.array([95, 255, 255]))
        _, exg_mask = cv2.threshold(exg, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        leaf_mask = cv2.bitwise_and(green_mask, exg_mask)
        leaf_mask = cv2.morphologyEx(leaf_mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        leaf_mask = cv2.morphologyEx(leaf_mask, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))

        yellow_mask = cv2.inRange(hsv, np.array([15, 35, 55]), np.array([40, 255, 255]))
        brown_mask = cv2.inRange(hsv, np.array([5, 45, 35]), np.array([24, 255, 185]))
        red_mask = cv2.bitwise_or(
            cv2.inRange(hsv, np.array([0, 55, 35]), np.array([9, 255, 255])),
            cv2.inRange(hsv, np.array([170, 55, 35]), np.array([180, 255, 255]))
        )
        pale_mask = cv2.inRange(hsv, np.array([35, 12, 95]), np.array([85, 95, 255]))
        plant_support = cv2.dilate(
            cv2.bitwise_or(leaf_mask, cv2.bitwise_or(yellow_mask, brown_mask)),
            np.ones((9, 9), np.uint8),
            iterations=1
        )

        leaf_support = cv2.dilate(leaf_mask, np.ones((7, 7), np.uint8), iterations=1)
        non_green_support = cv2.bitwise_and(leaf_support, cv2.bitwise_not(green_mask))
        low_exg_mask = cv2.inRange(exg, 0, 118)

        chlorosis_mask = cv2.bitwise_and(
            cv2.bitwise_or(yellow_mask, pale_mask),
            cv2.bitwise_or(non_green_support, cv2.bitwise_and(leaf_support, cv2.bitwise_not(exg_mask)))
        )
        necrosis_mask = cv2.bitwise_and(cv2.bitwise_and(brown_mask, low_exg_mask), leaf_support)
        rust_spot_mask = cv2.bitwise_and(red_mask, leaf_support)
        stress_mask = cv2.morphologyEx(
            cv2.bitwise_or(cv2.bitwise_or(chlorosis_mask, necrosis_mask), rust_spot_mask),
            cv2.MORPH_OPEN,
            np.ones((4, 4), np.uint8)
        )

        stem_mask = self._detect_stems(frame, hsv)
        fruit_mask = self._detect_fruit_like_objects(hsv, plant_support)
        leaf_regions = self._regions_from_mask(leaf_mask, frame.shape, "leaf_canopy", (0, 180, 0), 0.0015, 0.55)
        stress_regions = self._regions_from_mask(stress_mask, frame.shape, "early_stress", (0, 190, 255), 0.0005, 0.25)
        stem_regions = self._regions_from_mask(stem_mask, frame.shape, "stem_or_branch", (100, 70, 30), 0.0006, 0.35)
        fruit_regions = self._fruit_regions_from_mask(fruit_mask, frame.shape)

        frame_area = frame.shape[0] * frame.shape[1]
        plant_pixels = max(int(np.sum(plant_support > 0)), 1)
        leaf_pct = float(np.sum(leaf_mask > 0) / max(frame_area, 1) * 100.0)
        stress_canopy_pct = float(np.sum(stress_mask > 0) / plant_pixels * 100.0)
        stem_issue_pct = float(np.sum(cv2.bitwise_and(stem_mask, stress_mask) > 0) / plant_pixels * 100.0)
        fruit_pct = float(np.sum(fruit_mask > 0) / max(frame_area, 1) * 100.0)

        quality_score = float((quality_metrics or {}).get("quality_score", 70.0))
        early_risk_score = _clamp(
            stress_canopy_pct * 1.35 +
            stem_issue_pct * 1.7 +
            min(len(stress_regions) * 2.8, 24.0) +
            max(0.0, 55.0 - quality_score) * 0.18,
            0.0,
            100.0
        )
        confidence = _clamp(
            quality_score * 0.48 +
            _clamp(leaf_pct * 2.0, 0.0, 100.0) * 0.27 +
            (74.0 if leaf_regions else 40.0) * 0.15 +
            (68.0 if stem_regions or fruit_regions else 56.0) * 0.10,
            0.0,
            100.0
        )
        reference_prediction = self._classify_against_references(frame)
        if reference_prediction and reference_prediction.get("confidence", 0) >= 60:
            disease = reference_prediction.get("disease")
            disease_risk = {
                "healthy": 0.0,
                "healthy_soybean": 0.0,
                "apple_scab": 54.0,
                "black_rot": 68.0,
                "cedar_apple_rust": 76.0
            }.get(disease, early_risk_score)
            blend = _clamp(reference_prediction["confidence"] / 100.0, 0.35, 0.82)
            early_risk_score = _clamp(
                (1.0 - blend) * early_risk_score + blend * disease_risk,
                0.0,
                100.0
            )
            confidence = max(confidence, reference_prediction["confidence"])

        warnings: List[str] = []
        if leaf_pct < 6:
            warnings.append("Low visible canopy: use a closer leaf/canopy frame before trusting early disease risk.")
        if len(fruit_regions) == 0:
            warnings.append("No fruit-like objects were visible; relying on leaf, canopy, and stem stress cues.")
        if early_risk_score >= 45:
            warnings.append("Early stress pattern detected. Inspect highlighted leaves and stems in the field.")
        if quality_score < 50:
            warnings.append("Frame quality is limiting confidence; reacquire sharper footage if possible.")

        annotated = frame.copy()
        overlay = annotated.copy()
        overlay[leaf_mask > 0] = (40, 120, 40)
        overlay[stress_mask > 0] = (0, 165, 255)
        overlay[stem_mask > 0] = (80, 70, 40)
        overlay[fruit_mask > 0] = (40, 80, 220)
        cv2.addWeighted(overlay, 0.30, annotated, 0.70, 0, annotated)

        for region in leaf_regions[:8] + stress_regions[:12] + stem_regions[:8] + fruit_regions[:12]:
            x1, y1, x2, y2 = region["bbox"]
            color = tuple(region["color"])
            cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
            label = region["label"].replace("_", " ")
            cv2.putText(annotated, label[:22], (x1, max(18, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.48, color, 1)

        self._draw_overlay(annotated, early_risk_score, confidence, leaf_pct, stress_canopy_pct, len(fruit_regions))

        results = {
            "organ_counts": {
                "leaf_canopy_regions": len(leaf_regions),
                "stress_regions": len(stress_regions),
                "stem_or_branch_regions": len(stem_regions),
                "fruit_or_immature_fruit_regions": len(fruit_regions)
            },
            "coverage": {
                "leaf_canopy_percentage": round(leaf_pct, 2),
                "stress_in_canopy_percentage": round(stress_canopy_pct, 2),
                "stem_issue_percentage": round(stem_issue_pct, 2),
                "fruit_like_percentage": round(fruit_pct, 2)
            },
            "early_disease_risk_score": round(float(early_risk_score), 2),
            "early_disease_risk_level": self._classify_risk(early_risk_score),
            "analysis_confidence": round(float(confidence), 2),
            "reference_classifier": reference_prediction,
            "regions": {
                "leaf_canopy": self._strip_color(leaf_regions[:12]),
                "early_stress": self._strip_color(stress_regions[:12]),
                "stems": self._strip_color(stem_regions[:12]),
                "fruit": self._strip_color(fruit_regions[:12])
            },
            "warnings": warnings,
            "recommendations": self._recommendations(early_risk_score, stress_canopy_pct, len(fruit_regions), quality_score)
        }

        return annotated, results

    def _load_reference_samples(self) -> List[Dict]:
        manifest_path = Path(__file__).parent / "test_assets" / "real_plantvillage" / "manifest.json"
        if not manifest_path.exists():
            return []

        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return []

        base_dir = manifest_path.parent
        references: List[Dict] = []
        for item in manifest.get("samples", []):
            if item.get("role") != "reference":
                continue
            frame = cv2.imread(str(base_dir / item["filename"]))
            if frame is None:
                continue
            references.append({
                "id": item["id"],
                "label": item.get("label", item.get("disease", "unknown")),
                "disease": item.get("disease", "unknown"),
                "feature": self._reference_feature(frame)
            })
        return references

    def _reference_feature(self, frame: np.ndarray) -> np.ndarray:
        resized = cv2.resize(frame, (128, 128), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)
        lab = cv2.cvtColor(resized, cv2.COLOR_BGR2LAB)
        gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)

        hsv_hist = cv2.calcHist([hsv], [0, 1], None, [18, 8], [0, 180, 0, 256]).flatten()
        lab_hist = cv2.calcHist([lab], [1, 2], None, [8, 8], [0, 256, 0, 256]).flatten()
        cv2.normalize(hsv_hist, hsv_hist, 0, 1, cv2.NORM_MINMAX)
        cv2.normalize(lab_hist, lab_hist, 0, 1, cv2.NORM_MINMAX)

        exg = _normalize_to_uint8(_compute_excess_green(resized))
        texture = np.array([
            float(np.mean(hsv[:, :, 0])) / 180.0,
            float(np.mean(hsv[:, :, 1])) / 255.0,
            float(np.mean(hsv[:, :, 2])) / 255.0,
            float(np.std(gray)) / 128.0,
            float(cv2.Laplacian(gray, cv2.CV_64F).var()) / 1200.0,
            float(np.mean(exg)) / 255.0,
            float(np.std(exg)) / 128.0
        ], dtype=np.float32)
        return np.concatenate([hsv_hist.astype(np.float32), lab_hist.astype(np.float32), texture])

    def _classify_against_references(self, frame: np.ndarray) -> Optional[Dict]:
        if len(self.reference_samples) < 8:
            return None

        feature = self._reference_feature(frame)
        distances = []
        for sample in self.reference_samples:
            distance = float(np.linalg.norm(feature - sample["feature"]))
            distances.append((distance, sample))
        distances.sort(key=lambda item: item[0])
        neighbors = distances[:7]

        votes: Dict[str, float] = {}
        labels: Dict[str, str] = {}
        neighbor_payload = []
        for distance, sample in neighbors:
            weight = 1.0 / max(distance, 1e-6)
            disease = sample["disease"]
            votes[disease] = votes.get(disease, 0.0) + weight
            labels[disease] = sample["label"]
            neighbor_payload.append({
                "id": sample["id"],
                "disease": disease,
                "distance": round(distance, 4)
            })

        predicted = max(votes, key=votes.get)
        total_vote = sum(votes.values()) or 1.0
        confidence = _clamp((votes[predicted] / total_vote) * 100.0, 0.0, 100.0)

        return {
            "engine": "plantvillage_reference_knn",
            "disease": predicted,
            "label": labels.get(predicted, predicted),
            "confidence": round(float(confidence), 2),
            "neighbors": neighbor_payload
        }

    def _detect_stems(self, frame: np.ndarray, hsv: np.ndarray) -> np.ndarray:
        brown = cv2.inRange(hsv, np.array([5, 35, 25]), np.array([28, 210, 185]))
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 60, 145)
        stem = cv2.bitwise_and(brown, cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1))
        return cv2.morphologyEx(stem, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))

    def _detect_fruit_like_objects(self, hsv: np.ndarray, plant_support: np.ndarray) -> np.ndarray:
        red = cv2.bitwise_or(
            cv2.inRange(hsv, np.array([0, 60, 45]), np.array([12, 255, 255])),
            cv2.inRange(hsv, np.array([168, 60, 45]), np.array([180, 255, 255]))
        )
        yellow = cv2.inRange(hsv, np.array([18, 55, 60]), np.array([38, 255, 255]))
        # Green fruit is deliberately narrow to avoid treating ordinary leaves
        # as apples. Shape filtering below does the second half of that guard.
        immature_green = cv2.inRange(hsv, np.array([42, 65, 75]), np.array([78, 170, 235]))
        fruit = cv2.bitwise_or(cv2.bitwise_or(red, yellow), immature_green)
        support = cv2.dilate(plant_support, np.ones((21, 21), np.uint8), iterations=1)
        fruit = cv2.bitwise_and(fruit, support)
        return cv2.morphologyEx(fruit, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))

    def _fruit_regions_from_mask(self, mask: np.ndarray, shape: Tuple[int, int, int]) -> List[Dict]:
        frame_area = shape[0] * shape[1]
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        regions: List[Dict] = []
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < frame_area * 0.00025 or area > frame_area * 0.06:
                continue
            perimeter = cv2.arcLength(contour, True)
            if perimeter <= 0:
                continue
            circularity = 4.0 * np.pi * area / (perimeter * perimeter)
            x, y, w, h = cv2.boundingRect(contour)
            aspect = w / max(h, 1)
            if circularity < 0.42 or aspect < 0.45 or aspect > 2.2:
                continue
            regions.append({
                "label": "fruit_or_immature_fruit",
                "bbox": [int(x), int(y), int(x + w), int(y + h)],
                "area_percentage": round(float(area / max(frame_area, 1) * 100.0), 3),
                "aspect_ratio": round(float(aspect), 3),
                "circularity": round(float(circularity), 3),
                "color": [60, 120, 255]
            })
        regions.sort(key=lambda item: item["area_percentage"], reverse=True)
        return regions

    def _regions_from_mask(
        self,
        mask: np.ndarray,
        shape: Tuple[int, int, int],
        label: str,
        color: Tuple[int, int, int],
        min_area_ratio: float,
        max_area_ratio: float
    ) -> List[Dict]:
        frame_area = shape[0] * shape[1]
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        regions: List[Dict] = []
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < frame_area * min_area_ratio or area > frame_area * max_area_ratio:
                continue
            x, y, w, h = cv2.boundingRect(contour)
            aspect = w / max(h, 1)
            regions.append({
                "label": label,
                "bbox": [int(x), int(y), int(x + w), int(y + h)],
                "area_percentage": round(float(area / max(frame_area, 1) * 100.0), 3),
                "aspect_ratio": round(float(aspect), 3),
                "color": list(color)
            })
        regions.sort(key=lambda item: item["area_percentage"], reverse=True)
        return regions

    def _draw_overlay(self, frame: np.ndarray, risk: float, confidence: float, leaf_pct: float, stress_pct: float, fruit_count: int) -> None:
        panel = frame.copy()
        cv2.rectangle(panel, (12, 12), (520, 150), (0, 0, 0), -1)
        cv2.addWeighted(panel, 0.58, frame, 0.42, 0, frame)
        color = (0, 255, 0) if risk < 18 else (0, 220, 255) if risk < 45 else (0, 95, 255)
        lines = [
            f"UNIFIED PLANT VISION | EARLY RISK {risk:.1f}/100",
            f"Confidence {confidence:.1f}% | Leaf canopy {leaf_pct:.1f}%",
            f"Stress in canopy {stress_pct:.1f}% | Fruit-like regions {fruit_count}"
        ]
        y = 42
        for idx, line in enumerate(lines):
            cv2.putText(frame, line, (24, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color if idx == 0 else (255, 255, 255), 2)
            y += 36

    def _classify_risk(self, score: float) -> str:
        if score >= 72:
            return "Very High"
        if score >= 48:
            return "High"
        if score >= 28:
            return "Moderate"
        if score >= 12:
            return "Low"
        return "Minimal"

    def _recommendations(self, risk: float, stress_pct: float, fruit_count: int, quality_score: float) -> List[str]:
        recs: List[str] = []
        if risk >= 48:
            recs.append("Inspect highlighted stress regions within 24 hours and compare with nearby healthy plants.")
        elif risk >= 28:
            recs.append("Schedule a follow-up scan from the same angle to confirm whether stress is spreading.")
        else:
            recs.append("No strong early stress signal detected in this frame.")
        if stress_pct >= 12:
            recs.append("Check irrigation, nutrient deficiency, and leaf underside pests around highlighted canopy zones.")
        if fruit_count == 0:
            recs.append("Fruit is not required for this analysis; leaf and stem cues were used instead.")
        if quality_score < 50:
            recs.append("Use sharper, better exposed drone footage to improve confidence.")
        return recs

    def _strip_color(self, regions: List[Dict]) -> List[Dict]:
        return [{key: value for key, value in region.items() if key != "color"} for region in regions]


class AerialOrchardAnalyzer:
    """Experimental RGB calibration retained for offline benchmarks."""

    DEFAULT_PROFILE = {
        "version": "aerial-orchard-rgb-profile-v1",
        "model_type": "calibrated_aerial_rgb_profile",
        "training_source": "synthetic_high_altitude_apple_bootstrap_50",
        "health_bias": 54.0,
        "green_strength_weight": 0.34,
        "green_consistency_weight": 0.20,
        "stress_weight": 0.28,
        "stress_cap": 62.0,
        "severe_pressure_cap": 78.0,
        "severe_pressure_multiplier": 1.18,
        "signal_weights": {
            "chlorosis_or_scab": 0.82,
            "black_rot_or_necrosis": 1.35,
            "cedar_rust_or_red_stress": 1.05,
            "powdery_or_low_vigor": 2.20
        },
        "status_thresholds": {
            "healthy": 86.0,
            "moderate": 55.0
        },
        "dominance": {
            "minimum_signal": 2.0,
            "rust_vs_chlorosis": 0.45,
            "rust_vs_necrosis": 0.70,
            "rust_vs_powdery": 0.50,
            "necrosis_vs_chlorosis": 0.88,
            "necrosis_vs_rust": 0.72,
            "powdery_vs_others": 0.62
        }
    }

    def __init__(self, profile_path: Optional[str] = None):
        self.profile_path = Path(profile_path) if profile_path else Path(__file__).parent / "models" / "aerial_orchard_health_profile.json"
        self.profile, loaded = self._load_profile(self.profile_path)
        self.model_info = {
            "loaded": loaded,
            "path": str(self.profile_path) if loaded else None,
            "version": self.profile.get("version"),
            "model_type": self.profile.get("model_type"),
            "training_source": self.profile.get("training_source")
        }

    def _load_profile(self, profile_path: Path) -> Tuple[Dict, bool]:
        # A partial or unreadable calibration must never look like a loaded model.
        defaults = json.loads(json.dumps(self.DEFAULT_PROFILE))
        if not profile_path.is_file():
            return defaults, False
        try:
            values = json.loads(profile_path.read_text(encoding="utf-8"))
            if not isinstance(values, dict) or values.get("model_type") != defaults["model_type"]:
                return defaults, False
            if not self._valid_calibration(values, defaults):
                return defaults, False
        except (OSError, ValueError, OverflowError):
            return defaults, False
        return values, True

    @classmethod
    def _valid_calibration(cls, values, schema):
        if isinstance(schema, dict):
            return isinstance(values, dict) and all(
                cls._valid_calibration(values.get(key), expected) for key, expected in schema.items()
            )
        if isinstance(schema, str):
            return isinstance(values, str) and bool(values.strip())
        return type(values) in (float, int) and math.isfinite(values)

    def analyze(self, frame: np.ndarray) -> Tuple[np.ndarray, Dict]:
        original_h, original_w = frame.shape[:2]
        scale = min(1.0, 1400.0 / max(original_w, original_h))
        work = cv2.resize(frame, (int(original_w * scale), int(original_h * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else frame.copy()

        hsv = cv2.cvtColor(work, cv2.COLOR_BGR2HSV)
        gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
        exg = _normalize_to_uint8(_compute_excess_green(work))

        green_mask = cv2.inRange(hsv, np.array([25, 28, 28]), np.array([100, 255, 255]))
        _, exg_mask = cv2.threshold(exg, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        vegetation_mask = cv2.bitwise_and(green_mask, exg_mask)
        vegetation_mask = cv2.morphologyEx(vegetation_mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        vegetation_mask = cv2.morphologyEx(vegetation_mask, cv2.MORPH_CLOSE, np.ones((13, 13), np.uint8))

        yellow_mask = cv2.inRange(hsv, np.array([15, 32, 50]), np.array([44, 255, 255]))
        brown_mask = cv2.inRange(hsv, np.array([4, 35, 22]), np.array([26, 255, 178]))
        rust_mask = cv2.bitwise_or(
            cv2.inRange(hsv, np.array([0, 48, 38]), np.array([14, 255, 255])),
            cv2.inRange(hsv, np.array([168, 48, 38]), np.array([180, 255, 255]))
        )
        pale_mask = cv2.inRange(hsv, np.array([38, 12, 95]), np.array([92, 115, 245]))
        low_vigor_mask = cv2.inRange(exg, 0, 90)

        crown_stress_seed = cv2.bitwise_or(cv2.bitwise_or(yellow_mask, brown_mask), rust_mask)
        stress_seed = cv2.bitwise_or(crown_stress_seed, pale_mask)
        canopy_seed = cv2.bitwise_or(vegetation_mask, crown_stress_seed)
        canopy_seed = cv2.morphologyEx(canopy_seed, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        canopy_seed = cv2.morphologyEx(canopy_seed, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
        tree_segments = self._segment_tree_crowns(canopy_seed)

        canopy_context = cv2.dilate(canopy_seed, np.ones((5, 5), np.uint8), iterations=1)
        stress_mask = cv2.bitwise_and(stress_seed, canopy_context)
        low_vigor_mask = cv2.bitwise_and(low_vigor_mask, canopy_context)

        trees: List[Dict] = []
        annotated = work.copy()
        frame_area = work.shape[0] * work.shape[1]
        total_canopy_area = 0.0
        stressed_trees = 0
        healthy_trees = 0
        moderate_trees = 0

        for idx, contour in enumerate(tree_segments, start=1):
            area = cv2.contourArea(contour)
            if area < frame_area * 0.00028 or area > frame_area * 0.22:
                continue

            region_mask = np.zeros(canopy_seed.shape, dtype=np.uint8)
            cv2.drawContours(region_mask, [contour], -1, 255, -1)
            crown_mask = cv2.bitwise_and(region_mask, canopy_seed)
            crown_pixels = int(np.sum(crown_mask > 0))
            if crown_pixels < frame_area * 0.00022:
                continue

            crown_contours, _ = cv2.findContours(crown_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if not crown_contours:
                continue
            crown_contour = max(crown_contours, key=cv2.contourArea)
            x, y, w, h = cv2.boundingRect(crown_contour)
            area = float(crown_pixels)
            crown_context = cv2.dilate(crown_mask, np.ones((9, 9), np.uint8), iterations=1)
            crown_context = cv2.bitwise_and(crown_context, region_mask)
            stress_profile = self._stress_profile(
                crown_context,
                crown_pixels,
                yellow_mask,
                brown_mask,
                rust_mask,
                pale_mask,
                low_vigor_mask,
            )
            stress_pct = float(stress_profile["total_stress_percentage"])
            disease_signature = stress_profile["dominant_signature"]
            green_pixels = crown_mask > 0
            green_strength = float(np.mean(exg[green_pixels]) / 255.0 * 100.0) if crown_pixels else 0.0
            green_consistency = float(100.0 - min(np.std(exg[green_pixels]) / 1.25, 38.0)) if crown_pixels else 0.0
            severe_pressure = self._weighted_severe_pressure(stress_profile)
            health_score = _clamp(
                float(self.profile["health_bias"]) +
                green_strength * float(self.profile["green_strength_weight"]) +
                green_consistency * float(self.profile["green_consistency_weight"]) -
                min(severe_pressure, float(self.profile["severe_pressure_cap"])) * float(self.profile["severe_pressure_multiplier"]) -
                min(stress_pct, float(self.profile["stress_cap"])) * float(self.profile["stress_weight"]),
                0.0,
                100.0
            )
            thresholds = self.profile["status_thresholds"]
            status = "healthy" if health_score >= thresholds["healthy"] else "moderate" if health_score >= thresholds["moderate"] else "stressed"
            if status == "healthy":
                healthy_trees += 1
                color = (0, 190, 0)
            elif status == "moderate":
                moderate_trees += 1
                color = (0, 190, 255)
            else:
                stressed_trees += 1
                color = (0, 70, 255)

            total_canopy_area += area
            cv2.rectangle(annotated, (x, y), (x + w, y + h), color, 2)
            cv2.putText(annotated, f"#{len(trees)+1} {health_score:.0f}", (x, max(18, y - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.48, color, 2)

            trees.append({
                "id": len(trees) + 1,
                "bbox": [int(x / scale), int(y / scale), int((x + w) / scale), int((y + h) / scale)] if scale else [x, y, x + w, y + h],
                "health_score": round(float(health_score), 2),
                "status": status,
                "stress_percentage": round(float(stress_pct), 2),
                "dominant_stress_signature": disease_signature,
                "disease_signals": {
                    key: round(float(value), 2)
                    for key, value in stress_profile.items()
                    if key not in {"dominant_signature", "total_stress_percentage"}
                },
                "canopy_area_percentage": round(float(area / max(frame_area, 1) * 100.0), 3)
            })

        canopy_coverage = float(np.sum(canopy_seed > 0) / max(frame_area, 1) * 100.0)
        estimated_count = len(trees)
        avg_health = sum(t["health_score"] for t in trees) / max(estimated_count, 1)
        row_hint = self._estimate_row_structure(trees, work.shape)
        disease_summary = self._summarize_disease_signals(trees)
        confidence = _clamp(
            35.0 +
            min(estimated_count, 45) * 1.0 +
            _clamp(canopy_coverage, 0.0, 45.0) * 0.65 -
            (18.0 if estimated_count == 0 else 0.0),
            0.0,
            92.0
        )

        self._draw_summary(annotated, estimated_count, avg_health, canopy_coverage, confidence)
        if scale < 1:
            annotated = cv2.resize(annotated, (original_w, original_h), interpolation=cv2.INTER_LINEAR)

        return annotated, {
            "estimated_tree_count": estimated_count,
            "average_tree_health": round(float(avg_health), 2),
            "healthy_trees": healthy_trees,
            "moderate_trees": moderate_trees,
            "stressed_trees": stressed_trees,
            "canopy_coverage_percentage": round(float(canopy_coverage), 2),
            "analysis_confidence": round(float(confidence), 2),
            "row_structure": row_hint,
            "disease_signal_summary": disease_summary,
            "model": self.model_info,
            "trees": trees[:250],
            "warnings": self._warnings(estimated_count, confidence, canopy_coverage)
        }

    def is_reliable_aerial_scene(self, results: Dict, profile: str = "auto") -> bool:
        """Decide whether aerial tree-level output should drive crop-health scoring."""
        if profile == "off":
            return False
        if profile == "on":
            return results.get("estimated_tree_count", 0) > 0

        count = int(results.get("estimated_tree_count", 0) or 0)
        confidence = float(results.get("analysis_confidence", 0.0) or 0.0)
        canopy = float(results.get("canopy_coverage_percentage", 0.0) or 0.0)
        return count >= 3 and confidence >= 48.0 and canopy >= 2.0

    def _segment_tree_crowns(self, vegetation_mask: np.ndarray) -> List[np.ndarray]:
        dist = cv2.distanceTransform(vegetation_mask, cv2.DIST_L2, 5)
        max_dist = float(dist.max())
        if max_dist <= 0:
            return []

        kernel_size = max(15, int(min(vegetation_mask.shape[:2]) * 0.035))
        kernel = np.ones((kernel_size, kernel_size), np.uint8)
        local_max = (dist == cv2.dilate(dist, kernel)) & (dist > max(5.0, max_dist * 0.22))
        markers = np.zeros(vegetation_mask.shape, dtype=np.int32)
        num_labels, labels = cv2.connectedComponents(local_max.astype(np.uint8))
        markers[labels > 0] = labels[labels > 0]
        markers[vegetation_mask == 0] = -1

        rgb = cv2.cvtColor(vegetation_mask, cv2.COLOR_GRAY2BGR)
        cv2.watershed(rgb, markers)
        contours: List[np.ndarray] = []
        for marker_id in range(1, num_labels):
            mask = np.uint8(markers == marker_id) * 255
            if np.sum(mask > 0) == 0:
                continue
            found, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            contours.extend(found)

        if len(contours) < 3:
            found, _ = cv2.findContours(vegetation_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            contours = found
        return contours

    def _stress_profile(
        self,
        crown_context: np.ndarray,
        crown_pixels: int,
        yellow_mask: np.ndarray,
        brown_mask: np.ndarray,
        rust_mask: np.ndarray,
        pale_mask: np.ndarray,
        low_vigor_mask: np.ndarray,
    ) -> Dict:
        context = crown_context > 0
        denominator = max(crown_pixels, 1)
        chlorosis = float(np.sum((yellow_mask > 0) & context) / denominator * 100.0)
        necrosis = float(np.sum((brown_mask > 0) & context) / denominator * 100.0)
        rust = float(np.sum((rust_mask > 0) & context) / denominator * 100.0)
        pale = float(np.sum((pale_mask > 0) & context) / denominator * 100.0)
        low_vigor = float(np.sum((low_vigor_mask > 0) & context) / denominator * 100.0)
        powdery_low_vigor = max(pale, low_vigor * 0.55)
        signals = {
            "chlorosis_or_scab": chlorosis,
            "black_rot_or_necrosis": necrosis,
            "cedar_rust_or_red_stress": rust,
            "powdery_or_low_vigor": powdery_low_vigor,
        }
        dominant = self._dominant_stress_signature(signals)
        return {
            **signals,
            "total_stress_percentage": _clamp(
                chlorosis + necrosis + rust + powdery_low_vigor,
                0.0,
                100.0
            ),
            "dominant_signature": dominant,
        }

    def _dominant_stress_signature(self, signals: Dict[str, float]) -> str:
        strongest = max(signals, key=signals.get)
        dominance = self.profile["dominance"]
        if signals[strongest] < float(dominance["minimum_signal"]):
            return "healthy_canopy"

        chlorosis = signals.get("chlorosis_or_scab", 0.0)
        necrosis = signals.get("black_rot_or_necrosis", 0.0)
        rust = signals.get("cedar_rust_or_red_stress", 0.0)
        powdery = signals.get("powdery_or_low_vigor", 0.0)

        # Aerial RGB symptoms overlap after motion blur and compression.
        # Necrosis and rust carry higher agronomic severity, so keep them
        # dominant when they are a substantial share of the mixed signal.
        if (
            rust >= dominance["minimum_signal"] and
            rust >= chlorosis * dominance["rust_vs_chlorosis"] and
            rust >= necrosis * dominance["rust_vs_necrosis"] and
            rust >= powdery * dominance["rust_vs_powdery"]
        ):
            return "cedar_rust_or_red_stress"
        if (
            necrosis >= dominance["minimum_signal"] and
            necrosis >= chlorosis * dominance["necrosis_vs_chlorosis"] and
            necrosis >= rust * dominance["necrosis_vs_rust"]
        ):
            return "black_rot_or_necrosis"
        if (
            powdery >= dominance["minimum_signal"] and
            powdery >= max(chlorosis, necrosis, rust) * dominance["powdery_vs_others"]
        ):
            return "powdery_or_low_vigor"
        return strongest

    def _weighted_severe_pressure(self, stress_profile: Dict) -> float:
        weights = self.profile["signal_weights"]
        return float(sum(
            float(stress_profile.get(signature, 0.0)) * float(weight)
            for signature, weight in weights.items()
        ))

    def _summarize_disease_signals(self, trees: List[Dict]) -> Dict:
        if not trees:
            return {
                "dominant_signature": "unknown",
                "average_signal_pressure": {},
                "tree_signature_counts": {}
            }

        totals: Dict[str, float] = {}
        counts: Dict[str, int] = {}
        for tree in trees:
            signature = tree.get("dominant_stress_signature", "unknown")
            counts[signature] = counts.get(signature, 0) + 1
            for key, value in (tree.get("disease_signals") or {}).items():
                totals[key] = totals.get(key, 0.0) + float(value)

        average_pressure = {
            key: round(float(value / max(len(trees), 1)), 2)
            for key, value in totals.items()
        }
        dominant = self._dominant_stress_signature(average_pressure)
        if dominant == "healthy_canopy":
            dominant = max(counts, key=counts.get)
        return {
            "dominant_signature": dominant,
            "average_signal_pressure": average_pressure,
            "tree_signature_counts": counts
        }

    def _estimate_row_structure(self, trees: List[Dict], shape: Tuple[int, int, int]) -> Dict:
        if len(trees) < 4:
            return {"detected": False, "estimated_rows": 0}
        centers_y = sorted((tree["bbox"][1] + tree["bbox"][3]) / 2 for tree in trees)
        tolerance = max(18, shape[0] * 0.045)
        rows: List[List[float]] = []
        for y in centers_y:
            placed = False
            for row in rows:
                if abs(np.mean(row) - y) <= tolerance:
                    row.append(y)
                    placed = True
                    break
            if not placed:
                rows.append([y])
        populated = [row for row in rows if len(row) >= 2]
        return {
            "detected": len(populated) >= 2,
            "estimated_rows": len(populated),
            "trees_per_row_estimate": round(len(trees) / max(len(populated), 1), 1) if populated else None
        }

    def _draw_summary(self, frame: np.ndarray, count: int, avg_health: float, canopy: float, confidence: float) -> None:
        panel = frame.copy()
        cv2.rectangle(panel, (12, 12), (520, 142), (0, 0, 0), -1)
        cv2.addWeighted(panel, 0.58, frame, 0.42, 0, frame)
        lines = [
            f"AERIAL TREE ESTIMATE: {count} trees",
            f"Avg health {avg_health:.1f}% | Canopy {canopy:.1f}%",
            f"Confidence {confidence:.1f}%"
        ]
        y = 42
        for idx, line in enumerate(lines):
            cv2.putText(frame, line, (24, y), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255) if idx else (0, 255, 180), 2)
            y += 36

    def _warnings(self, count: int, confidence: float, canopy: float) -> List[str]:
        warnings: List[str] = []
        if count == 0:
            warnings.append("No separate tree crowns were detected; use a clearer overhead or wider orchard image.")
        if confidence < 55:
            warnings.append("Tree count is low confidence because crowns overlap, perspective is oblique, or canopy/background separation is weak.")
        if canopy < 8:
            warnings.append("Low vegetation coverage in frame; count may miss trees outside the visible canopy.")
        return warnings


# =====================================================================
# UNIFIED PROCESSOR
# =====================================================================

class ImageProcessor:
    """
    Unified processor with mode switching
    """
    
    def __init__(self):
        self.yolo = YOLOAnalyzer()
        self.cv = TraditionalCVAnalyzer()
        self.plant_organs = PlantOrganAnalyzer()
        self.preprocessor = FramePreprocessor()
        self.quality = FrameQualityAnalyzer()
        self.mode = 'yolo'  # 'yolo', 'cv', or 'both'
        self.camera = None
        self.camera_source = None
        self.static_frame = None
        self.camera_lock = threading.RLock()
        self._preview_lock = threading.Lock()
        self._generation = 0
        self.processing = False
        self._preview = None
        self.last_frame_timestamp = None

    def normalize_source(self, source):
        """Allow numeric cameras, RTSP URLs, and file paths."""
        if isinstance(source, int):
            return source
        if source is None:
            return 0

        source_text = str(source).strip()
        if source_text.isdigit():
            return int(source_text)
        return source_text
    
    def set_mode(self, mode: str):
        """Set processing mode"""
        if mode not in ['yolo', 'cv', 'both']:
            raise ValueError("Mode must be 'yolo', 'cv', or 'both'")
        with self.camera_lock:
            self.mode = mode
            self._generation += 1
            self._preview = None
        print(f"Processing mode set to: {mode.upper()}")
    
    def process_frame(self, frame, *, mode=None):
        """An upload may override the camera mode for this frame."""
        mode = self.mode if mode is None else mode
        quality_metrics = self.quality.analyze(frame)
        enhanced_frame, preprocessing_metadata = self.preprocessor.enhance(frame)
        organ_frame, organ_results = self.plant_organs.analyze(
            enhanced_frame,
            quality_metrics=quality_metrics
        )

        if mode == 'yolo':
            yolo_frame, yolo_results = self.yolo.detect(enhanced_frame)
            yolo_frame = self._blend_organ_overlay(yolo_frame, organ_frame)
            return yolo_frame, {
                'yolo': yolo_results,
                'plant_organs': organ_results,
                'quality': quality_metrics,
                'preprocessing': preprocessing_metadata,
                'fusion': self._fuse_results(yolo_results, None, quality_metrics, organ_results)
            }
        elif mode == 'cv':
            cv_frame, cv_results = self.cv.analyze(
                enhanced_frame,
                quality_metrics=quality_metrics,
                preprocessing_metadata=preprocessing_metadata
            )
            cv_frame = self._blend_organ_overlay(cv_frame, organ_frame)
            return cv_frame, {
                'cv': cv_results,
                'plant_organs': organ_results,
                'quality': quality_metrics,
                'preprocessing': preprocessing_metadata,
                'fusion': self._fuse_results(None, cv_results, quality_metrics, organ_results)
            }
        elif mode == 'both':
            yolo_frame, yolo_results = self.yolo.detect(enhanced_frame)
            cv_frame, cv_results = self.cv.analyze(
                enhanced_frame,
                quality_metrics=quality_metrics,
                preprocessing_metadata=preprocessing_metadata
            )
            fusion = self._fuse_results(yolo_results, cv_results, quality_metrics, organ_results)
            
            # Side-by-side
            h, w = frame.shape[:2]
            combined = np.zeros((h, w*2, 3), dtype=np.uint8)
            combined[:, :w] = yolo_frame
            combined[:, w:] = self._blend_organ_overlay(cv_frame, organ_frame)
            
            # Labels
            cv2.putText(combined, "YOLO MODE", (w//2-80, 30),
                       cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
            cv2.putText(combined, "CV MODE", (w + w//2-70, 30),
                       cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
            cv2.putText(
                combined,
                f"FUSED HEALTH {fusion['health_score']:.1f}/100 | CONF {fusion['analysis_confidence']:.1f}%",
                (20, h - 20),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (255, 255, 255),
                2
            )
            
            return combined, {
                'yolo': yolo_results,
                'cv': cv_results,
                'plant_organs': organ_results,
                'quality': quality_metrics,
                'preprocessing': preprocessing_metadata,
                'fusion': fusion
            }
        
        return frame, []

    def _blend_organ_overlay(self, base_frame: np.ndarray, organ_frame: np.ndarray) -> np.ndarray:
        """Add the plant-organ annotation layer without hiding the primary view."""
        if base_frame.shape != organ_frame.shape:
            organ_frame = cv2.resize(organ_frame, (base_frame.shape[1], base_frame.shape[0]))
        return cv2.addWeighted(base_frame, 0.64, organ_frame, 0.36, 0)

    def _fuse_results(
        self,
        yolo_results: Optional[Dict],
        cv_results: Optional[Dict],
        quality_metrics: Dict,
        organ_results: Optional[Dict] = None
    ) -> Dict:
        cv_health = float((cv_results or {}).get('overall_health_score', 0.0))
        cv_confidence = float((cv_results or {}).get('analysis_confidence', 55.0))
        quality_score = float(quality_metrics.get('quality_score', 60.0))
        yolo_detections = (yolo_results or {}).get('detections', [])
        yolo_engine = (yolo_results or {}).get('engine', 'cv_region_fallback')
        yolo_domain_specific = bool((yolo_results or {}).get('domain_specific', False))
        organ_risk = float((organ_results or {}).get('early_disease_risk_score', 0.0))
        organ_confidence = float((organ_results or {}).get('analysis_confidence', 55.0))
        organ_coverage = (organ_results or {}).get('coverage', {})
        leaf_pct = float(organ_coverage.get('leaf_canopy_percentage', 0.0))

        healthy_count = 0
        defective_count = 0
        for detection in yolo_detections:
            label = detection.get('class', '')
            if label == 'healthy':
                healthy_count += 1
            else:
                defective_count += 1

        detection_penalty = defective_count * (5.5 if yolo_domain_specific else 0.25)
        if not yolo_domain_specific:
            detection_penalty = min(detection_penalty, 5.0)
        healthy_bonus = healthy_count * 1.2
        engine_trust = 90.0 if yolo_domain_specific else 58.0
        organ_health = _clamp(
            100.0 -
            organ_risk * 1.15 -
            _clamp(18.0 - leaf_pct, 0.0, 18.0) * 1.1,
            0.0,
            100.0
        )

        if cv_results is None:
            fused_score = _clamp(
                0.58 * organ_health +
                0.30 * quality_score +
                0.12 * organ_confidence -
                detection_penalty +
                healthy_bonus,
                0.0,
                100.0
            )
        elif yolo_domain_specific:
            fused_score = _clamp(
                0.52 * cv_health +
                0.22 * organ_health +
                0.13 * quality_score +
                0.08 * cv_confidence +
                0.05 * healthy_bonus -
                detection_penalty,
                0.0,
                100.0
            )
        else:
            fused_score = _clamp(
                0.56 * organ_health +
                0.22 * cv_health +
                0.12 * quality_score +
                0.07 * organ_confidence +
                0.03 * healthy_bonus -
                detection_penalty,
                0.0,
                100.0
            )

        if (
            not yolo_domain_specific and
            organ_risk < 12.0 and
            quality_score >= 55.0 and
            leaf_pct >= 12.0
        ):
            fused_score = max(fused_score, 84.0 - organ_risk * 0.55)

        fused_confidence = _clamp(
            0.34 * quality_score +
            0.24 * cv_confidence +
            0.22 * organ_confidence +
            0.13 * engine_trust +
            0.07 * (100.0 if yolo_detections else 55.0),
            0.0,
            100.0
        )

        return {
            'health_score': round(float(fused_score), 2),
            'health_status': self.cv._classify_health(fused_score),
            'analysis_confidence': round(float(fused_confidence), 2),
            'yolo_engine': yolo_engine,
            'custom_model_active': yolo_domain_specific,
            'detections_considered': len(yolo_detections)
        }
    
    def start_camera(self, source=0):
        with self.camera_lock:
            return self._start_camera(source)

    def _start_camera(self, source):
        """Start camera capture"""
        normalized_source = self.normalize_source(source)
        source_path = Path(str(normalized_source)) if isinstance(normalized_source, str) else None
        image_suffixes = {'.jpg', '.jpeg', '.png', '.bmp', '.tif', '.tiff', '.webp'}

        self.stop_camera()

        if source_path and source_path.exists() and source_path.suffix.lower() in image_suffixes:
            frame = cv2.imread(str(source_path))
            if frame is None:
                raise RuntimeError("Cannot load the selected camera image")
            self.static_frame = frame
            self.camera = None
            self.camera_source = normalized_source
            self.processing = True
            print("✓ Static image source loaded")
            return

        self.camera = cv2.VideoCapture(normalized_source)
        if not self.camera.isOpened():
            self.camera.release()
            self.camera = None
            raise RuntimeError("Cannot open the selected camera source")

        self.static_frame = None
        self.camera_source = normalized_source
        self.processing = True
        print("✓ Camera started")
    
    def stop_camera(self):
        with self.camera_lock:
            self._generation += 1
            self._stop_camera()

    def _stop_camera(self):
        self.processing = False
        if self.camera is not None:
            self.camera.release()
        self.camera = None
        self.camera_source = None
        self.static_frame = None
        self._preview = None
        self.last_frame_timestamp = None
        print("✓ Camera stopped")

    def _read_source_frame(self):
        with self.camera_lock:
            if not self.processing:
                return None
            if self.static_frame is not None:
                return self.static_frame.copy()
            if self.camera is None:
                return None
            ok, frame = self.camera.read()
            return frame if ok else None

    def _capture(self, *, annotated, preview):
        with self.camera_lock:
            if not self.processing:
                return None, None, None, None
            mode, generation = self.mode, self._generation
            if preview and self._preview is not None:
                completed, image, analysis, stamp = self._preview
                if time.monotonic() - completed < .05:
                    return image, analysis, stamp, mode
            frame = self._read_source_frame()
            if frame is None:
                return None, None, None, None
            stamp = datetime.now().isoformat()

        processed, results = self.process_frame(frame, mode=mode)
        with self.camera_lock:
            if generation != self._generation:
                return None, None, None, None
            self.last_frame_timestamp = stamp
            if preview:
                self._preview = time.monotonic(), processed, results, stamp
            return processed if annotated else frame, results, stamp, mode

    def preview(self):
        # The MJPEG viewer and analysis socket can share the latest processed frame.
        with self._preview_lock:
            return self._capture(annotated=True, preview=True)

    def get_frame(self):
        return self.preview()[:2]

    def capture_snapshot(self, annotated=False, *, metadata=False):
        # Operator snapshots always acquire a fresh frame, even during preview.
        capture = self._capture(annotated=annotated, preview=False)
        if capture[0] is None:
            raise RuntimeError("No current camera frame available")
        return capture if metadata else capture[:2]

    def get_camera_status(self):
        """Expose current camera state for the dashboard."""
        return {
            "processing": self.processing,
            # Stream URLs can contain credentials. Only device numbers are public.
            "source": self.camera_source if isinstance(self.camera_source, int) else None,
            "source_kind": "static_image" if self.static_frame is not None else "stream",
            "mode": self.mode,
            "last_frame_timestamp": self.last_frame_timestamp
        }


# Global processor instance
processor = ImageProcessor()

# Isolated, crop-aware monitoring does not change the live detector's mode/stats.

def _monitoring_camera_frame():
    if not processor.processing:
        raise RuntimeError('Camera is not running; start it from Drone Control')
    return processor._read_source_frame()

app.include_router(make_monitoring_router(_monitoring_camera_frame))
from live_crop_stream import live_router
app.include_router(live_router(_monitoring_camera_frame))


from aerial_orchard_observations import AERIAL_METHOD, orchard_observations


def _aerial_profile_result(
    frame: np.ndarray, profile: str = "auto"
) -> Tuple[Optional[np.ndarray], Optional[Dict]]:
    """Render visible crown candidates for an explicitly selected or plausible wide view."""
    if profile == "off":
        return None, None
    results = orchard_observations(frame)
    candidates = results["candidates"]
    if profile == "auto" and len(candidates) < 3:
        return None, None
    if not candidates:
        return None, results

    annotated = frame.copy()
    h, w = frame.shape[:2]
    for index, candidate in enumerate(candidates, 1):
        x1, y1, x2, y2 = candidate["box"]
        corner = int(x1 * w), int(y1 * h)
        end = min(w - 1, int(x2 * w)), min(h - 1, int(y2 * h))
        color = (0, 191, 255) if candidate["appearance"] == "inspect_yellow" else (230, 180, 35)
        cv2.rectangle(annotated, corner, end, color, 2)
        cv2.putText(annotated, str(index), (corner[0], max(12, corner[1] - 4)),
                    cv2.FONT_HERSHEY_SIMPLEX, .5, color, 1, cv2.LINE_AA)
    return annotated, results

# =====================================================================
# API ENDPOINTS
# =====================================================================

class ProcessingMode(BaseModel):
    mode: Literal['yolo', 'cv', 'both']

@app.post("/api/processing/mode")
async def set_processing_mode(config: ProcessingMode):
    """Set image processing mode"""
    try:
        processor.set_mode(config.mode)
        return {"status": "success", "mode": config.mode}
    except Exception as e:
        return {"status": "error", "message": str(e)}

@app.get("/api/processing/mode")
async def get_processing_mode():
    """Get current processing mode"""
    return {"mode": processor.mode}

class CameraInput(BaseModel):
    source: str


@app.post("/api/camera/start")
def start_camera(source: str = "0", camera: Optional[CameraInput] = None):
    """Use a JSON body for stream URLs. Keep the query argument for older clients."""
    try:
        processor.start_camera(camera.source if camera is not None else source)
        return {"status": "success", "message": "Camera started"}
    except Exception as exc:
        raise HTTPException(400, "Could not open the camera. Check the source and device permissions.") from exc

@app.post("/api/camera/stop")
def stop_camera():
    """Stop camera"""
    try:
        processor.stop_camera()
        return {"status": "success", "message": "Camera stopped"}
    except Exception as e:
        return {"status": "error", "message": str(e)}

@app.get("/api/camera/status")
async def get_camera_status():
    """Get current camera runtime status."""
    return processor.get_camera_status()

@app.get("/api/camera/frame")
def get_camera_frame(annotated: bool = False):
    """Capture a single frame for mission logging or operator review."""
    try:
        frame, results, stamp, mode = processor.capture_snapshot(annotated=annotated, metadata=True)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    ok, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
    if not ok:
        raise HTTPException(status_code=500, detail="Failed to encode captured frame")

    headers = {
        "X-Capture-Timestamp": stamp,
        "X-Processing-Mode": mode
    }

    if isinstance(results, dict):
        fusion = results.get("fusion") if isinstance(results.get("fusion"), dict) else {}
        quality = results.get("quality") if isinstance(results.get("quality"), dict) else {}

        if fusion:
            headers["X-Health-Score"] = str(fusion.get("health_score", ""))
            headers["X-Analysis-Confidence"] = str(fusion.get("analysis_confidence", ""))
            headers["X-Yolo-Engine"] = str(fusion.get("yolo_engine", ""))
        elif "cv" in results and isinstance(results["cv"], dict):
            headers["X-Health-Score"] = str(results["cv"].get("overall_health_score", ""))
        elif "overall_health_score" in results:
            headers["X-Health-Score"] = str(results.get("overall_health_score", ""))

        if quality:
            headers["X-Quality-Score"] = str(quality.get("quality_score", ""))

    return StreamingResponse(
        BytesIO(buffer.tobytes()),
        media_type="image/jpeg",
        headers=headers
    )

@app.get("/api/camera/stream")
async def video_stream():
    """Stream processed video"""
    def generate():
        while processor.processing:
            started = time.monotonic()
            annotated_frame, results = processor.get_frame()
            if annotated_frame is None:
                break
            
            # Encode to JPEG
            ret, buffer = cv2.imencode('.jpg', annotated_frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ret:
                break
            frame_bytes = buffer.tobytes()
            
            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n')
            time.sleep(max(0, .05 - (time.monotonic() - started)))
    
    return StreamingResponse(generate(), media_type="multipart/x-mixed-replace; boundary=frame")

@app.websocket("/ws/analysis")
async def analysis_websocket(websocket: WebSocket):
    """WebSocket for real-time analysis data"""
    await websocket.accept()
    print("✓ Analysis WebSocket connected")
    
    try:
        while processor.processing:
            frame, results, stamp, mode = await asyncio.to_thread(processor.preview)
            if frame is not None:
                await websocket.send_json({
                    'mode': mode, 'results': results, 'timestamp': stamp,
                    'yolo_stats': processor.yolo.get_stats() if mode in ('yolo', 'both') else None,
                })
            await asyncio.sleep(.5)
        await websocket.close()
    except (WebSocketDisconnect, OSError):
        return


@app.get("/api/stats/yolo")
async def get_yolo_stats():
    """Get YOLO detection statistics"""
    return processor.yolo.get_stats()

@app.post("/api/stats/reset")
async def reset_stats():
    """Reset all statistics"""
    processor.yolo.reset_stats()
    return {"status": "success", "message": "Statistics reset"}


@app.post("/api/analyze/image")
@_bounded_upload
def analyze_uploaded_image(
    file: UploadFile = File(...),
    mode: Literal["yolo", "cv", "both"] = Query("both"),
    crop_type: Literal["apple", "soybean"] = Query("apple"),
    aerial_profile: Literal["auto", "on", "off"] = Query("auto")
):
    """Analyze a still image with the unified plant-vision pipeline."""
    if crop_type == "soybean":
        raise HTTPException(422, "Soybean requires /api/monitoring/image with crop=soybean. Legacy orchard scores are not applicable to soybean.")
    frame = _read_upload_image(file)
    annotated, results = processor.process_frame(frame, mode=mode)
    aerial_annotated, aerial_results = _aerial_profile_result(frame, profile=aerial_profile)
    if aerial_annotated is not None:
        annotated = aerial_annotated
    results["aerial_orchard"] = aerial_results

    return {
        "status": "success",
        "source": {
            "filename": file.filename,
            "media_type": "image",
            "crop_type": crop_type,
            "width": int(frame.shape[1]),
            "height": int(frame.shape[0])
        },
        "results": results,
        "visualization": _image_to_base64(annotated),
        "original": _image_to_base64(frame, quality=82)
    }


@app.post("/api/analyze/video")
@_bounded_upload
def analyze_uploaded_video(
    file: UploadFile = File(...),
    mode: Literal["yolo", "cv", "both"] = Query("both"),
    sample_every: int = Query(15, ge=1, le=180),
    max_frames: int = Query(90, ge=1, le=600),
    crop_type: Literal["apple", "soybean"] = Query("apple"),
    aerial_profile: Literal["auto", "on", "off"] = Query("auto")
):
    """Analyze sampled frames from drone footage or uploaded camera video."""
    if crop_type == "soybean":
        raise HTTPException(422, "Soybean requires /api/monitoring/video with crop=soybean. Legacy orchard scores are not applicable to soybean.")
    suffix = Path(file.filename or "upload.mp4").suffix or ".mp4"
    temp_path = None
    cap = None
    frame_summaries: List[Dict] = []
    preview_frames: List[Dict] = []

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            temp_path = tmp.name
            size = 0
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_VIDEO:
                    raise HTTPException(413, 'Video exceeds 512 MiB')
                tmp.write(chunk)

        cap = cv2.VideoCapture(temp_path)
        if not cap.isOpened():
            raise HTTPException(status_code=400, detail="Uploaded file is not a readable video")

        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
        count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if not math.isfinite(fps) or fps <= 0 or not math.isfinite(count) or count < 1:
            raise HTTPException(400, 'Video needs a valid frame count and frame rate')
        total_source_frames = int(count)
        if cap.get(cv2.CAP_PROP_FRAME_WIDTH) * cap.get(cv2.CAP_PROP_FRAME_HEIGHT) > 9_000_000:
            raise HTTPException(413, 'Video exceeds 9 megapixels')
        started = time.monotonic()
        for frame_index in range(max_frames * sample_every):
            if time.monotonic() - started > 90:
                raise HTTPException(408, 'Video analysis exceeded 90 seconds. Use a shorter clip.')
            # Decode dependent frames, but only convert requested ones to BGR.
            if not cap.grab():
                break
            if frame_index % sample_every == 0:
                ok, frame = cap.retrieve()
                if not ok or frame is None:
                    raise HTTPException(400, 'Video frame could not be decoded')
                if frame.shape[0] * frame.shape[1] > 9_000_000:
                    raise HTTPException(413, 'Decoded video frame exceeds 9 megapixels')
                annotated, results = processor.process_frame(frame, mode=mode)
                aerial_annotated, aerial_results = _aerial_profile_result(frame, profile=aerial_profile)
                if aerial_annotated is not None:
                    annotated = aerial_annotated
                fusion = results.get("fusion", {}) if isinstance(results, dict) else {}
                organs = results.get("plant_organs", {}) if isinstance(results, dict) else {}
                summary = {
                    "frame_index": frame_index,
                    "timestamp_seconds": round(frame_index / fps, 2) if fps else None,
                    "health_score": fusion.get("health_score"),
                    "analysis_confidence": fusion.get("analysis_confidence"),
                    "crop_health_score": fusion.get("health_score"),
                    "early_disease_risk_score": organs.get("early_disease_risk_score"),
                    "early_disease_risk_level": organs.get("early_disease_risk_level"),
                    "organ_counts": organs.get("organ_counts", {}),
                    "aerial_orchard": aerial_results
                }
                frame_summaries.append(summary)

                if len(preview_frames) < 8:
                    preview_frames.append({
                        **summary,
                        "visualization": _image_to_base64(annotated, quality=78)
                    })
                if len(frame_summaries) >= max_frames:
                    break

    finally:
        if cap is not None:
            cap.release()
        if temp_path and os.path.exists(temp_path):
            os.unlink(temp_path)

    if not frame_summaries:
        raise HTTPException(status_code=400, detail="No frames could be sampled from this video")

    health_values = [item["health_score"] for item in frame_summaries if item.get("health_score") is not None]
    risk_values = [item["early_disease_risk_score"] for item in frame_summaries if item.get("early_disease_risk_score") is not None]
    average_health = sum(health_values) / max(len(health_values), 1)
    average_risk = sum(risk_values) / max(len(risk_values), 1)

    return {
        "status": "success",
        "source": {
            "filename": file.filename,
            "media_type": "video",
            "crop_type": crop_type,
            "fps": round(fps, 3) if fps else None,
            "source_frame_count": total_source_frames,
            "sample_every": sample_every,
            "sampled_frames": len(frame_summaries),
            "aerial_profile": aerial_profile
        },
        "summary": {
            "average_health_score": round(float(average_health), 2),
            "average_early_disease_risk_score": round(float(average_risk), 2),
            "aerial_frames_used": sum(
                1 for item in frame_summaries if (item["aerial_orchard"] or {}).get("visible_candidates")
            ),
            "average_aerial_tree_health_score": None,
            "worst_risk_frame": max(frame_summaries, key=lambda item: item.get("early_disease_risk_score") or 0),
            "lowest_health_frame": min(frame_summaries, key=lambda item: item.get("health_score") if item.get("health_score") is not None else 101)
        },
        "frames": frame_summaries,
        "preview_frames": preview_frames
    }


def _aerial_sample_specs() -> List[Dict]:
    base_dir = Path(__file__).parent / "test_assets" / "real_aerial_orchard"
    manifest_path = base_dir / "manifest.json"
    if not manifest_path.exists():
        return []
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    specs: List[Dict] = []
    for item in manifest.get("samples", []):
        specs.append({
            **item,
            "local_path": str(base_dir / item["filename"])
        })
    return specs


def _load_aerial_sample_frame(spec: Dict) -> np.ndarray:
    frame = cv2.imread(spec["local_path"])
    if frame is None:
        raise HTTPException(status_code=500, detail=f"Aerial sample is missing or unreadable: {spec['id']}")
    return frame


@app.post("/api/aerial/analyze")
@_bounded_upload
def analyze_aerial_image(file: UploadFile = File(...)):
    """Locate visible canopy candidates in an uploaded aerial or wide orchard image."""
    frame = _read_upload_image(file)
    annotated, results = _aerial_profile_result(frame, profile="on")
    return {
        "status": "success",
        "source": {
            "filename": file.filename,
            "media_type": "aerial_image",
            "width": int(frame.shape[1]),
            "height": int(frame.shape[0])
        },
        "results": results,
        "visualization": _image_to_base64(frame if annotated is None else annotated, quality=84),
        "original": _image_to_base64(frame, quality=82)
    }


@app.get("/api/aerial/model")
async def get_aerial_model_info():
    """Return the provenance of the aerial orchard observation method."""
    return {
        "status": "success",
        "model": {"method": AERIAL_METHOD, "field_validated": False, "trained_model": None}
    }


@app.get("/api/aerial/test-samples")
def get_aerial_test_samples():
    """Return real multi-tree aerial/wide orchard images."""
    specs = _aerial_sample_specs()
    if not specs:
        raise HTTPException(status_code=500, detail="No aerial orchard samples found")
    samples = []
    for spec in specs:
        frame = _load_aerial_sample_frame(spec)
        samples.append({
            "id": spec["id"],
            "name": spec["name"],
            "expected": spec["expected"],
            "source_dataset": spec["source_dataset"],
            "page": spec["page"],
            "image": _image_to_base64(frame, quality=80)
        })
    return {"sample_type": "real_aerial_orchard", "samples": samples}


@app.get("/api/aerial/test-samples/run")
async def run_aerial_test_samples():
    return await asyncio.to_thread(_aerial_test_results)


def _aerial_test_results():
    """Run canopy candidate detection on real aerial or wide orchard samples."""
    specs = _aerial_sample_specs()
    if not specs:
        raise HTTPException(status_code=500, detail="No aerial orchard samples found")
    results = []
    for spec in specs:
        frame = _load_aerial_sample_frame(spec)
        annotated, analysis = _aerial_profile_result(frame, profile="on")
        results.append({
            "id": spec["id"],
            "name": spec["name"],
            "expected": spec["expected"],
            "source_dataset": spec["source_dataset"],
            "page": spec["page"],
            "original": _image_to_base64(frame, quality=80),
            "visualization": _image_to_base64(frame if annotated is None else annotated, quality=84),
            "results": analysis
        })
    return {
        "status": "success",
        "sample_type": "real_aerial_orchard",
        "generated_at": datetime.now().isoformat(),
        "results": results
    }


def _real_test_sample_specs() -> List[Dict]:
    base_dir = Path(__file__).parent / "test_assets" / "real_plantvillage"
    manifest_path = base_dir / "manifest.json"
    if not manifest_path.exists():
        return []

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    specs: List[Dict] = []
    for item in manifest.get("samples", []):
        label = item.get("label", "PlantVillage sample")
        if item.get("role") != "visible_test":
            continue
        specs.append({
            "id": item["id"],
            "name": label,
            "dataset_label": label,
            "expected": "Real PlantVillage photo; compare the highlighted leaf stress/organ cues with the dataset label.",
            "filename": item["filename"],
            "local_path": str(base_dir / item["filename"]),
            "source_url": item.get("source_url"),
            "source_dataset": manifest.get("source", "spMohanty/PlantVillage-Dataset")
        })
    return specs


def _load_real_sample_frame(spec: Dict) -> np.ndarray:
    frame = cv2.imread(spec["local_path"])
    if frame is None:
        raise HTTPException(status_code=500, detail=f"Real test sample is missing or unreadable: {spec['id']}")
    return frame


@app.get("/api/test-samples")
def get_test_samples():
    """Return real PlantVillage samples for dashboard-visible testing."""
    samples = []
    real_specs = _real_test_sample_specs()
    if not real_specs:
        raise HTTPException(
            status_code=500,
            detail="No real PlantVillage test assets found in backend/test_assets/real_plantvillage"
        )

    for spec in real_specs:
        frame = _load_real_sample_frame(spec)
        samples.append({
            "id": spec["id"],
            "name": spec["name"],
            "dataset_label": spec["dataset_label"],
            "expected": spec["expected"],
            "source_dataset": spec["source_dataset"],
            "source_url": spec["source_url"],
            "image": _image_to_base64(frame, quality=82)
        })
    return {"sample_type": "real", "samples": samples}


@app.get("/api/test-samples/run")
@_bounded_upload
def run_test_samples(mode: Literal["yolo", "cv", "both"] = "both"):
    """Run the unified processor against all real PlantVillage test photos."""
    results = []
    real_specs = _real_test_sample_specs()
    if not real_specs:
        raise HTTPException(
            status_code=500,
            detail="No real PlantVillage test assets found in backend/test_assets/real_plantvillage"
        )

    for spec in real_specs:
        frame = _load_real_sample_frame(spec)
        annotated, analysis = processor.process_frame(frame, mode=mode)
        results.append({
            "id": spec["id"],
            "name": spec["name"],
            "dataset_label": spec["dataset_label"],
            "expected": spec["expected"],
            "source_dataset": spec["source_dataset"],
            "source_url": spec["source_url"],
            "original": _image_to_base64(frame, quality=80),
            "visualization": _image_to_base64(annotated, quality=82),
            "results": analysis
        })

    return {
        "status": "success",
        "mode": mode,
        "sample_type": "real",
        "generated_at": datetime.now().isoformat(),
        "results": results
    }

# =====================================================================
# RUN SERVER
# =====================================================================

if __name__ == "__main__":
    import uvicorn
    
    print("="*60)
    print("Starting AgriVision Image Processor API")
    print("="*60)
    print("Image Processing API: http://localhost:8001")
    print("Video Stream: http://localhost:8001/api/camera/stream")
    print("WebSocket Analysis: ws://localhost:8001/ws/analysis")
    print("="*60)
    
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8001,
        log_level="info"
    )
