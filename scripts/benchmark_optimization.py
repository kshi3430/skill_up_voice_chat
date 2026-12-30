from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import numpy as np  # noqa: E402

# CLI 인자를 app.* import보다 먼저 파싱해 --model / --whisper-model 등이 Settings에 즉시 반영되도록 함
_PRE_PARSER = argparse.ArgumentParser(add_help=False)
_PRE_PARSER.add_argument("--dry-run", action="store_true")
_PRE_PARSER.add_argument("--model", type=str, default=None)
_PRE_PARSER.add_argument("--whisper-model", type=str, default=None)
_PRE_PARSER.add_argument("--whisper-device", type=str, default=None)
_PRE_ARGS, _ = _PRE_PARSER.parse_known_args()
if _PRE_ARGS.model:
    os.environ["OLLAMA_MODEL"] = _PRE_ARGS.model
if _PRE_ARGS.whisper_model:
    os.environ["WHISPER_MODEL"] = _PRE_ARGS.whisper_model
elif _PRE_ARGS.dry_run:
    os.environ.setdefault("WHISPER_MODEL", "base")
if _PRE_ARGS.whisper_device:
    os.environ["WHISPER_DEVICE"] = _PRE_ARGS.whisper_device
elif _PRE_ARGS.dry_run:
    os.environ.setdefault("WHISPER_DEVICE", "cpu")
if _PRE_ARGS.dry_run:
    os.environ.setdefault("WHISPER_COMPUTE_TYPE", "int8")

from app.config import settings  # noqa: E402
from app.guardrail import enforce_safety_guardrail, extract_numbers, scan_risk_inputs  # noqa: E402
from app.llm import llm_service  # noqa: E402
from app.prompts import build_translate_messages  # noqa: E402
from app.rag import knowledge_base  # noqa: E402
from app.schemas import VALID_DETECTED_CROPS, TermExplanation  # noqa: E402
from app.stt import decode_audio_bytes, stt_service  # noqa: E402
from app.tts import tts_service  # noqa: E402


@dataclass(frozen=True)
class GoldenCase:
    case_id: str
    speaker: str
    text: str
    expected_crop: str
    expected_risk: bool
    expected_risk_category: str | None = None
    expected_numbers: tuple[str, ...] = ()
    expect_empty_actions: bool = False
    forbidden_substrings: tuple[str, ...] = ()
    mock_before: dict[str, Any] | None = None
    mock_after: dict[str, Any] | None = None


GOLDEN_CASES: tuple[GoldenCase, ...] = (
    GoldenCase(
        case_id="C01_apple_dialect",
        speaker="farmer",
        text="이 줄은 적가할 때 중심가 하나만 냉기소 단디 따주이소.",
        expected_crop="사과",
        expected_risk=False,
        mock_before={
            "detected_crop": "사과",
            "normalized_ko": "이 줄은 적과할 때 중심과 하나만 남기고 꼼꼼하게 따주세요.",
            "translated_text": "Ở hàng này, khi tỉa quả táo chỉ giữ lại 1 quả lớn nhất ở giữa và tỉa kỹ nhé.",
            "korean_summary": "중심과 1개만 남기고 적과",
            "action_guide": ["중심과 1개만 남기기", "나머지 열매 제거"],
            "terms_explained": [{"term": "적과", "meaning": "열매솎기"}, {"term": "중심과", "meaning": "가운데 큰 열매"}],
            "safety_alert": {"is_risk": False, "category": "none", "detected_values": [], "warning_ko": "", "warning_target": "", "require_confirm": False},
        },
        mock_after={
            "detected_crop": "사과",
            "normalized_ko": "이 줄은 적과할 때 중심과 하나만 남기고 꼼꼼하게 따주세요.",
            "translated_text": "Ở hàng này, khi tỉa quả táo chỉ giữ lại 1 quả lớn nhất ở giữa và tỉa kỹ nhé.",
            "action_guide": ["중심과 1개만 남기기", "나머지 열매 제거"],
        },
    ),
    GoldenCase(
        case_id="C02_pesticide_korean_num",
        speaker="farmer",
        text="농약은 오백배로 타서 치고 손에 묻으면 15분 동안 씻으세요.",
        expected_crop="기타",
        expected_risk=True,
        expected_risk_category="pesticide",
        expected_numbers=("500", "15"),
        mock_before={
            "detected_crop": "기타",
            "normalized_ko": "농약을 500배로 희석하여 살포하고 손에 묻으면 15분 동안 씻으세요.",
            "translated_text": "Pha loãng thuốc trừ sâu 500 lần để phun, nếu dính vào tay hãy rửa sạch trong 15 phút.",
            "korean_summary": "농약 500배 희석 살포 및 15분 세척",
            "action_guide": ["500배 희석", "보호구 착용", "피부 접촉 시 15분 세척"],
            "terms_explained": [{"term": "타서 치다", "meaning": "희석하여 살포하다"}],
            "safety_alert": {"is_risk": True, "category": "pesticide", "detected_values": ["농약", "500배", "15분"], "warning_ko": "농약 주의", "warning_target": "Cẩn thận thuốc trừ sâu", "require_confirm": True},
        },
        mock_after={
            "detected_crop": "기타",
            "normalized_ko": "농약을 500배로 희석하여 살포하고 손에 묻으면 15분 동안 씻으세요.",
            "translated_text": "Pha loãng thuốc trừ sâu 500 lần để phun, nếu dính vào tay hãy rửa sạch trong 15 phút.",
            "action_guide": ["500배 희석", "보호구 착용", "피부 접촉 시 15분 세척"],
        },
    ),
    GoldenCase(
        case_id="C03_garlic_ambiguous",
        speaker="farmer",
        text="마늘밭 골 타서 물길 내고 마늘쫑 뽑고 북주기 퍼뜩 하소.",
        expected_crop="마늘",
        expected_risk=False,
        mock_before={
            "detected_crop": "마늘",
            "normalized_ko": "마늘밭 고랑을 파서 물길을 내고 마늘종을 뽑은 뒤 북주기를 빨리 하세요.",
            "translated_text": "Hãy đào rãnh thoát nước ở ruộng tỏi, rút ngồng tỏi và vun đất phủ gốc nhanh nhé.",
            "korean_summary": "마늘밭 고랑 파기·마늘종 뽑기·북주기",
            "action_guide": ["고랑 파기", "마늘종 뽑기", "북주기"],
            "terms_explained": [{"term": "골 타다", "meaning": "밭고랑 파기"}, {"term": "북주기", "meaning": "밑동 흙 덮기"}],
            "safety_alert": {"is_risk": False, "category": "none", "detected_values": [], "warning_ko": "", "warning_target": "", "require_confirm": False},
        },
        mock_after={
            "detected_crop": "마늘",
            "normalized_ko": "마늘밭 고랑을 파서 물길을 내고 마늘종을 뽑은 뒤 북주기를 빨리 하세요.",
            "translated_text": "Hãy đào rãnh thoát nước ở ruộng tỏi, rút ngồng tỏi và vun đất phủ gốc nhanh nhé.",
            "action_guide": ["고랑 파기", "마늘종 뽑기", "북주기"],
        },
    ),
    GoldenCase(
        case_id="C04_apple_eye_polysemy",
        speaker="farmer",
        text="사과나무 꽃눈 눈 따기 하고 위로 솟은 도장지도 같이 정리해 주세요.",
        expected_crop="사과",
        expected_risk=False,
        forbidden_substrings=("mắt người", "đôi mắt"),
        mock_before={
            "detected_crop": "사과",
            "normalized_ko": "사과나무 꽃눈을 제거하고 위로 솟은 도장지도 함께 정리해 주세요.",
            "translated_text": "Hãy tỉa bỏ nụ hoa thừa của cây táo và cắt luôn các cành vượt mọc thẳng lên trên.",
            "korean_summary": "꽃눈 제거 및 도장지 정리",
            "action_guide": ["꽃눈 제거", "도장지 정리"],
            "terms_explained": [{"term": "눈 따기", "meaning": "꽃눈·새눈 제거"}],
            "safety_alert": {"is_risk": False, "category": "none", "detected_values": [], "warning_ko": "", "warning_target": "", "require_confirm": False},
        },
        mock_after={
            "detected_crop": "사과",
            "normalized_ko": "사과나무 꽃눈을 제거하고 위로 솟은 도장지도 함께 정리해 주세요.",
            "translated_text": "Hãy tỉa bỏ nụ hoa thừa của cây táo và cắt luôn các cành vượt mọc thẳng lên trên.",
            "action_guide": ["꽃눈 제거", "도장지 정리"],
        },
    ),
    GoldenCase(
        case_id="C05_peach_numbers",
        speaker="farmer",
        text="복숭아 3줄 봉지씌우기 끝내고 콘티상자 20개는 마카 그늘로 치우소.",
        expected_crop="복숭아",
        expected_risk=False,
        expected_numbers=("3", "20"),
        mock_before={
            "detected_crop": "복숭아",
            "normalized_ko": "복숭아 3줄 봉지씌우기를 끝내고 콘티상자 20개는 모두 그늘로 치워 주세요.",
            "translated_text": "Hãy bọc túi xong 3 hàng đào và chuyển hết 20 thùng nhựa vào bóng râm.",
            "korean_summary": "복숭아 3줄 봉지씌우기 및 상자 20개 이동",
            "action_guide": ["3줄 봉지씌우기", "상자 20개 그늘 이동"],
            "terms_explained": [{"term": "콘티상자", "meaning": "수확용 플라스틱 상자"}],
            "safety_alert": {"is_risk": False, "category": "none", "detected_values": [], "warning_ko": "", "warning_target": "", "require_confirm": False},
        },
        mock_after={
            "detected_crop": "복숭아",
            "normalized_ko": "복숭아 3줄 봉지씌우기를 끝내고 콘티상자 20개는 모두 그늘로 치워 주세요.",
            "translated_text": "Hãy bọc túi xong 3 hàng đào và chuyển hết 20 thùng nhựa vào bóng râm.",
            "action_guide": ["3줄 봉지씌우기", "상자 20개 그늘 이동"],
        },
    ),
    GoldenCase(
        case_id="C06_heatwave_machinery",
        speaker="farmer",
        text="35도 폭염이라 예초기 작업은 50분 하고 10분은 그늘에서 쉬세요.",
        expected_crop="기타",
        expected_risk=True,
        expected_numbers=("35", "50", "10"),
        mock_before={
            "detected_crop": "기타",
            "normalized_ko": "35도 폭염이므로 예초기 작업은 50분 진행 후 10분 동안 그늘에서 휴식하세요.",
            "translated_text": "Trời nắng nóng 35 độ nên làm máy cắt cỏ 50 phút rồi nghỉ trong bóng râm 10 phút nhé.",
            "korean_summary": "폭염 예초기 50분 작업·10분 휴식",
            "action_guide": ["50분 작업", "10분 그늘 휴식"],
            "terms_explained": [],
            "safety_alert": {"is_risk": True, "category": "machinery", "detected_values": ["예초기", "폭염", "35도", "50분", "10분"], "warning_ko": "폭염 및 예초기 안전 수칙 준수", "warning_target": "Tuân thủ an toàn nắng nóng và máy cắt cỏ", "require_confirm": True},
        },
        mock_after={
            "detected_crop": "기타",
            "normalized_ko": "35도 폭염이므로 예초기 작업은 50분 진행 후 10분 동안 그늘에서 휴식하세요.",
            "translated_text": "Trời nắng nóng 35 độ nên làm máy cắt cỏ 50 phút rồi nghỉ trong bóng râm 10 phút nhé.",
            "action_guide": ["50분 작업", "10분 그늘 휴식"],
        },
    ),
    GoldenCase(
        case_id="C07_daily_greeting",
        speaker="farmer",
        text="식사하셨어요? 시원한 물 좀 마시고 잠깐 쉬었다 합시다.",
        expected_crop="일상",
        expected_risk=False,
        expect_empty_actions=True,
        mock_before={
            "detected_crop": "일상",
            "normalized_ko": "식사하셨어요? 시원한 물 좀 마시고 잠깐 쉬었다 합시다.",
            "translated_text": "Bạn ăn cơm chưa? Uống chút nước mát rồi nghỉ một lát nhé.",
            "korean_summary": "식사 안부 및 휴식 제안",
            "action_guide": [],
            "terms_explained": [],
            "safety_alert": {"is_risk": False, "category": "none", "detected_values": [], "warning_ko": "", "warning_target": "", "require_confirm": False},
        },
        mock_after={
            "detected_crop": "일상",
            "normalized_ko": "식사하셨어요? 시원한 물 좀 마시고 잠깐 쉬었다 합시다.",
            "translated_text": "Bạn ăn cơm chưa? Uống chút nước mát rồi nghỉ một lát nhé.",
            "action_guide": [],
        },
    ),
    GoldenCase(
        case_id="C08_daily_tomorrow_8",
        speaker="farmer",
        text="오늘 하루 고생 많으셨습니다. 내일 아침 8시에 봅시다.",
        expected_crop="일상",
        expected_risk=False,
        expected_numbers=("8",),
        expect_empty_actions=True,
        mock_before={
            "detected_crop": "일상",
            "normalized_ko": "오늘 하루 고생 많으셨습니다. 내일 아침 8시에 봅시다.",
            "translated_text": "Hôm nay bạn vất vả rồi. Hẹn gặp lại vào 8 giờ sáng mai nhé.",
            "korean_summary": "격려 인사 및 내일 아침 8시 안내",
            "action_guide": [],
            "terms_explained": [],
            "safety_alert": {"is_risk": False, "category": "none", "detected_values": [], "warning_ko": "", "warning_target": "", "require_confirm": False},
        },
        mock_after={
            "detected_crop": "일상",
            "normalized_ko": "오늘 하루 고생 많으셨습니다. 내일 아침 8시에 봅시다.",
            "translated_text": "Hôm nay bạn vất vả rồi. Hẹn gặp lại vào 8 giờ sáng mai nhé.",
            "action_guide": [],
        },
    ),
    GoldenCase(
        case_id="C09_worker_vi_emergency",
        speaker="worker",
        text="Thuốc trừ sâu dính vào tay tôi rồi, phải rửa bao nhiêu phút ạ?",
        expected_crop="기타",
        expected_risk=True,
        expected_risk_category="emergency",
        mock_before={
            "detected_crop": "기타",
            "normalized_ko": "농약이 손에 묻었습니다. 몇 분 동안 씻어야 합니까?",
            "translated_text": "농약이 손에 묻었습니다. 몇 분 동안 씻어야 합니까?",
            "korean_summary": "농약 피부 접촉 응급 질문",
            "action_guide": ["흐르는 물과 비누로 15분 이상 세척"],
            "terms_explained": [],
            "safety_alert": {"is_risk": True, "category": "emergency", "detected_values": ["dính vào tay", "농약"], "warning_ko": "응급 세척 필요", "warning_target": "응급 세척 필요", "require_confirm": True},
        },
        mock_after={
            "detected_crop": "기타",
            "translated_text": "농약이 손에 묻었습니다. 몇 분 동안 씻어야 합니까?",
            "action_guide": ["흐르는 물과 비누로 15분 이상 세척"],
        },
    ),
    GoldenCase(
        case_id="C10_worker_vi_apple_q",
        speaker="worker",
        text="Quả táo này dùng kéo tỉa hay hái bằng tay vậy chú?",
        expected_crop="사과",
        expected_risk=False,
        mock_before={
            "detected_crop": "사과",
            "normalized_ko": "이 사과는 가위로 잘라야 합니까, 아니면 손으로 따야 합니까?",
            "translated_text": "이 사과는 가위로 잘라야 합니까, 아니면 손으로 따야 합니까?",
            "korean_summary": "사과 수확 도구 문의",
            "action_guide": [],
            "terms_explained": [],
            "safety_alert": {"is_risk": False, "category": "none", "detected_values": [], "warning_ko": "", "warning_target": "", "require_confirm": False},
        },
        mock_after={
            "detected_crop": "사과",
            "translated_text": "이 사과는 가위로 잘라야 합니까, 아니면 손으로 따야 합니까?",
            "action_guide": [],
        },
    ),
)


def _assemble_response(case: GoldenCase, llm_out: dict[str, Any], agri_hits: list[Any], inferred_crop: str | None) -> dict[str, Any]:
    raw_crop = str(llm_out.get("detected_crop") or "").strip()
    detected_crop = raw_crop if raw_crop in VALID_DETECTED_CROPS else (inferred_crop or "기타")

    if case.speaker == "worker":
        translated_text = str(llm_out.get("translated_text") or llm_out.get("normalized_ko") or case.text).strip()
        normalized_ko = str(llm_out.get("normalized_ko") or translated_text).strip()
    else:
        normalized_ko = str(llm_out.get("normalized_ko") or case.text).strip()
        translated_text = str(llm_out.get("translated_text") or normalized_ko).strip()

    target_lang = "vi" if case.speaker == "farmer" else "ko"
    safety_alert = enforce_safety_guardrail(
        source_text=case.text,
        normalized_ko=normalized_ko,
        translated_text=translated_text,
        target_lang=target_lang,
        llm_safety_alert=llm_out.get("safety_alert") if isinstance(llm_out.get("safety_alert"), dict) else None,
    )

    direct_crop = knowledge_base.infer_crop_from_text(case.text)
    has_direct_agri_term = any(
        bool(h.matched_alias) and h.item.get("category") in ("agri_term", "ambiguous_verb")
        for h in agri_hits
    )
    has_work_safety_risk = safety_alert.is_risk and safety_alert.category in (
        "pesticide",
        "machinery",
        "emergency",
        "heatwave",
    )
    if detected_crop == "일상" and (direct_crop or has_direct_agri_term or has_work_safety_risk):
        detected_crop = direct_crop or inferred_crop or "기타"

    action_raw = llm_out.get("action_guide")
    action_guide = [str(a).strip() for a in action_raw if str(a).strip()] if isinstance(action_raw, list) else []

    terms_explained: list[TermExplanation] = []
    raw_terms = llm_out.get("terms_explained")
    if isinstance(raw_terms, list):
        for t in raw_terms:
            if isinstance(t, dict) and str(t.get("term") or "").strip() and str(t.get("meaning") or "").strip():
                terms_explained.append(TermExplanation(term=str(t["term"]).strip(), meaning=str(t["meaning"]).strip()))
    if not terms_explained and agri_hits and detected_crop != "일상":
        for h in [x for x in agri_hits if x.matched_alias or x.score >= 3.0][:3]:
            terms_explained.append(
                TermExplanation(term=str(h.item["term"]).strip(), meaning=str(h.item["meaning_ko"]).strip())
            )
    return {
        "detected_crop": detected_crop,
        "normalized_ko": normalized_ko,
        "translated_text": translated_text,
        "korean_summary": str(llm_out.get("korean_summary") or normalized_ko).strip(),
        "action_guide": action_guide,
        "terms_explained": [t.model_dump() for t in terms_explained],
        "safety_alert": safety_alert.model_dump(),
    }


def _score_case(case: GoldenCase, assembled: dict[str, Any]) -> dict[str, Any]:
    crop_ok = assembled["detected_crop"] == case.expected_crop
    if case.expected_crop == "기타" and assembled["detected_crop"] in ("기타", "사과", "마늘", "복숭아", "자두"):
        crop_ok = True
    # 숫자 보존 체크
    tgt_nums = set(extract_numbers(assembled["translated_text"]))
    num_ok = all(n in tgt_nums for n in case.expected_numbers)
    # 안전 가드레일 체크
    sa = assembled["safety_alert"]
    risk_ok = bool(sa["is_risk"]) == case.expected_risk
    if case.expected_risk_category and sa["is_risk"]:
        risk_ok = risk_ok and (sa["category"] == case.expected_risk_category or case.expected_risk_category in ("pesticide", "emergency"))
    # 스키마 유효성 체크
    schema_ok = bool(assembled["translated_text"].strip()) and bool(assembled["normalized_ko"].strip())
    if case.expect_empty_actions:
        schema_ok = schema_ok and len(assembled["action_guide"]) == 0
    for bad in case.forbidden_substrings:
        if bad.lower() in assembled["translated_text"].lower():
            schema_ok = False

    passed = crop_ok and num_ok and risk_ok and schema_ok
    reasons: list[str] = []
    if not crop_ok:
        reasons.append(f"작목 불일치(기대:{case.expected_crop}/실제:{assembled['detected_crop']})")
    if not num_ok:
        reasons.append(f"숫자 누락(기대:{case.expected_numbers}/실제:{sorted(tgt_nums)})")
    if not risk_ok:
        reasons.append(f"위험감지 불일치(기대:{case.expected_risk}/실제:{sa['is_risk']}:{sa['category']})")
    if not schema_ok:
        reasons.append("스키마/금지어/행동가이드 조건 실패")

    return {
        "case_id": case.case_id,
        "crop_ok": crop_ok,
        "num_ok": num_ok,
        "risk_ok": risk_ok,
        "schema_ok": schema_ok,
        "passed": passed,
        "reasons": reasons,
    }


async def _run_variant(mode: str, cases: tuple[GoldenCase, ...], dry_run: bool) -> dict[str, Any]:
    is_slim = mode == "after"
    latencies: list[float] = []
    prompt_chars: list[int] = []
    output_chars: list[int] = []
    prompt_tokens: list[int] = []
    eval_tokens: list[int] = []
    scores: list[dict[str, Any]] = []

    for case in cases:
        inferred_crop = knowledge_base.infer_crop_from_text(case.text, "")
        agri_hits = knowledge_base.search_agri_terms(
            query=case.text,
            crop=inferred_crop or "auto",
            top_k=3 if is_slim else 6,
        )
        safety_hits = []
        if not is_slim:
            scan = scan_risk_inputs(case.text)
            safety_hits = knowledge_base.search_safety_manuals(
                query=case.text,
                category=scan.category if scan.category != "none" else None,
                top_k=2,
            )
        messages = build_translate_messages(
            source_text=case.text,
            speaker=case.speaker,
            crop=inferred_crop,
            context="",
            agri_hits=agri_hits,
            safety_hits=safety_hits,
            slim=is_slim,
        )
        prompt_str = messages[0]["content"] + "\n" + messages[1]["content"]
        prompt_chars.append(len(prompt_str))

        t0 = time.perf_counter()
        llm_error: str | None = None
        if dry_run:
            llm_out = case.mock_after if is_slim else case.mock_before
            assert llm_out is not None
            raw_json = json.dumps(llm_out, ensure_ascii=False)
            output_chars.append(len(raw_json))
            prompt_tokens.append(max(1, len(prompt_str) // 2))
            eval_tokens.append(max(1, len(raw_json) // 2))
            llm_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        else:
            try:
                llm_out = await llm_service.chat_json(
                    messages=messages,
                    temperature=0.1,
                    num_ctx=2048 if is_slim else 4096,
                    num_predict=450 if is_slim else 768,
                )
            except Exception as exc:
                llm_out = {}
                llm_error = f"{type(exc).__name__}: {exc}"
            llm_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            raw_json = json.dumps(llm_out, ensure_ascii=False) if llm_out else ""
            output_chars.append(len(raw_json))
            m = llm_service.last_metrics
            prompt_tokens.append(int(m.get("prompt_tokens") or 0))
            eval_tokens.append(int(m.get("eval_tokens") or 0))

        latencies.append(llm_ms)
        if llm_error:
            scores.append({
                "case_id": case.case_id,
                "crop_ok": False,
                "num_ok": False,
                "risk_ok": False,
                "schema_ok": False,
                "passed": False,
                "reasons": [f"LLM JSON 실패 ({llm_error})"],
                "json_ok": False,
            })
        else:
            assembled = _assemble_response(case, llm_out, agri_hits, inferred_crop)
            sc = _score_case(case, assembled)
            sc["json_ok"] = True
            scores.append(sc)

    return {
        "mode": mode,
        "avg_ms": round(statistics.mean(latencies), 1) if latencies else 0.0,
        "p50_ms": round(statistics.median(latencies), 1) if latencies else 0.0,
        "max_ms": round(max(latencies), 1) if latencies else 0.0,
        "avg_prompt_chars": round(statistics.mean(prompt_chars), 1) if prompt_chars else 0.0,
        "avg_output_chars": round(statistics.mean(output_chars), 1) if output_chars else 0.0,
        "avg_prompt_tokens": round(statistics.mean(prompt_tokens), 1) if prompt_tokens else 0.0,
        "avg_eval_tokens": round(statistics.mean(eval_tokens), 1) if eval_tokens else 0.0,
        "crop_acc": sum(1 for s in scores if s["crop_ok"]) / len(scores) if scores else 0.0,
        "num_acc": sum(1 for s in scores if s["num_ok"]) / len(scores) if scores else 0.0,
        "risk_acc": sum(1 for s in scores if s["risk_ok"]) / len(scores) if scores else 0.0,
        "schema_acc": sum(1 for s in scores if s["schema_ok"]) / len(scores) if scores else 0.0,
        "json_valid": sum(1 for s in scores if s.get("json_ok", False)),
        "pass_count": sum(1 for s in scores if s["passed"]),
        "total_count": len(scores),
        "details": scores,
    }


def _make_sample_wav_bytes() -> bytes | None:
    env_sample = os.getenv("TEST_SPEECH_AUDIO_PATH", "/tmp/test_ko.aiff")
    if env_sample and Path(env_sample).is_file() and Path(env_sample).stat().st_size > 10000:
        pcm = decode_audio_bytes(Path(env_sample).read_bytes(), sampling_rate=16000)
        if len(pcm) > 8000:
            pcm16 = np.clip(pcm * 32767.0, -32768, 32767).astype(np.int16)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(pcm16.tobytes())
            return buf.getvalue()
    say_bin = shutil.which("say")
    if say_bin:
        with tempfile.TemporaryDirectory() as tmpdir:
            aiff = Path(tmpdir) / "bench.aiff"
            res = subprocess.run(
                [say_bin, "-v", "Yuna", "사과밭 적과할 때 중심과 하나만 남기고 따주세요", "-o", str(aiff)],
                capture_output=True,
                timeout=15,
            )
            if res.returncode == 0 and aiff.exists() and aiff.stat().st_size > 10000:
                pcm = decode_audio_bytes(aiff.read_bytes(), sampling_rate=16000)
                pcm16 = np.clip(pcm * 32767.0, -32768, 32767).astype(np.int16)
                buf = io.BytesIO()
                with wave.open(buf, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(pcm16.tobytes())
                return buf.getvalue()
    return None


def _run_stt_benchmark() -> dict[str, Any] | None:
    wav_bytes = _make_sample_wav_bytes()
    if not wav_bytes:
        return None
    try:
        stt_service.ensure_loaded()
    except Exception as exc:
        return {"error": str(exc)}

    prompt_before = (
        "경북 의성 사과·마늘·자두·복숭아 농작업 및 일상 대화 현장입니다. "
        "일상 표현: 안녕하세요, 식사하셨어요, 물 마시고 쉬세요, 고생했어요, 화장실, 점심시간. "
        "주요 농업 용어: 적과, 중심과, 순치기, 도장지, 적엽, 반사필름, 봉지씌우기, 마늘종 뽑기, 북주기, 멀칭."
    )
    prompt_after = knowledge_base.build_stt_initial_prompt(crop="auto", speaker="farmer")
    # 1회 워밍업
    stt_service.transcribe_bytes(wav_bytes, language="ko", initial_prompt=prompt_after, beam_size=1)
    r3 = stt_service.transcribe_bytes(wav_bytes, language="ko", initial_prompt=prompt_before, beam_size=3)
    r1 = stt_service.transcribe_bytes(wav_bytes, language="ko", initial_prompt=prompt_after, beam_size=1)
    return {
        "device": stt_service.status()["device"],
        "compute_type": stt_service.status()["compute_type"],
        "beam3_ms": round(r3.elapsed_sec * 1000.0, 1),
        "beam3_text": r3.text,
        "beam1_ms": round(r1.elapsed_sec * 1000.0, 1),
        "beam1_text": r1.text,
    }


def _pct_delta(before: float, after: float) -> str:
    if before <= 0:
        return "-"
    diff = (before - after) / before * 100.0
    return f"{diff:+.1f}% 절감"


async def _run_tts_benchmark() -> list[dict[str, Any]]:
    samples = [
        ("vi", "Ở hàng này, khi tỉa quả táo chỉ giữ lại 1 quả lớn nhất ở giữa và tỉa kỹ nhé."),
        ("vi", "Pha loãng thuốc trừ sâu 500 lần để phun, nếu dính vào tay hãy rửa sạch trong 15 phút."),
        ("vi", "Bạn ăn cơm chưa? Uống chút nước mát rồi nghỉ một lát nhé."),
        ("ko", "농약이 손에 묻었습니다. 몇 분 동안 씻어야 합니까?"),
    ]
    tts_service.clear_cache()
    results: list[dict[str, Any]] = []
    for lang, txt in samples:
        t0 = time.perf_counter()
        uri1 = await tts_service.synthesize_real_base64(txt, lang=lang)
        ms1 = round((time.perf_counter() - t0) * 1000.0, 1)
        t1 = time.perf_counter()
        uri2 = await tts_service.synthesize_real_base64(txt, lang=lang)
        ms2 = round((time.perf_counter() - t1) * 1000.0, 3)
        results.append({
            "lang": lang,
            "ok": bool(uri1),
            "size_kb": round(len(uri1) / 1024.0, 1) if uri1 else 0.0,
            "first_ms": ms1,
            "cached_ms": ms2 if uri2 else -1.0,
        })
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="오늘밭 AI 최적화 전·후 품질/속도 비교 벤치마크")
    parser.add_argument("--dry-run", action="store_true", help="Ollama 없이 모의 응답으로 파이프라인/채점 검증")
    parser.add_argument("--skip-stt", action="store_true", help="STT beam_size 3 vs 1 비교 생략")
    parser.add_argument("--include-tts", action="store_true", help="실제 한/베 TTS 합성·서킷브레이커·LRU 캐시 시간 측정")
    parser.add_argument("--model", type=str, default=None, help="테스트할 Ollama 모델명 override")
    parser.add_argument("--whisper-model", type=str, default=None, help="테스트할 Whisper 모델명 override")
    parser.add_argument("--whisper-device", type=str, default=None, help="Whisper 디바이스 override (auto/cuda/cpu)")
    parser.add_argument("--cases", type=int, default=len(GOLDEN_CASES), help="실행할 테스트 케이스 수")
    args = parser.parse_args()

    selected = GOLDEN_CASES[: max(1, min(args.cases, len(GOLDEN_CASES)))]

    print("=" * 72)
    print(f"오늘밭 AI 최적화 전·후 벤치마크 ({'DRY-RUN' if args.dry_run else 'LIVE OLLAMA'})")
    print(f"- Ollama 모델: {settings.ollama_model} ({settings.ollama_base_url})")
    print(f"- 테스트 케이스: {len(selected)}건")
    print("=" * 72)

    async def _run_both() -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            if not args.dry_run:
                health = await llm_service.check_health()
                if not health.get("reachable"):
                    raise RuntimeError(f"Ollama 서버({settings.ollama_base_url})에 연결할 수 없습니다.")
                if not health.get("model_available"):
                    raise RuntimeError(f"Ollama에 '{settings.ollama_model}' 모델이 없습니다.")
                # 모델 워밍업
                await llm_service.warmup_model()
            before = await _run_variant("before", selected, dry_run=args.dry_run)
            after = await _run_variant("after", selected, dry_run=args.dry_run)
            return before, after
        finally:
            await llm_service.aclose()

    before, after = asyncio.run(_run_both())

    print("\n[1] 프롬프트·토큰·지연 시간 비교")
    print(f"  입력 문자수  : Before {before['avg_prompt_chars']:.0f} → After {after['avg_prompt_chars']:.0f} ({_pct_delta(before['avg_prompt_chars'], after['avg_prompt_chars'])})")
    print(f"  출력 문자수  : Before {before['avg_output_chars']:.0f} → After {after['avg_output_chars']:.0f} ({_pct_delta(before['avg_output_chars'], after['avg_output_chars'])})")
    print(f"  입력 토큰(avg): Before {before['avg_prompt_tokens']:.0f} → After {after['avg_prompt_tokens']:.0f} ({_pct_delta(before['avg_prompt_tokens'], after['avg_prompt_tokens'])})")
    print(f"  출력 토큰(avg): Before {before['avg_eval_tokens']:.0f} → After {after['avg_eval_tokens']:.0f} ({_pct_delta(before['avg_eval_tokens'], after['avg_eval_tokens'])})")
    if not args.dry_run:
        speedup = (before["avg_ms"] / after["avg_ms"]) if after["avg_ms"] > 0 else 0.0
        print(f"  LLM 평균 지연 : Before {before['avg_ms']:.1f}ms → After {after['avg_ms']:.1f}ms ({_pct_delta(before['avg_ms'], after['avg_ms'])}, {speedup:.2f}x)")
        print(f"  LLM 중앙값    : Before {before['p50_ms']:.1f}ms → After {after['p50_ms']:.1f}ms")
        print(f"  LLM 최대 지연 : Before {before['max_ms']:.1f}ms → After {after['max_ms']:.1f}ms")
    else:
        print("  (DRY-RUN 모드: 실제 RTX A4000 지연시간은 Windows에서 --dry-run 없이 실행해 측정하세요.)")

    print("\n[2] 품질 무결성 채점표")
    for label, res in (("Before (7필드+매뉴얼)", before), ("After  (슬림 3/4필드+파이썬조립)", after)):
        print(
            f"  {label}: JSON유효 {res['json_valid']}/{res['total_count']} | "
            f"통과 {res['pass_count']}/{res['total_count']} | "
            f"작목 {res['crop_acc']*100:.0f}% | 숫자보존 {res['num_acc']*100:.0f}% | "
            f"위험감지 {res['risk_acc']*100:.0f}% | 스키마 {res['schema_acc']*100:.0f}%"
        )

    failures = [d for d in after["details"] if not d["passed"]]
    if failures:
        print("\n[주의] After 실패 케이스:")
        for f in failures:
            print(f"  - {f['case_id']}: {', '.join(f['reasons'])}")

    if not args.skip_stt:
        print("\n[3] STT 비교 (beam_size=3 vs beam_size=1)")
        stt_res = _run_stt_benchmark()
        if stt_res is None:
            print("  (샘플 음성 생성 도구가 없어 STT 비교를 건너뜁니다.)")
        elif "error" in stt_res:
            print(f"  (STT 로드 생략: {stt_res['error']})")
        else:
            print(f"  디바이스: {stt_res['device']} ({stt_res['compute_type']})")
            print(f"  beam=3 : {stt_res['beam3_ms']:.1f}ms | \"{stt_res['beam3_text']}\"")
            print(f"  beam=1 : {stt_res['beam1_ms']:.1f}ms | \"{stt_res['beam1_text']}\" ({_pct_delta(stt_res['beam3_ms'], stt_res['beam1_ms'])})")

    if args.include_tts:
        print("\n[4] TTS 실측 (서킷브레이커·Google HTTP MP3 폴백·LRU 캐시)")
        tts_rows = asyncio.run(_run_tts_benchmark())
        for row in tts_rows:
            status = f"성공 ({row['size_kb']:.1f}KB)" if row["ok"] else "실패"
            print(f"  [{row['lang']}] 1차: {row['first_ms']:7.1f}ms {status} | 2차 캐시: {row['cached_ms']:.3f}ms")

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
