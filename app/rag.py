from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import settings

_CLEAN_RE = re.compile(r"[^\w가-힣]+")
_MULTI_SPACE_RE = re.compile(r"\s+")


def _normalize_text(text: str) -> str:
    lowered = (text or "").lower().strip()
    return _MULTI_SPACE_RE.sub(" ", lowered)


def _compact_text(text: str) -> str:
    return _CLEAN_RE.sub("", (text or "").lower())


def tokenize_syllable_ngrams(text: str) -> list[str]:
    """어절 토큰 + 공백 제거 문자열의 음절 2·3-gram을 추출해 한국어 조사·오타에 강건하게 만든다."""
    norm = _normalize_text(text)
    if not norm:
        return []

    tokens: list[str] = []
    words = [w for w in _CLEAN_RE.split(norm) if w]
    for w in words:
        tokens.append(w)

    compact = "".join(words)
    n_len = len(compact)
    for n in (2, 3):
        if n_len < n:
            if n == 2 and n_len == 1:
                tokens.append(compact)
            continue
        for i in range(n_len - n + 1):
            tokens.append(compact[i : i + n])
    return tokens


class _SyllableBM25:
    """외부 의존성 없이 순수 Python CPU 인메모리로 동작하는 음절 2·3-gram Okapi BM25 인덱스."""

    def __init__(self, documents: list[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.doc_count = len(documents)
        self.doc_tokens: list[Counter[str]] = []
        self.doc_lens: list[int] = []
        df: Counter[str] = Counter()

        for doc in documents:
            toks = tokenize_syllable_ngrams(doc)
            tf = Counter(toks)
            self.doc_tokens.append(tf)
            self.doc_lens.append(len(toks))
            for tok in tf.keys():
                df[tok] += 1

        self.avgdl = (sum(self.doc_lens) / self.doc_count) if self.doc_count > 0 else 1.0
        self.idf: dict[str, float] = {
            tok: math.log((self.doc_count - freq + 0.5) / (freq + 0.5) + 1.0)
            for tok, freq in df.items()
        }

    def score_all(self, query: str) -> list[float]:
        if self.doc_count == 0:
            return []
        q_tokens = tokenize_syllable_ngrams(query)
        if not q_tokens:
            return [0.0] * self.doc_count

        scores = [0.0] * self.doc_count
        q_unique = set(q_tokens)
        for idx, tf in enumerate(self.doc_tokens):
            dl = self.doc_lens[idx]
            denom_base = self.k1 * (1.0 - self.b + self.b * (dl / self.avgdl))
            total = 0.0
            for tok in q_unique:
                freq = tf.get(tok, 0)
                if freq == 0:
                    continue
                idf = self.idf.get(tok, 0.0)
                total += idf * (freq * (self.k1 + 1.0)) / (freq + denom_base)
            scores[idx] = total
        return scores


@dataclass(frozen=True)
class AgriTermHit:
    item: dict[str, Any]
    score: float
    matched_alias: str


@dataclass(frozen=True)
class SafetyManualHit:
    item: dict[str, Any]
    score: float


def _alias_matches(query_norm: str, query_compact: str, alias: str) -> bool:
    a_norm = _normalize_text(alias)
    a_compact = _compact_text(alias)
    if not a_compact:
        return False
    # 1글자 약어는 어절 경계 일치로 제한해 오탐 방지
    if len(a_compact) == 1:
        return bool(re.search(rf"(?<![가-힣a-z0-9]){re.escape(a_norm)}(?![가-힣a-z0-9])", query_norm))
    return a_norm in query_norm or a_compact in query_compact


class DomainKnowledgeBase:
    """의성 작목·경북 사투리 사전 및 공공 안전 매뉴얼 하이브리드 CPU 인메모리 검색기."""

    def __init__(
        self,
        agri_dict_path: Path | None = None,
        safety_manuals_path: Path | None = None,
    ) -> None:
        self.agri_dict_path = agri_dict_path or settings.agri_dict_path
        self.safety_manuals_path = safety_manuals_path or settings.safety_manuals_path

        self.agri_terms: list[dict[str, Any]] = self._load_json_list(self.agri_dict_path)
        self.safety_manuals: list[dict[str, Any]] = self._load_json_list(self.safety_manuals_path)

        agri_docs = [
            " ".join(
                [
                    str(it.get("term", "")),
                    " ".join(it.get("aliases", [])),
                    str(it.get("standard_ko", "")),
                    str(it.get("meaning_ko", "")),
                ]
            )
            for it in self.agri_terms
        ]
        safety_docs = [
            " ".join(
                [
                    str(it.get("title", "")),
                    " ".join(it.get("keywords", [])),
                    str(it.get("guideline_ko", "")),
                    str(it.get("guideline_vi", "")),
                ]
            )
            for it in self.safety_manuals
        ]

        self._agri_bm25 = _SyllableBM25(agri_docs)
        self._safety_bm25 = _SyllableBM25(safety_docs)

    @staticmethod
    def _load_json_list(path: Path) -> list[dict[str, Any]]:
        if not path.is_file():
            return []
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []

    def infer_crop_from_text(self, text: str, context: str = "") -> str | None:
        """발화 텍스트(우선)와 직전 대화 맥락에서 의성 4대 작목을 자동 추론한다 (없으면 None)."""
        direct_keywords: dict[str, tuple[str, ...]] = {
            "사과": ("사과", "중심과", "중심가", "반사필름", "사과봉지", "봉지씌우", "부사", "홍로", "quả táo", "táo"),
            "마늘": ("마늘", "마늘종", "마늘쫑", "쫑뽑기", "종뽑기", "북주기", "멀칭", "ngồng tỏi", "tỏi"),
            "자두": ("자두", "과분", "후무사", "대석", "mận"),
            "복숭아": ("복숭아", "복숭아봉지", "황도", "백도", "천도", "quả đào", "đào"),
        }

        def _scan(target: str) -> str | None:
            norm = _normalize_text(target)
            compact = _compact_text(target)
            if not compact:
                return None

            scores: dict[str, int] = {"사과": 0, "마늘": 0, "자두": 0, "복숭아": 0}
            for crop_name, kws in direct_keywords.items():
                for kw in kws:
                    if _alias_matches(norm, compact, kw):
                        # 작목명 자체나 전용 단어는 높은 가중치
                        scores[crop_name] += 3 if kw == crop_name else 2

            # 사전 항목 중 단일 작목 전용 용어가 매칭된 경우 보강
            for item in self.agri_terms:
                item_crops = [str(c).strip() for c in item.get("crops", []) if str(c).strip() in scores]
                if len(item_crops) != 1:
                    continue
                candidates = [str(item.get("term", ""))] + [str(a) for a in item.get("aliases", [])]
                if any(_alias_matches(norm, compact, c) for c in candidates):
                    scores[item_crops[0]] += 2

            best_crop, best_score = max(scores.items(), key=lambda pair: pair[1])
            return best_crop if best_score > 0 else None

        found = _scan(text)
        if found:
            return found
        return _scan(context) if context else None

    def search_agri_terms(
        self,
        query: str,
        crop: str = "auto",
        top_k: int = 6,
        min_score: float = 0.8,
    ) -> list[AgriTermHit]:
        """aliases 직접 매칭 부스트 + 음절 2·3-gram BM25 + 자동 추론 작목 가중치 하이브리드 검색."""
        query_norm = _normalize_text(query)
        query_compact = _compact_text(query)
        if not query_compact:
            return []

        bm25_scores = self._agri_bm25.score_all(query_norm)
        raw_crop = (crop or "auto").strip()
        if raw_crop in ("", "auto", "기타", "일상"):
            crop_norm = self.infer_crop_from_text(query) or ""
        else:
            crop_norm = raw_crop
        hits: list[AgriTermHit] = []

        for idx, item in enumerate(self.agri_terms):
            score = bm25_scores[idx]
            matched_alias = ""

            # 1차: term 및 aliases 직접 매칭 부스트 (긴 별칭 우선)
            candidates = [str(item.get("term", ""))] + [str(a) for a in item.get("aliases", [])]
            candidates = sorted(set(candidates), key=lambda s: len(_compact_text(s)), reverse=True)
            for cand in candidates:
                if _alias_matches(query_norm, query_compact, cand):
                    matched_alias = cand
                    bonus = 12.0 if len(_compact_text(cand)) >= 3 else 9.0
                    score += bonus
                    break

            # 2차: 작목이 지정 또는 자동 추론된 경우에만 작목 적합도 가중치 적용
            if crop_norm:
                item_crops = [str(c).strip() for c in item.get("crops", [])]
                if crop_norm in item_crops:
                    score += 1.5
                elif item_crops and "기타" not in item_crops:
                    if not matched_alias:
                        score *= 0.6

            if score > min_score:
                hits.append(AgriTermHit(item=item, score=round(score, 3), matched_alias=matched_alias))

        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]

    def search_safety_manuals(
        self,
        query: str,
        category: str | None = None,
        top_k: int = 2,
    ) -> list[SafetyManualHit]:
        """공공 안전 매뉴얼(농촌진흥청·농업인안전365) 청크를 키워드 + 음절 BM25로 검색."""
        query_norm = _normalize_text(query)
        query_compact = _compact_text(query)
        bm25_scores = self._safety_bm25.score_all(query_norm) if query_compact else [0.0] * len(self.safety_manuals)

        hits: list[SafetyManualHit] = []
        for idx, item in enumerate(self.safety_manuals):
            score = bm25_scores[idx]
            for kw in item.get("keywords", []):
                if _alias_matches(query_norm, query_compact, str(kw)):
                    score += 5.0
            if category and category != "none" and item.get("category") == category:
                score += 3.5
            if score > 0.5:
                hits.append(SafetyManualHit(item=item, score=round(score, 3)))

        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]

    def build_stt_initial_prompt(self, crop: str = "auto", speaker: str = "farmer") -> str:
        """faster-whisper 호출 시 의성 작목 용어·경북 사투리·일상 표현을 initial_prompt로 동적 주입."""
        if speaker == "worker":
            return (
                "Hội thoại hằng ngày và làm nông tại Uiseong, Hàn Quốc: "
                "ăn cơm chưa, nghỉ một chút, uống nước, đi vệ sinh, hôm nay mệt không, "
                "tỉa quả, bọc túi, rút ngồng tỏi, làm cỏ, đào rãnh, phun thuốc trừ sâu, "
                "pha loãng 500 lần, thùng nhựa thu hoạch, kéo tỉa quả."
            )

        raw_crop = (crop or "auto").strip()
        is_auto = raw_crop in ("", "auto", "기타", "일상")
        crop_terms: list[str] = []
        dialect_terms: list[str] = []

        for item in self.agri_terms:
            cat = item.get("category")
            term = str(item.get("term", "")).strip()
            item_crops = [str(c).strip() for c in item.get("crops", [])]
            if cat in ("agri_term", "ambiguous_verb") and (is_auto or raw_crop in item_crops):
                crop_terms.append(term)
            elif cat == "dialect":
                dialect_terms.append(term)

        crop_terms = list(dict.fromkeys(crop_terms))[:16]
        dialect_terms = list(dict.fromkeys(dialect_terms))[:12]

        scope_label = "사과·마늘·자두·복숭아 농작업 및 일상 대화" if is_auto else f"{raw_crop} 농작업 및 일상 대화"
        return (
            f"경북 의성 {scope_label} 현장입니다. "
            f"일상 표현: 안녕하세요, 식사하셨어요, 물 마시고 쉬세요, 고생했어요, 화장실, 점심시간. "
            f"주요 농업 용어: {', '.join(crop_terms)}. "
            f"경북 사투리: {', '.join(dialect_terms)}. "
            "농약 희석 배율, 500배, 1000배, 15분, 20리터, 예초기, 사다리, 폭염."
        )


knowledge_base = DomainKnowledgeBase()
