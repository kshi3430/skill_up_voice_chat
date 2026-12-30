from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.rag import knowledge_base
from app.schemas import SafetyAlert

# 한글 배율·수치 수사 변환 테이블
_KO_DIGIT_MAP = {
    "영": 0,
    "공": 0,
    "일": 1,
    "한": 1,
    "이": 2,
    "두": 2,
    "삼": 3,
    "세": 3,
    "사": 4,
    "네": 4,
    "오": 5,
    "다섯": 5,
    "육": 6,
    "여섯": 6,
    "칠": 7,
    "일곱": 7,
    "팔": 8,
    "여덟": 8,
    "구": 9,
    "아홉": 9,
}

_KO_UNIT_MULTIPLIER = {
    "십": 10,
    "백": 100,
    "천": 1000,
    "만": 10000,
}

_KO_NUM_UNIT_RE = re.compile(
    r"(?P<num>[일이삼사오육칠팔구영공십백천만]+)\s*(?P<unit>배|분|시간|리터|밀리리터|밀리|그램|킬로그램|킬로|도|퍼센트|프로)"
)

_UNIT_CANONICAL = {
    "밀리리터": "mL",
    "밀리": "mL",
    "킬로그램": "kg",
    "킬로": "kg",
    "그램": "g",
    "퍼센트": "%",
    "프로": "%",
}

# 아라비아 숫자 + 단위 정규식 (영문 단위는 영문 단어 내부 오탐 방지를 위해 경계 적용)
_VALUE_UNIT_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:배|mL|ml|리터|cc|kg|g|분|시간|도|℃|%|(?<![A-Za-z])L(?![A-Za-z]))",
    flags=re.IGNORECASE,
)

# 일반 핵심 숫자 추출 정규식 (천 단위 콤마 제거 후 비교)
_NUMBER_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")

_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "emergency": (
        "어지러움",
        "어지러워",
        "어지럽",
        "구토",
        "토할",
        "메스꺼",
        "호흡곤란",
        "숨이 차",
        "쓰러",
        "의식",
        "손에 묻었",
        "손에 묻",
        "피부에 묻",
        "눈에 들어",
        "마셨",
        "중독",
        "dính vào tay",
        "dính thuốc",
        "vào mắt",
        "chóng mặt",
        "buồn nôn",
        "khó thở",
        "ngất",
    ),
    "pesticide": (
        "농약",
        "살충제",
        "제초제",
        "살균제",
        "방제",
        "희석",
        "살포",
        "약 치",
        "약을 치",
        "타서 치",
        "타서 쳐",
        "배율",
        "독극물",
        "thuốc trừ sâu",
        "thuốc diệt cỏ",
        "thuốc nấm",
        "pha loãng",
        "phun thuốc",
    ),
    "machinery": (
        "예초기",
        "제초기",
        "사다리",
        "경운기",
        "트랙터",
        "로터리",
        "전기톱",
        "칼날",
        "회전체",
        "끼임",
        "máy cắt cỏ",
        "thang",
        "máy cày",
        "lưỡi dao",
    ),
    "heatwave": (
        "폭염",
        "열사병",
        "일사병",
        "온열",
        "무더위",
        "탈진",
        "식은땀",
        "nắng nóng",
        "say nắng",
        "sốc nhiệt",
    ),
}


def parse_korean_number(expr: str) -> int | None:
    """'오백' -> 500, '천' -> 1000, '십오' -> 15, '일천오백' -> 1500 등 한글 수사를 정수로 변환."""
    s = expr.strip()
    if not s:
        return None
    if s in _KO_DIGIT_MAP:
        return _KO_DIGIT_MAP[s]

    total = 0
    section = 0
    current_num = 0
    for ch in s:
        if ch in _KO_DIGIT_MAP:
            current_num = _KO_DIGIT_MAP[ch]
        elif ch in _KO_UNIT_MULTIPLIER:
            mult = _KO_UNIT_MULTIPLIER[ch]
            if mult == 10000:
                section = (section + (current_num if current_num else 1)) * mult
                total += section
                section = 0
                current_num = 0
            else:
                section += (current_num if current_num else 1) * mult
                current_num = 0
        else:
            return None
    result = total + section + current_num
    return result if result > 0 else None


def normalize_korean_unit_numbers(text: str) -> tuple[str, list[str]]:
    """문장 속 한글 배율/수치 수사(예: 오백배, 천배, 십오분)를 아라비아 숫자로 치환한다."""
    conversions: list[str] = []

    def _repl(match: re.Match[str]) -> str:
        raw_num = match.group("num")
        raw_unit = match.group("unit")
        # '일' 단독 + 단위(예: '일분'은 1분이지만 '일반' 등은 정규식 단위에서 제외됨)
        parsed = parse_korean_number(raw_num)
        if parsed is None:
            return match.group(0)
        unit = _UNIT_CANONICAL.get(raw_unit, raw_unit)
        converted = f"{parsed}{unit}"
        conversions.append(converted)
        return converted

    return _KO_NUM_UNIT_RE.sub(_repl, text or ""), conversions


def extract_numbers(text: str) -> list[str]:
    """문장에서 아라비아 숫자(천 단위 콤마 제거, 정규화) 목록을 순서대로 추출한다."""
    normalized_text, _ = normalize_korean_unit_numbers(text or "")
    nums: list[str] = []
    for m in _NUMBER_RE.finditer(normalized_text):
        cleaned = m.group(0).replace(",", "")
        # '500.0'과 '500' 비교 호환을 위해 불필요한 소수점 .0 제거
        if "." in cleaned:
            cleaned = cleaned.rstrip("0").rstrip(".")
        if cleaned and cleaned not in nums:
            nums.append(cleaned)
    return nums


def extract_value_unit_tokens(text: str) -> list[str]:
    """아라비아 숫자+단위 및 한글 수사+단위 보정 결과를 중복 없이 반환."""
    normalized_text, converted = normalize_korean_unit_numbers(text or "")
    found: list[str] = []
    for tok in converted:
        if tok not in found:
            found.append(tok)
    for m in _VALUE_UNIT_RE.finditer(normalized_text):
        val = re.sub(r"\s+", "", m.group(0))
        if val not in found:
            found.append(val)
    return found


@dataclass
class InputRiskScan:
    is_risk: bool = False
    category: str = "none"
    detected_values: list[str] = field(default_factory=list)
    normalized_text: str = ""
    source_numbers: list[str] = field(default_factory=list)
    manual_hits: list[dict[str, Any]] = field(default_factory=list)


def scan_risk_inputs(*texts: str) -> InputRiskScan:
    """입력 텍스트(원문·표준어 복원·한국어 번역문 등)에서 위험 키워드와 수치를 강제 탐지한다."""
    combined = " ".join(t for t in texts if t and t.strip())
    if not combined:
        return InputRiskScan()

    normalized_text, _ = normalize_korean_unit_numbers(combined)
    lowered = combined.lower()

    matched_keywords: list[str] = []
    matched_category = "none"

    # 긴급 응급상황(emergency) -> 농약(pesticide) -> 농기계(machinery) -> 폭염(heatwave) 우선순위
    for cat in ("emergency", "pesticide", "machinery", "heatwave"):
        cat_hits: list[str] = []
        for kw in _CATEGORY_KEYWORDS[cat]:
            if kw.lower() in lowered:
                cat_hits.append(kw)
                if kw not in matched_keywords:
                    matched_keywords.append(kw)
        if cat_hits and matched_category == "none":
            matched_category = cat

    value_units = extract_value_unit_tokens(combined)
    detected: list[str] = []
    for item in [*matched_keywords, *value_units]:
        if item not in detected:
            detected.append(item)

    is_risk = bool(detected)
    if is_risk and matched_category == "none":
        # 키워드 없이 수치+단위만 감지된 경우(예: "500배 타줘", "15분")
        matched_category = "pesticide" if any("배" in v or "ml" in v.lower() or "cc" in v.lower() for v in value_units) else "number_mismatch"

    manual_hits: list[dict[str, Any]] = []
    if is_risk:
        raw_hits = knowledge_base.search_safety_manuals(
            query=normalized_text,
            category=matched_category if matched_category != "number_mismatch" else None,
            top_k=2,
        )
        manual_hits = [h.item for h in raw_hits]

    return InputRiskScan(
        is_risk=is_risk,
        category=matched_category,
        detected_values=detected,
        normalized_text=normalized_text,
        source_numbers=extract_numbers(combined),
        manual_hits=manual_hits,
    )


def find_missing_numbers(source_text: str, target_text: str) -> list[str]:
    """원문(한글 배율 수사 보정 포함)의 핵심 숫자가 번역문에 그대로 보존됐는지 검증한다."""
    src_nums = extract_numbers(source_text)
    if not src_nums:
        return []
    tgt_nums = set(extract_numbers(target_text))
    return [n for n in src_nums if n not in tgt_nums]


def enforce_safety_guardrail(
    *,
    source_text: str,
    normalized_ko: str,
    translated_text: str,
    target_lang: str,
    llm_safety_alert: dict[str, Any] | None = None,
) -> SafetyAlert:
    """입력 위험 강제 트리거 + 번역문 숫자 보존 검증을 합쳐 최종 SafetyAlert를 확정한다."""
    # 근로자가 베트남어로 말한 경우도 한국어 번역문(normalized_ko/translated_text)까지 모두 검사
    if target_lang == "vi":
        scan = scan_risk_inputs(source_text, normalized_ko)
        missing_nums = find_missing_numbers(
            source_text=f"{source_text} {normalized_ko}",
            target_text=translated_text,
        )
    else:
        scan = scan_risk_inputs(source_text, normalized_ko, translated_text)
        missing_nums = find_missing_numbers(
            source_text=source_text,
            target_text=f"{translated_text} {normalized_ko}",
        )

    llm_alert = llm_safety_alert if isinstance(llm_safety_alert, dict) else {}
    llm_is_risk = bool(llm_alert.get("is_risk", False))
    llm_category = str(llm_alert.get("category") or "none").strip() or "none"
    llm_values = [str(v) for v in (llm_alert.get("detected_values") or []) if str(v).strip()]
    llm_warn_ko = str(llm_alert.get("warning_ko") or "").strip()
    llm_warn_target = str(llm_alert.get("warning_target") or "").strip()

    is_risk = scan.is_risk or llm_is_risk or bool(missing_nums)
    if not is_risk:
        return SafetyAlert(
            is_risk=False,
            category="none",
            detected_values=[],
            warning_ko="",
            warning_target="",
            require_confirm=False,
        )

    detected_values: list[str] = []
    for v in [*scan.detected_values, *llm_values]:
        if v not in detected_values:
            detected_values.append(v)

    category = scan.category if scan.category != "none" else (llm_category if llm_category != "none" else "number_mismatch")

    warn_ko_parts: list[str] = []
    warn_vi_parts: list[str] = []

    if scan.manual_hits:
        top_manual = scan.manual_hits[0]
        src_name = str(top_manual.get("source", "농촌진흥청 농업인안전365")).strip()
        warn_ko_parts.append(f"[{top_manual['title']}] {top_manual['guideline_ko']} (출처: {src_name})")
        warn_vi_parts.append(f"[{top_manual['title']}] {top_manual['guideline_vi']} (Nguồn: {src_name})")
    elif llm_warn_ko:
        warn_ko_parts.append(llm_warn_ko)
        if llm_warn_target:
            warn_vi_parts.append(llm_warn_target)

    if detected_values and not warn_ko_parts:
        joined = ", ".join(detected_values[:6])
        warn_ko_parts.append(f"위험·수치 지시({joined})가 감지되었습니다. 작업 전 원문과 수치를 반드시 재확인하세요.")
        warn_vi_parts.append(
            f"Phát hiện chỉ dẫn nguy hiểm/con số ({joined}). Vui lòng xác nhận lại trước khi làm việc."
        )

    if missing_nums:
        missing_str = ", ".join(missing_nums)
        warn_ko_parts.append(
            f"⚠️ 숫자 누락/변조 경고: 원문의 핵심 숫자({missing_str})가 번역문에 정확히 확인되지 않습니다. 반드시 원문 수치를 재확인하세요."
        )
        warn_vi_parts.append(
            f"⚠️ Cảnh báo thiếu/sai số: Con số gốc ({missing_str}) không xuất hiện đầy đủ trong bản dịch. Vui lòng xác nhận lại với chủ vườn."
        )

    final_warn_ko = " ".join(warn_ko_parts).strip()
    final_warn_vi = " ".join(warn_vi_parts).strip() if warn_vi_parts else final_warn_ko

    return SafetyAlert(
        is_risk=True,
        category=category,
        detected_values=detected_values,
        warning_ko=final_warn_ko,
        warning_target=final_warn_vi if target_lang == "vi" else final_warn_ko,
        require_confirm=True,
    )
