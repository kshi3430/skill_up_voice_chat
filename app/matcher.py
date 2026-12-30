from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.config import settings
from app.schemas import JobSlots, RecommendedWorker

_SKILL_ORDER = {"초보": 1, "중급": 2, "숙련": 3}


def _infer_required_skill(experience_level: str | None) -> int:
    text = (experience_level or "").strip()
    if any(k in text for k in ("숙련", "경력", "베테랑", "전문")):
        return 3
    if any(k in text for k in ("중급", "보통", "유경험")):
        return 2
    return 1


class WorkerMatcher:
    """가상 계절근로자 인력풀(data/mock_workers.json) 기반 적합도 추천기."""

    def __init__(self, workers_path: Path | None = None) -> None:
        self.workers_path = workers_path or settings.mock_workers_path
        self.workers: list[dict[str, Any]] = self._load_workers()

    def _load_workers(self) -> list[dict[str, Any]]:
        if not self.workers_path.is_file():
            return []
        with self.workers_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []

    def recommend(self, slots: JobSlots, top_k: int = 3) -> list[RecommendedWorker]:
        crop = (slots.crop or "기타").strip()
        req_skill = _infer_required_skill(slots.experience_level)

        scored: list[tuple[int, RecommendedWorker]] = []
        for w in self.workers:
            score = 55
            crops = [str(c).strip() for c in w.get("experienced_crops", [])]
            if crop in crops:
                score += 22
            elif "기타" in crops:
                score += 8

            worker_skill = _SKILL_ORDER.get(str(w.get("skill_level", "초보")), 1)
            if worker_skill >= req_skill:
                score += 12
            else:
                score -= 10

            dist = float(w.get("distance_km", 10.0))
            if dist <= 3.5:
                score += 8
            elif dist <= 6.0:
                score += 5
            else:
                score += 2

            years = float(w.get("experience_years", 0.0))
            score += min(5, int(years * 2))
            score = max(50, min(99, score))

            reason_parts = []
            if crop in crops:
                reason_parts.append(f"{crop} 작업 경험 보유")
            if dist <= 4.0:
                reason_parts.append("근거리 거주")
            base_reason = str(w.get("base_reason", "")).strip()
            if base_reason:
                reason_parts.append(base_reason)

            worker_name = str(w.get("name") or "가상 계절근로자").strip() or "가상 계절근로자"
            experience = str(w.get("experience") or f"{crop} 농작업 보조").strip() or f"{crop} 농작업 보조"
            reason_text = " · ".join(dict.fromkeys(reason_parts))[:120].strip() or "의성 농작업 조건 적합 후보"

            scored.append(
                (
                    score,
                    RecommendedWorker(
                        worker_id=str(w["worker_id"]),
                        name=worker_name,
                        match_score=score,
                        distance_km=dist,
                        experience=experience,
                        reason=reason_text,
                    ),
                )
            )

        scored.sort(key=lambda pair: (pair[0], -pair[1].distance_km), reverse=True)
        return [item for _, item in scored[:top_k]]


worker_matcher = WorkerMatcher()
