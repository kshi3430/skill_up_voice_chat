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

    def search_agri_terms(
        self,
        query: str,
        crop: str = "기타",
        top_k: int = 6,
        min_score: float = 0.8,
    ) -> list[AgriTermHit]:
        """aliases 직접 매칭 부스트 + 음절 2·3-gram BM25 + 작목 가중치 하이브리드 검색."""
        query_norm = _normalize_text(query)
        query_compact = _compact_text(query)
        if not query_compact:
            return []

        bm25_scores = self._agri_bm25.score_all(query_norm)
        crop_norm = (crop or "기타").strip()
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

            # 2차: 작목 적합도 가중치
            item_crops = [str(c).strip() for c in item.get("crops", [])]
            if crop_norm in item_crops:
                score += 1.5
            elif item_crops and "기타" not in item_crops and crop_norm != "기타":
                # 다른 특정 작목 전용 용어 감쇠 (단, alias가 직접 매칭된 경우는 유지)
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

    def build_stt_initial_prompt(self, crop: str = "사과", speaker: str = "farmer") -> str:
        """faster-whisper 호출 시 작목 핵심 용어와 경북 사투리를 initial_prompt로 동적 주입."""
        if speaker == "worker":
            return (
                "Hội thoại làm nông nghiệp tại Uiseong, Hàn Quốc: "
                "tỉa quả, bọc túi, rút ngồng tỏi, làm cỏ, đào rãnh, phun thuốc trừ sâu, "
                "pha loãng 500 lần, thùng nhựa thu hoạch, kéo tỉa quả, đeo khẩu trang bảo hộ."
            )

        crop_norm = (crop or "사과").strip()
        crop_terms: list[str] = []
        dialect_terms: list[str] = []

        for item in self.agri_terms:
            cat = item.get("category")
            term = str(item.get("term", "")).strip()
            item_crops = [str(c).strip() for c in item.get("crops", [])]
            if cat in ("agri_term", "ambiguous_verb") and (crop_norm in item_crops or crop_norm == "기타"):
                crop_terms.append(term)
            elif cat == "dialect":
                dialect_terms.append(term)

        crop_terms = list(dict.fromkeys(crop_terms))[:14]
        dialect_terms = list(dict.fromkeys(dialect_terms))[:12]

        return (
            f"경북 의성 {crop_norm} 농작업 현장 대화입니다. "
            f"주요 농업 용어: {', '.join(crop_terms)}. "
            f"경북 사투리: {', '.join(dialect_terms)}. "
            "농약 희석 배율, 500배, 1000배, 15분, 20리터, 예초기, 사다리, 폭염."
        )


knowledge_base = DomainKnowledgeBase()
