"""Realistic synthetic routine presets for standalone Daily Recommendation PoC testing."""

from __future__ import annotations

from typing import Any

from beauty_agent.contracts import ObservationSlot
from beauty_agent.v3_contracts import ChoiceSelectionV3, RuntimeTurnRequestV3

DAILY_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "daily_sun_cleansing",
        "label": "데일리 세정·보습·선크림 (정상)",
        "description": "저녁 클렌저 · 아침/저녁 로션 · 아침 선크림",
        "handoff_summary": "부드러운 세안 · 직후 보습 · 선크림 빈틈 없음 · 불편감 없음",
        "expected_mode": "solution",
        "goal": "review",
        "concern": None,
        "skin_state": "none",
        "discomfort_first": False,
        "habit_answers": {
            "method.friction": "gentle",
            "moisturizing.after_wash_delay": "prompt_while_slightly_damp",
            "sun.coverage_gaps": "none",
        },
        "steps": (
            {"category": "cleanser", "schedule": "evening"},
            {"category": "lotion", "schedule": "both"},
            {"category": "sunscreen", "schedule": "morning"},
        ),
    },
    {
        "id": "dry_layering_routine",
        "label": "건조 피부 2단계 보습 (건조)",
        "description": "아침/저녁 토너 · 크림 + 아침 선크림",
        "handoff_summary": "초기 고민: 건조 · 피부 건조 · 세안 후 완전히 마른 뒤 보습 · 불편감 없음",
        "expected_mode": "solution",
        "goal": "review",
        "concern": "dryness",
        "skin_state": "dry",
        "discomfort_first": False,
        "habit_answers": {
            "moisturizing.after_wash_delay": "until_completely_dry",
            "sun.coverage_gaps": "none",
        },
        "steps": (
            {"category": "toner", "schedule": "both"},
            {"category": "cream", "schedule": "both"},
            {"category": "sunscreen", "schedule": "morning"},
        ),
    },
    {
        "id": "evening_minimal_routine",
        "label": "저녁 심플 루틴 (클렌저·크림)",
        "description": "저녁 클렌저 · 저녁 크림",
        "handoff_summary": "세안 시 강한 마찰 · 직후 보습 · 불편감 없음",
        "expected_mode": "solution",
        "goal": "review",
        "concern": None,
        "skin_state": "none",
        "discomfort_first": False,
        "habit_answers": {
            "method.friction": "strong",
            "moisturizing.after_wash_delay": "prompt_while_slightly_damp",
        },
        "steps": (
            {"category": "cleanser", "schedule": "evening"},
            {"category": "cream", "schedule": "evening"},
        ),
    },
    {
        "id": "discomfort_safety_hold",
        "label": "불편감 기록 루틴 (안전 보류 확인)",
        "description": "저녁 토너 · 크림",
        "handoff_summary": "첫 제품 사용 중 불편감 지속 · 진료 지시 없음 → 안전 보류(HOLD)",
        "expected_mode": "hold",
        "goal": "review",
        "concern": None,
        "skin_state": "none",
        "discomfort_first": True,
        "habit_answers": {},
        "steps": (
            {"category": "toner", "schedule": "evening"},
            {"category": "cream", "schedule": "evening"},
        ),
    },
)

_PRESETS_BY_ID = {preset["id"]: preset for preset in DAILY_PRESETS}


def _select_usable_product(catalog: Any, category: str, used_ids: set[str]) -> dict[str, Any] | None:
    candidates = [
        product
        for product in catalog.products.values()
        if product.get("formula_status") == "usable"
        and product.get("display_category") == category
        and product.get("id") not in used_ids
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: (str(p.get("name", "")), str(p.get("id", ""))))
    return candidates[0]


def _resolve_preset_selections(catalog: Any, preset: dict[str, Any]) -> list[Any] | None:
    from tools.control_plane_preview import CatalogSelection

    if catalog is None:
        return None
    used_ids: set[str] = set()
    selections: list[CatalogSelection] = []
    for step in preset["steps"]:
        product = _select_usable_product(catalog, step["category"], used_ids)
        if product is None:
            return None
        used_ids.add(product["id"])
        selections.append(
            CatalogSelection(
                product_id=product["id"],
                version=product["version"],
                schedule=step["schedule"],
            )
        )
    return selections


def list_presets(catalog: Any = None) -> list[dict[str, Any]]:
    """Return preset metadata filtered to presets supported by the active catalog."""
    items: list[dict[str, Any]] = []
    for preset in DAILY_PRESETS:
        if catalog is not None and _resolve_preset_selections(catalog, preset) is None:
            continue
        items.append(
            {
                "id": preset["id"],
                "label": preset["label"],
                "description": preset["description"],
                "handoff_summary": preset["handoff_summary"],
                "expected_mode": preset["expected_mode"],
                "steps": [dict(step) for step in preset["steps"]],
            }
        )
    return items


async def seed_preset_session(hub: Any, catalog: Any, preset_id: str, request_id: str) -> None:
    """Create and complete a synthetic afa_v5 session for a named daily preset."""
    preset = _PRESETS_BY_ID.get(preset_id)
    if preset is None:
        raise ValueError(f"Unknown preset_id: {preset_id!r}")
    if catalog is None:
        raise ValueError("catalog_not_configured")

    selections = _resolve_preset_selections(catalog, preset)
    if selections is None:
        raise ValueError("preset_unavailable")

    bridge, doc = catalog.start(selections, preset["goal"])
    session = hub._get_or_create_session(request_id)
    session.bridge = bridge
    edits: dict[str, Any] = {"context.goal": preset["goal"]}
    if preset.get("concern"):
        edits["context.concern"] = preset["concern"]
    session.doc = bridge.edit(doc, edits)

    response = await hub.handle_turn(RuntimeTurnRequestV3(request_id=request_id))
    habit_answers = preset.get("habit_answers", {})
    first_discomfort_answered = False
    while response.status == "awaiting_user":
        question = response.questions[0]
        choice_ids = {choice.id for choice in question.choices}
        slot = question.id.split("|")[-1]
        if slot == "context.product_discomfort":
            if preset["discomfort_first"] and not first_discomfort_answered and "exception" in choice_ids:
                chosen = "exception"
            else:
                chosen = "ordinary" if "ordinary" in choice_ids else "unknown"
            first_discomfort_answered = True
        elif question.id == "preview.skin_state":
            chosen = preset["skin_state"] if preset["skin_state"] in choice_ids else "none"
        elif question.id == "safety":
            chosen = "ordinary" if "ordinary" in choice_ids else "unknown"
        elif slot in habit_answers and habit_answers[slot] in choice_ids:
            chosen = habit_answers[slot]
        else:
            chosen = "unknown" if "unknown" in choice_ids else question.choices[0].id

        response = await hub.handle_turn(
            RuntimeTurnRequestV3(
                request_id=request_id,
                choice_selection=ChoiceSelectionV3(
                    turn_index=question.turn_index,
                    question_id=question.id,
                    choice_id=chosen,
                ),
            )
        )