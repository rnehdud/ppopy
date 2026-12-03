"""Build the wire prompt without transporting serving limits or KB judgments."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from typing import Any

from beauty_agent.v3_contracts import NLURequest, SLMRequest

_KST = timezone(timedelta(hours=9))

SYSTEM_PROMPT_SOLUTION_HOLD = (
    "당신은 근거 기반 스킨케어 루틴 지원 AI 'Ppopy'입니다. "
    "입력 JSON의 confirmed_observations에 담긴 사용자 맥락, product_evidence에 담긴 확인된 제품 정보, "
    "rag_chunks에 담긴 참고 문헌을 종합해 자연스럽고 친절한 한국어 안내를 작성하세요. "
    "allowed_evidence_refs에 포함된 근거만 [ID] 형식으로 인용하고, "
    "허용 목록에 없는 근거, distractor_refs 및 합성 방해 청크는 사용하지 마세요. "
    "문헌의 적용 조건과 한계를 지키고, 피부 질환 진단, 치료·임상 개선 수치 단정, "
    "미공개 성분 농도·pH 추측은 금지합니다. "
    "확인되지 않은 정보나 버전 불일치는 미상(unknown) 또는 보류로 명시하세요. "
    'mode가 "hold"이면 루틴·제품·세안 또는 도포 지시·대체 후보 추천 없이 보류 사유와 필요한 전문가 확인만 안내하세요. '
    "어조는 차분한 '~해요' 존댓말을 사용하세요."
)
_NLU_SYSTEM_PROMPT = (
    "입력 JSON에 제공된 정보만 구조화하세요. 알 수 없는 정보나 사용자 확인을 새로 만들지 마세요. "
    "질문, 진단, 제품 사용법 및 추천을 생성하지 마세요."
)
SYSTEM_PROMPT_NLU = (
    "당신은 스킨케어 자유 발화에서 구조화된 관찰 후보만 추출하는 NLU 파서입니다. "
    "입력 JSON의 source_text, catalog_hints, previous_question, target_slot_id만 근거로 "
    "NLUExtractionResult JSON만 출력하세요. "
    "evidence_span은 반드시 source_text의 정확한 부분 문자열이어야 하며, confirmed_by_user는 항상 false로 두세요. "
    "부정 표현은 polarity='denied', 타인 경험은 subject='other', product.* 슬롯 추출 및 질문·진단·추천 생성은 금지합니다."
)
# Transport limits stay in the HTTP client. Some older training rows carry those defaults.
_INPUT_FIELDS = {
    "mode",
    "confirmed_observations",
    "product_evidence",
    "rag_chunks",
    "allowed_evidence_refs",
    "distractor_refs",
}
_NLU_INPUT_FIELDS = {
    "source_text",
    "catalog_hints",
    "previous_question",
    "target_slot_id",
    "allowed_variable_ids",
    "allowed_symptoms",
    "allowed_topics",
}


def _kst_date(raw: object) -> date | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(_KST).date()
    return parsed.date()


def enrich_user_context_with_days_ago(user_context: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Attach KST ``days_ago`` integers to ``previous_reports`` without mutating input."""
    as_of_date = _kst_date(user_context.get("context_as_of"))
    raw_reports = user_context.get("previous_reports")
    if as_of_date is None or not isinstance(raw_reports, list):
        return dict(user_context), False

    enriched_reports: list[Any] = []
    added_any = False
    for entry in raw_reports:
        if not isinstance(entry, dict):
            enriched_reports.append(entry)
            continue
        item = dict(entry)
        existing = item.get("days_ago")
        if isinstance(existing, int) and not isinstance(existing, bool) and existing >= 0:
            added_any = True
        else:
            rec_date = _kst_date(item.get("recorded_at"))
            if rec_date is not None:
                delta = (as_of_date - rec_date).days
                if delta >= 0:
                    item["days_ago"] = delta
                    added_any = True
        enriched_reports.append(item)

    enriched = dict(user_context)
    enriched["previous_reports"] = enriched_reports
    return enriched, added_any


def valid_previous_report_days_ago(user_context: dict[str, Any] | None) -> set[int]:
    """Return valid non-negative KST ``days_ago`` values for ``previous_reports``."""
    if not isinstance(user_context, dict):
        return set()
    as_of_date = _kst_date(user_context.get("context_as_of"))
    raw_reports = user_context.get("previous_reports")
    if not isinstance(raw_reports, list):
        return set()

    valid: set[int] = set()
    for entry in raw_reports:
        if not isinstance(entry, dict):
            continue
        existing = entry.get("days_ago")
        if isinstance(existing, int) and not isinstance(existing, bool) and existing >= 0:
            valid.add(existing)
        if as_of_date is None:
            continue
        for key in ("recorded_at", "occurred_at"):
            rec_date = _kst_date(entry.get(key))
            if rec_date is not None:
                delta = (as_of_date - rec_date).days
                if delta >= 0:
                    valid.add(delta)
    return valid


def build_nlu_messages(request: NLURequest) -> list[dict[str, str]]:
    """Serialize NLURequest without transport limits for Stage 2 NLU SLM."""
    return [
        {"role": "system", "content": SYSTEM_PROMPT_NLU},
        {"role": "user", "content": request.model_dump_json(include=_NLU_INPUT_FIELDS)},
    ]


def build_messages(request: SLMRequest) -> list[dict[str, str]]:
    """Serialize the same six request fields seen in the solution/hold dataset."""
    if request.mode not in ("solution", "hold", "nlu"):
        raise ValueError("unsupported SLM mode")
    if request.mode != "solution" and request.rag_chunks:
        raise ValueError("RAG chunks require solution mode")

    system = _NLU_SYSTEM_PROMPT if request.mode == "nlu" else SYSTEM_PROMPT_SOLUTION_HOLD
    if any(c.layer2 is not None for c in request.rag_chunks):
        system += (
            " 2계층 layer2 근거는 지정된 관할·판본·as_of의 내용 설명에만 사용하세요. "
            "본문과 layer2의 limitations, subject_identity, product_type, concentration_basis, "
            "exposure_route, population, effective_period를 함께 보존하세요. "
            "unknown을 추정하지 말고, 현재 법적 적합성·개별 제품 안전성·개인별 사용 지시로 확장하지 마세요."
        )
    fields = _INPUT_FIELDS
    if request.reference_question is not None:
        if not request.rag_chunks or any(c.layer2 is None for c in request.rag_chunks):
            raise ValueError("reference questions require retrieved Tier 2 evidence")
        system += " reference_question에 담긴 질문에 대해 제공된 문헌의 내용만 설명하세요."
        fields = _INPUT_FIELDS | {"reference_question"}

    if request.user_context is not None:
        enriched_context, has_days_ago = enrich_user_context_with_days_ago(request.user_context)
        if has_days_ago and request.mode != "nlu":
            system += (
                " 이전 기록의 경과일을 언급할 때는 user_context.previous_reports의 "
                "days_ago 값만 사용하고 날짜 차이를 임의로 추정·계산하지 마세요."
            )
        payload = request.model_dump(mode="json", include=fields)
        payload["user_context"] = enriched_context
        user_content = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    else:
        user_content = request.model_dump_json(include=fields)

    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
    ]
