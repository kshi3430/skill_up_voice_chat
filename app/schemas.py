from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SpeakerType = Literal["farmer", "worker"]
CropType = Literal["사과", "마늘", "복숭아", "자두", "기타"]
SafetyCategory = Literal["none", "pesticide", "heatwave", "machinery", "emergency", "number_mismatch"]

VALID_CROPS: tuple[str, ...] = ("사과", "마늘", "복숭아", "자두", "기타")
VALID_DETECTED_CROPS: tuple[str, ...] = ("사과", "마늘", "복숭아", "자두", "기타", "일상")
REQUIRED_JOB_SLOTS: tuple[str, ...] = (
    "date",
    "location",
    "crop",
    "headcount",
    "work_time",
    "experience_level",
)


class ErrorResponse(BaseModel):
    error_code: str
    message: str


class HealthModels(BaseModel):
    stt: str
    llm: str
    tts: str


class RuntimeDiagnostics(BaseModel):
    stt_model: str
    stt_device: str
    stt_compute_type: str
    stt_beam_size: int
    stt_fallback_reason: str | None = None
    llm_model: str
    tts_cache_size: int = 0
    last_timings_ms: dict[str, float] = Field(default_factory=dict)


class HealthResponse(BaseModel):
    status: str = "ok"
    models: HealthModels
    diagnostics: RuntimeDiagnostics | None = None


class TermExplanation(BaseModel):
    term: str
    meaning: str


class SafetyAlert(BaseModel):
    is_risk: bool = False
    category: str = "none"
    detected_values: list[str] = Field(default_factory=list)
    warning_ko: str = ""
    warning_target: str = ""
    require_confirm: bool = False


class TranslateVoiceResponse(BaseModel):
    message_id: str
    speaker: SpeakerType
    source_lang: Literal["ko", "vi"]
    target_lang: Literal["ko", "vi"]
    detected_crop: str = "일상"
    source_text: str
    normalized_ko: str
    translated_text: str
    korean_summary: str
    action_guide: list[str] = Field(default_factory=list)
    terms_explained: list[TermExplanation] = Field(default_factory=list)
    safety_alert: SafetyAlert = Field(default_factory=SafetyAlert)
    audio_base64: str


class WorkNoteMessage(BaseModel):
    speaker: SpeakerType = "farmer"
    source_text: str = ""
    translated_text: str = ""


class WorkNoteRequest(BaseModel):
    crop: str = "auto"
    messages: list[WorkNoteMessage] = Field(default_factory=list)
    skip_tts: bool = False


class WorkNoteTask(BaseModel):
    step: int
    text_ko: str
    text_vi: str


class WorkNoteResponse(BaseModel):
    note_id: str
    crop: str
    title_ko: str
    title_vi: str
    tasks: list[WorkNoteTask] = Field(default_factory=list)
    tools_ko: list[str] = Field(default_factory=list)
    tools_vi: list[str] = Field(default_factory=list)
    cautions_ko: list[str] = Field(default_factory=list)
    cautions_vi: list[str] = Field(default_factory=list)
    done_criteria_ko: str = ""
    done_criteria_vi: str = ""
    tts_summary_base64: str = ""


class JobSlots(BaseModel):
    date: str | None = None
    location: str | None = None
    crop: str | None = None
    headcount: int | None = None
    work_time: str | None = None
    experience_level: str | None = None


class RecommendedWorker(BaseModel):
    worker_id: str
    name: str
    match_score: int
    distance_km: float
    experience: str
    reason: str


class JobRequestResponse(BaseModel):
    transcript: str
    updated_slots: JobSlots
    missing_fields: list[str] = Field(default_factory=list)
    is_completed: bool = False
    reply_text: str
    reply_audio_base64: str
    recommended_workers: list[RecommendedWorker] = Field(default_factory=list)


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1500)
    lang: Literal["ko", "vi"] = "vi"


class TTSResponse(BaseModel):
    lang: Literal["ko", "vi"]
    audio_base64: str
