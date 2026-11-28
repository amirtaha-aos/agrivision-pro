"""
Crop Health Detection System
Detects diseases in apple and soybean crops using custom YOLOv8 models
Falls back to honest CV stress analysis when domain-specific models are unavailable
Generates health maps and 2D contours of damaged areas
"""

import cv2
import numpy as np
try:
    from ultralytics import YOLO
    YOLO_AVAILABLE = True
except ImportError:
    print("Warning: ultralytics not installed. Crop health detection disabled.")
    YOLO_AVAILABLE = False
    YOLO = None
from PIL import Image
import json
from typing import Dict, List, Tuple, Optional
from pathlib import Path
from vision_core import (
    FramePreprocessor,
    FrameQualityAnalyzer,
    VegetationStressSegmenter,
    _clamp,
    _normalize_uint8,
    _compute_excess_green,
    _clean_mask,
)


class CropHealthDetector:
    """
    Comprehensive crop health detection system for agricultural monitoring
    """

    def __init__(self):
        """Initialize crop health detector with pre-trained models"""
        self.preprocessor = FramePreprocessor()
        self.quality_analyzer = FrameQualityAnalyzer()
        self.segmenter = VegetationStressSegmenter()
        self.models = {
            'apple': None,
            'soybean': None
        }
        self.model_metadata = {
            'apple': {
                'loaded': False,
                'domain_specific': False,
                'engine': 'cv_fallback',
                'model_path': None
            },
            'soybean': {
                'loaded': False,
                'domain_specific': False,
                'engine': 'cv_fallback',
                'model_path': None
            }
        }

        # Disease classes for each crop type
        self.disease_classes = {
            'apple': [
                'healthy',
                'apple_scab',
                'black_rot',
                'cedar_apple_rust',
                'powdery_mildew'
            ],
            'soybean': [
                'healthy',
                'bacterial_blight',
                'caterpillar',
                'diabrotica_speciosa',
                'downy_mildew',
                'mosaic_virus',
                'powdery_mildew',
                'rust'
            ]
        }

        # Initialize models
        self._load_models()

    def _preprocess_image(self, image: np.ndarray) -> np.ndarray:
        """
        Preprocess image for improved detection accuracy

        Args:
            image: Input image as numpy array

        Returns:
            Preprocessed image
        """
        enhanced, _ = self.preprocessor.enhance(image)
        return enhanced

    def _analyze_quality(self, image: np.ndarray) -> Dict:
        """Estimate how trustworthy this frame is for agronomic inference."""
        return self.quality_analyzer.analyze(image)

    def _load_models(self):
        """Load YOLOv8 models for each crop type"""
        model_dir = Path(__file__).parent / 'models'
        model_dir.mkdir(exist_ok=True)

        model_paths = {
            'apple': model_dir / 'apple_disease_detector.pt',
            'soybean': model_dir / 'soybean_disease_detector.pt'
        }

        if not YOLO_AVAILABLE:
            print("⚠️ YOLO runtime unavailable. Crop health detector will use CV fallback only.")
            return

        for crop_type, model_path in model_paths.items():
            if model_path.exists():
                self.models[crop_type] = YOLO(str(model_path))
                self.model_metadata[crop_type] = {
                    'loaded': True,
                    'domain_specific': True,
                    'engine': 'custom_yolo',
                    'model_path': str(model_path)
                }
                print(f"✓ Loaded custom {crop_type} detector: {model_path.name}")
            else:
                self.models[crop_type] = None
                self.model_metadata[crop_type] = {
                    'loaded': False,
                    'domain_specific': False,
                    'engine': 'cv_fallback',
                    'model_path': None
                }
                print(
                    f"⚠️ {crop_type.title()} model not found. "
                    "Using honest CV stress analysis instead of generic COCO detections."
                )

    def load_model(self, crop_type: str, model_path: str):
        """
        Load a specific model for a crop type

        Args:
            crop_type: Type of crop ('apple' or 'soybean')
            model_path: Path to the model file
        """
        if crop_type not in self.models:
            raise ValueError(f"Unsupported crop type: {crop_type}")

        if not YOLO_AVAILABLE:
            raise RuntimeError("YOLO not available")

        # Load the new model
        self.models[crop_type] = YOLO(model_path)
        self.model_metadata[crop_type] = {
            'loaded': True,
            'domain_specific': True,
            'engine': 'custom_yolo',
            'model_path': model_path
        }
        print(f"✓ Loaded model for {crop_type}: {model_path}")

    def detect_diseases(self, image: np.ndarray, crop_type: str, confidence_threshold: float = 0.65, use_preprocessing: bool = True) -> Dict:
        """
        Detect diseases in crop image with HIGH ACCURACY settings

        Args:
            image: Input image as numpy array
            crop_type: Type of crop ('apple' or 'soybean')
            confidence_threshold: Minimum confidence for detection (default: 0.65 for high precision)
            use_preprocessing: Apply image enhancement preprocessing (default: True for better accuracy)

        Returns:
            Dictionary containing detection results and health metrics
        """
        if crop_type not in self.models:
            raise ValueError(f"Unsupported crop type: {crop_type}")

        model = self.models[crop_type]
        model_info = self.model_metadata[crop_type]

        processed_image = self._preprocess_image(image) if use_preprocessing else image.copy()
        quality_metrics = self._analyze_quality(processed_image)

        if model is None:
            return self._fallback_detect(
                processed_image,
                crop_type=crop_type,
                quality_metrics=quality_metrics,
                preprocessing_applied=use_preprocessing
            )

        results = model(
            processed_image,
            conf=confidence_threshold,
            iou=0.5,
            agnostic_nms=False,
            max_det=300,
            imgsz=1280,
            verbose=False
        )

        detections = []
        disease_counts = {}
        frame_area = processed_image.shape[0] * processed_image.shape[1]
        affected_area = 0.0

        for result in results:
            boxes = result.boxes
            for box in boxes:
                cls_id = int(box.cls[0])
                confidence = float(box.conf[0])
                bbox = box.xyxy[0].cpu().numpy()
                x1, y1, x2, y2 = map(int, bbox.tolist())
                area = max(1, (x2 - x1) * (y2 - y1))
                if area < frame_area * 0.0005 or area > frame_area * 0.6:
                    continue

                if cls_id < len(self.disease_classes[crop_type]):
                    disease_name = self.disease_classes[crop_type][cls_id]
                else:
                    disease_name = f"class_{cls_id}"

                is_healthy = disease_name == 'healthy'
                detection = {
                    'disease': disease_name,
                    'confidence': confidence,
                    'bbox': [x1, y1, x2, y2],
                    'is_healthy': is_healthy,
                    'source': 'custom_model'
                }
                detections.append(detection)

                disease_counts[disease_name] = disease_counts.get(disease_name, 0) + 1
                if not is_healthy:
                    affected_area += area

        total_detections = len(detections)
        healthy_count = disease_counts.get('healthy', 0)
        quality_penalty = max(0.0, 55.0 - quality_metrics['quality_score']) * 0.35
        disease_coverage_pct = (affected_area / max(frame_area, 1)) * 100.0
        disease_risk_score = self._calculate_disease_risk_score(
            disease_coverage_pct=disease_coverage_pct,
            affected_canopy_pct=disease_coverage_pct,
            severe_hotspots=sum(1 for d in detections if not d.get('is_healthy') and d.get('confidence', 0) >= 0.75),
            total_hotspots=sum(1 for d in detections if not d.get('is_healthy')),
            quality_score=quality_metrics['quality_score']
        )
        if total_detections > 0:
            health_percentage = (
                (healthy_count / total_detections) * 100.0
            ) - (disease_coverage_pct * 0.35) - quality_penalty
        else:
            health_percentage = 100.0 - quality_penalty

        health_percentage = _clamp(float(health_percentage), 0.0, 100.0)
        analysis_confidence = _clamp(
            0.65 * quality_metrics['quality_score'] +
            0.35 * (92.0 if detections else 76.0),
            0.0,
            100.0
        )

        warnings: List[str] = []
        if quality_metrics['quality_score'] < 50:
            warnings.append("Frame quality is limiting disease confidence; reacquire a sharper or better exposed image.")
        yield_risk_score = self._estimate_yield_risk(
            health_percentage=health_percentage,
            disease_risk_score=disease_risk_score,
            vegetation_percentage=100.0,
            confidence=analysis_confidence
        )

        return {
            'crop_type': crop_type,
            'detections': detections,
            'disease_counts': disease_counts,
            'total_detections': total_detections,
            'health_percentage': health_percentage,
            'status': self._get_health_status(health_percentage),
            'analysis_confidence': round(float(analysis_confidence), 2),
            'quality_metrics': quality_metrics,
            'model_source': model_info['model_path'] or 'custom_yolo',
            'domain_specific': model_info['domain_specific'],
            'engine': model_info['engine'],
            'fallback_used': False,
            'preprocessing_applied': use_preprocessing,
            'warnings': warnings,
            'area_metrics': {
                'disease_coverage_percentage': round(float(disease_coverage_pct), 2)
            },
            'agronomic_risk': {
                'disease_risk_score': round(float(disease_risk_score), 2),
                'disease_risk_level': self._classify_risk(disease_risk_score),
                'yield_risk_score': round(float(yield_risk_score), 2),
                'yield_risk_level': self._classify_risk(yield_risk_score)
            }
        }

    def _fallback_detect(
        self,
        image: np.ndarray,
        crop_type: str,
        quality_metrics: Dict,
        preprocessing_applied: bool
    ) -> Dict:
        """Region-based stress analysis when no crop-specific model is available."""
        segmentation = self.segmenter.segment(image)
        plant_support_mask = segmentation["vegetation_mask"]
        stressed_mask = segmentation["stressed_mask"]
        necrotic_mask = segmentation["necrotic_mask"]
        healthy_mask = segmentation["healthy_mask"]
        hotspots = segmentation["hotspots"]
        segment_metrics = segmentation["metrics"]

        total_pixels = image.shape[0] * image.shape[1]
        vegetation_pixels = int(np.sum(plant_support_mask > 0))
        vegetation_pct = float(segment_metrics["vegetation_percentage"])
        stressed_pct = float(segment_metrics["stressed_coverage_percentage"])
        necrotic_pct = float(segment_metrics["necrotic_coverage_percentage"])
        stressed_in_canopy = float(segment_metrics["stressed_canopy_percentage"])
        necrotic_in_canopy = float(segment_metrics["necrotic_canopy_percentage"])
        healthy_canopy = float(segment_metrics["healthy_canopy_percentage"])

        hotspot_mask = cv2.bitwise_or(stressed_mask, necrotic_mask)

        detections: List[Dict] = []
        disease_counts: Dict[str, int] = {}
        warnings: List[str] = []
        frame_area = total_pixels
        severe_hotspots = 0

        for hotspot in hotspots:
            x1, y1, x2, y2 = hotspot["bbox"]
            area = float(hotspot.get("area", 0.0))
            necrotic_ratio = float(hotspot.get("necrotic_ratio", 0.0))
            disease_name = 'necrotic_region' if necrotic_ratio > 0.18 else 'stress_region'
            confidence = _clamp(
                0.42 + (area / max(frame_area * 0.08, 1.0)) + (necrotic_ratio * 0.18),
                0.42,
                0.89
            )
            severity = hotspot.get("severity", "mild")
            if severity == 'severe':
                severe_hotspots += 1

            detections.append({
                'disease': disease_name,
                'confidence': round(float(confidence), 3),
                'bbox': [int(x1), int(y1), int(x2), int(y2)],
                'is_healthy': False,
                'source': 'cv_fallback',
                'severity': severity
            })
            disease_counts[disease_name] = disease_counts.get(disease_name, 0) + 1

        if vegetation_pct < 8:
            warnings.append("Very little vegetation was visible in the frame; health percentages are low confidence.")
        if quality_metrics['quality_score'] < 50:
            warnings.append("Frame quality is limiting fallback stress analysis; reacquire a sharper or better exposed image.")

        if vegetation_pct < 2:
            warnings.append("No reliable plant material was detected; results are not agronomically meaningful.")
            return {
                'crop_type': crop_type,
                'detections': [],
                'disease_counts': {},
                'total_detections': 0,
                'health_percentage': 0.0,
                'status': 'No plant material detected',
                'analysis_confidence': 0.0,
                'quality_metrics': quality_metrics,
                'model_source': 'cv_fallback',
                'domain_specific': False,
                'engine': 'cv_fallback',
                'fallback_used': True,
                'fallback_strategy': 'no_plant_material_guard',
                'preprocessing_applied': preprocessing_applied,
                'warnings': warnings,
                'area_metrics': {
                    'vegetation_percentage': round(float(vegetation_pct), 2),
                    'stressed_coverage_percentage': round(float(stressed_pct), 2),
                    'necrotic_coverage_percentage': round(float(necrotic_pct), 2),
                    'healthy_canopy_percentage': 0.0
                },
                'agronomic_risk': {
                    'disease_risk_score': 0.0,
                    'disease_risk_level': 'Unknown',
                    'yield_risk_score': 0.0,
                    'yield_risk_level': 'Unknown'
                }
            }

        hotspot_penalty = min(len(detections) * 2.8 + severe_hotspots * 4.5, 45.0)
        health_percentage = _clamp(
            healthy_canopy -
            (necrotic_in_canopy * 0.65) -
            (stressed_in_canopy * 0.18) +
            (quality_metrics['quality_score'] * 0.12) -
            hotspot_penalty,
            0.0,
            100.0
        )
        analysis_confidence = _clamp(
            0.55 * quality_metrics['quality_score'] +
            0.25 * _clamp(vegetation_pct * 2.2, 0.0, 100.0) +
            0.20 * (78.0 if detections else 62.0),
            0.0,
            100.0
        )

        if vegetation_pct < 8:
            health_percentage = min(health_percentage, 55.0)
            analysis_confidence = min(analysis_confidence, 45.0)

        disease_risk_score = self._calculate_disease_risk_score(
            disease_coverage_pct=stressed_pct + necrotic_pct,
            affected_canopy_pct=stressed_in_canopy + necrotic_in_canopy,
            severe_hotspots=severe_hotspots,
            total_hotspots=len(detections),
            quality_score=quality_metrics['quality_score']
        )
        yield_risk_score = self._estimate_yield_risk(
            health_percentage=health_percentage,
            disease_risk_score=disease_risk_score,
            vegetation_percentage=vegetation_pct,
            confidence=analysis_confidence
        )

        return {
            'crop_type': crop_type,
            'detections': detections,
            'disease_counts': disease_counts,
            'total_detections': len(detections),
            'health_percentage': round(float(health_percentage), 2),
            'status': self._get_health_status(health_percentage),
            'analysis_confidence': round(float(analysis_confidence), 2),
            'quality_metrics': quality_metrics,
            'model_source': 'cv_fallback',
            'domain_specific': False,
            'engine': 'cv_fallback',
            'fallback_used': True,
            'fallback_strategy': 'stress_region_proposals',
            'preprocessing_applied': preprocessing_applied,
            'warnings': warnings,
            'area_metrics': {
                'vegetation_percentage': round(float(vegetation_pct), 2),
                'stressed_coverage_percentage': round(float(stressed_pct), 2),
                'necrotic_coverage_percentage': round(float(necrotic_pct), 2),
                'healthy_canopy_percentage': round(float(healthy_canopy), 2),
                'hotspot_penalty': round(float(hotspot_penalty), 2)
            },
            'agronomic_risk': {
                'disease_risk_score': round(float(disease_risk_score), 2),
                'disease_risk_level': self._classify_risk(disease_risk_score),
                'yield_risk_score': round(float(yield_risk_score), 2),
                'yield_risk_level': self._classify_risk(yield_risk_score)
            }
        }

    def _calculate_disease_risk_score(
        self,
        disease_coverage_pct: float,
        affected_canopy_pct: float,
        severe_hotspots: int,
        total_hotspots: int,
        quality_score: float
    ) -> float:
        quality_factor = _clamp(quality_score / 100.0, 0.35, 1.0)
        hotspot_pressure = min(total_hotspots * 5.2 + severe_hotspots * 9.0, 58.0)
        risk = (0.32 * disease_coverage_pct + 0.78 * affected_canopy_pct + hotspot_pressure) * quality_factor
        return _clamp(float(risk), 0.0, 100.0)

    def _estimate_yield_risk(
        self,
        health_percentage: float,
        disease_risk_score: float,
        vegetation_percentage: float,
        confidence: float
    ) -> float:
        health_penalty = _clamp(100.0 - health_percentage, 0.0, 100.0) * 0.48
        disease_penalty = disease_risk_score * 0.36
        canopy_penalty = _clamp(45.0 - vegetation_percentage, 0.0, 45.0) * 0.35
        confidence_penalty = _clamp(65.0 - confidence, 0.0, 65.0) * 0.14
        return _clamp(float(health_penalty + disease_penalty + canopy_penalty + confidence_penalty), 0.0, 100.0)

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

    def generate_health_map(self, image: np.ndarray, detections: List[Dict]) -> np.ndarray:
        """
        Generate 2D health map with color-coded disease areas

        Args:
            image: Original image
            detections: List of disease detections

        Returns:
            Health map visualization
        """
        # Create overlay image
        overlay = image.copy()
        height, width = image.shape[:2]

        # Create a mask for damaged areas
        damage_mask = np.zeros((height, width), dtype=np.uint8)

        # Color scheme
        colors = {
            'healthy': (0, 255, 0),      # Green
            'mild': (255, 255, 0),        # Yellow
            'moderate': (255, 165, 0),    # Orange
            'severe': (255, 0, 0)         # Red
        }

        for detection in detections:
            bbox = detection['bbox']
            x1, y1, x2, y2 = map(int, bbox)

            # Determine severity color
            if detection['is_healthy']:
                color = colors['healthy']
                alpha = 0.2
            else:
                # Higher confidence = more severe
                confidence = detection['confidence']
                if confidence < 0.6:
                    color = colors['mild']
                elif confidence < 0.75:
                    color = colors['moderate']
                else:
                    color = colors['severe']
                alpha = 0.4

                # Mark damaged area in mask
                damage_mask[y1:y2, x1:x2] = 255

            # Draw semi-transparent rectangle
            cv2.rectangle(overlay, (x1, y1), (x2, y2), color, -1)
            cv2.addWeighted(overlay, alpha, image, 1 - alpha, 0, image)

            # Draw border and label
            cv2.rectangle(image, (x1, y1), (x2, y2), color, 2)
            label = f"{detection['disease']}: {detection['confidence']:.2f}"
            cv2.putText(image, label, (x1, y1 - 10),
                       cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2)

        return image, damage_mask

    def generate_contour_map(self, damage_mask: np.ndarray, original_image: np.ndarray) -> Tuple[np.ndarray, Dict]:
        """
        Generate 2D contour map showing damaged areas

        Args:
            damage_mask: Binary mask of damaged areas
            original_image: Original image for overlay

        Returns:
            Contour visualization and statistics
        """
        # Find contours of damaged areas
        contours, hierarchy = cv2.findContours(damage_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        # Create contour visualization
        contour_map = original_image.copy()

        # Calculate statistics
        total_area = original_image.shape[0] * original_image.shape[1]
        damaged_area = 0
        contour_data = []

        for i, contour in enumerate(contours):
            area = cv2.contourArea(contour)
            if area < 100:  # Filter out noise
                continue

            damaged_area += area

            # Get bounding rectangle
            x, y, w, h = cv2.boundingRect(contour)

            # Draw filled contour with transparency
            mask = np.zeros_like(contour_map)
            cv2.drawContours(mask, [contour], -1, (255, 0, 0), -1)
            cv2.addWeighted(contour_map, 1, mask, 0.3, 0, contour_map)

            # Draw contour outline
            cv2.drawContours(contour_map, [contour], -1, (0, 0, 255), 3)

            # Add label
            cv2.putText(contour_map, f"Damaged Area {i+1}", (x, y - 10),
                       cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)

            contour_data.append({
                'id': i + 1,
                'area': float(area),
                'bbox': [int(x), int(y), int(w), int(h)],
                'center': [int(x + w/2), int(y + h/2)]
            })

        damage_percentage = (damaged_area / total_area) * 100

        statistics = {
            'total_damaged_areas': len(contour_data),
            'total_damaged_pixels': float(damaged_area),
            'damage_percentage': float(damage_percentage),
            'contours': contour_data
        }

        return contour_map, statistics

    def analyze_farm_health(self, image: np.ndarray, crop_type: str) -> Dict:
        """
        Complete farm health analysis pipeline

        Args:
            image: Input image from drone
            crop_type: Type of crop being analyzed

        Returns:
            Comprehensive health report with visualizations
        """
        # Detect diseases
        detection_results = self.detect_diseases(image, crop_type)

        # Generate health map
        health_map, damage_mask = self.generate_health_map(image, detection_results['detections'])

        # Generate contour map
        contour_map, contour_stats = self.generate_contour_map(damage_mask, image)

        # Create comprehensive report
        report = {
            'crop_type': crop_type,
            'overall_health': detection_results['health_percentage'],
            'status': detection_results['status'],
            'disease_summary': detection_results['disease_counts'],
            'total_detections': detection_results['total_detections'],
            'analysis_confidence': detection_results.get('analysis_confidence'),
            'quality_metrics': detection_results.get('quality_metrics', {}),
            'engine': detection_results.get('engine'),
            'domain_specific': detection_results.get('domain_specific', False),
            'fallback_used': detection_results.get('fallback_used', False),
            'area_metrics': detection_results.get('area_metrics', {}),
            'agronomic_risk': detection_results.get('agronomic_risk', {}),
            'warnings': detection_results.get('warnings', []),
            'damaged_area_stats': contour_stats,
            'recommendations': self._generate_recommendations(detection_results, contour_stats)
        }

        return {
            'report': report,
            'visualizations': {
                'health_map': health_map,
                'contour_map': contour_map,
                'damage_mask': damage_mask
            }
        }

    def _get_health_status(self, health_percentage: float) -> str:
        """Determine overall health status"""
        if health_percentage >= 90:
            return "Excellent"
        elif health_percentage >= 75:
            return "Good"
        elif health_percentage >= 50:
            return "Fair"
        elif health_percentage >= 25:
            return "Poor"
        else:
            return "Critical"

    def _generate_recommendations(self, detection_results: Dict, contour_stats: Dict) -> List[str]:
        """Generate actionable recommendations based on analysis"""
        recommendations = []

        health_pct = detection_results['health_percentage']
        damage_pct = contour_stats['damage_percentage']

        if health_pct < 50:
            recommendations.append("⚠️ URGENT: Immediate intervention required. Health below 50%")

        if damage_pct > 30:
            recommendations.append(f"🔴 {damage_pct:.1f}% of farm area shows damage - prioritize treatment")

        # Disease-specific recommendations
        diseases = detection_results['disease_counts']
        for disease, count in diseases.items():
            if disease == 'healthy':
                continue
            recommendations.append(f"📋 Detected {count} instances of {disease} - consult treatment protocols")

        if contour_stats['total_damaged_areas'] > 10:
            recommendations.append("🗺️ Multiple damaged zones detected - consider zone-based treatment approach")

        if not recommendations:
            recommendations.append("✅ Farm health is good - maintain current practices")

        return recommendations


# Convenience function for quick analysis
def analyze_crop_image(image_path: str, crop_type: str) -> Dict:
    """
    Quick analysis function

    Args:
        image_path: Path to crop image
        crop_type: 'apple' or 'soybean'

    Returns:
        Complete analysis results
    """
    detector = CropHealthDetector()
    image = cv2.imread(image_path)
    return detector.analyze_farm_health(image, crop_type)
