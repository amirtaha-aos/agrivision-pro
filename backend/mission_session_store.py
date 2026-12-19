"""
Mission session storage for AgriVision Pro.

This module keeps mission runs addressable and persistent so live missions,
post-flight analysis, reports, and exports can all point at the same session.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from farm_mission_controller import FarmMissionController


class MissionSessionStore:
    """Persist and recover mission sessions as JSON snapshots."""

    def __init__(self, root_dir: Path):
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.active_session_file = self.root_dir / "active_session.json"

    def _session_path(self, session_id: str) -> Path:
        if not isinstance(session_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', session_id) or session_id == 'active_session':
            raise FileNotFoundError("Invalid mission identifier")
        return self.root_dir / f"{session_id}.json"

    def _write(self, path: Path, payload):
        # Readers must see the previous snapshot or the complete replacement.
        temp = None
        try:
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=self.root_dir, delete=False) as out:
                temp = Path(out.name)
                json.dump(payload, out, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp, path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def _json_safe(self, value: Any) -> Any:
        """Convert numpy-style scalar values into plain JSON-safe Python types."""
        if isinstance(value, dict):
            return {key: self._json_safe(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._json_safe(item) for item in value]
        if isinstance(value, tuple):
            return [self._json_safe(item) for item in value]
        if hasattr(value, "item"):
            return value.item()
        return value

    def save(self, controller: FarmMissionController) -> Dict[str, Any]:
        snapshot = self._json_safe(controller.to_snapshot())
        snapshot["last_saved_at"] = datetime.now().isoformat()

        session_id = snapshot["mission_data"]["mission_id"]
        path = self._session_path(session_id)
        self._write(path, snapshot)
        return snapshot

    def load(self, session_id: str) -> FarmMissionController:
        path = self._session_path(session_id)
        if not path.exists():
            raise FileNotFoundError(f"Mission session not found: {session_id}")

        snapshot = json.loads(path.read_text(encoding="utf-8"))
        if snapshot.get("mission_data", {}).get("spatial_quality") == "simulated_grid":
            raise FileNotFoundError(f"Simulation-only session: {session_id}")
        return FarmMissionController.from_snapshot(snapshot)

    def delete(self, session_id: str):
        path = self._session_path(session_id)
        if path.exists():
            path.unlink()

        if self.get_active_session_id() == session_id:
            self.clear_active_session()

    def list_sessions(self) -> List[Dict[str, Any]]:
        active_session_id = self.get_active_session_id()
        sessions: List[Dict[str, Any]] = []

        for path in sorted(self.root_dir.glob("*.json"), reverse=True):
            if path.name == self.active_session_file.name:
                continue

            try:
                snapshot = json.loads(path.read_text(encoding="utf-8"))
                mission_data = snapshot.get("mission_data", {})
                if mission_data.get("spatial_quality") == "simulated_grid":
                    continue
                crop_type = snapshot.get("crop_type", "apple")
                reported_counts = {
                    key: None if crop_type == "apple" else mission_data.get(key, 0)
                    for key in ("total_trees", "healthy_trees", "diseased_trees")
                }
                sessions.append({
                    "session_id": mission_data.get("mission_id"),
                    "crop_type": crop_type,
                    "farm_area_hectares": mission_data.get("farm_area_hectares", 0),
                    **reported_counts,
                    "processed_images": mission_data.get("processed_images", 0),
                    "start_time": mission_data.get("start_time"),
                    "end_time": mission_data.get("end_time"),
                    "last_saved_at": snapshot.get("last_saved_at"),
                    "active": mission_data.get("mission_id") == active_session_id
                })
            except Exception:
                continue

        sessions.sort(key=lambda item: item.get("last_saved_at") or "", reverse=True)
        return sessions

    def set_active_session_id(self, session_id: str):
        payload = {
            "session_id": session_id,
            "updated_at": datetime.now().isoformat()
        }
        if not self._session_path(session_id).is_file():
            raise FileNotFoundError("Cannot activate an unsaved mission")
        self._write(self.active_session_file, payload)

    def get_active_session_id(self) -> Optional[str]:
        if not self.active_session_file.exists():
            return None

        try:
            payload = json.loads(self.active_session_file.read_text(encoding="utf-8"))
            return payload.get("session_id")
        except Exception:
            return None

    def clear_active_session(self):
        if self.active_session_file.exists():
            self.active_session_file.unlink()
