"""공개 페이지에서 추출한 사실값의 결정적 품질 검사."""

from __future__ import annotations

import re
from typing import Any, Mapping


def normalize_scalar(value: str) -> str:
    """자리표시자 비교용 정규화.

    번역·성분명 동치 추론은 하지 않는다. 공백과 문장부호만 제거해
    ``상세페이지 참고`` 같은 명백한 자리표시자를 정확히 거른다.
    """

    return re.sub(r"[\s.,·:;()\[\]{}_-]+", "", value).casefold()


def validate_full_ingredients(
    value: Any,
    rules: Mapping[str, Any],
) -> tuple[str, ...]:
    """전성분 후보가 최소한 목록 형태인지 검사한다.

    오탐 승인보다 검토 전환을 우선한다. 단일 성분 제품처럼 실제로 쉼표가
    없을 수 있는 예외는 사람이 확인하며, 이 함수는 owner 검증을 대체하지 않는다.
    """

    if not isinstance(value, str) or not value.strip():
        return ("missing",)

    errors: list[str] = []
    normalized = normalize_scalar(value)
    rejected = {
        normalize_scalar(str(item))
        for item in rules.get("rejected_exact_normalized_values", [])
    }
    if normalized in rejected:
        errors.append("placeholder_value")

    minimum_characters = int(rules.get("minimum_characters", 0))
    if len(normalized) < minimum_characters:
        errors.append("too_short")

    minimum_delimiters = int(rules.get("minimum_delimiter_count", 0))
    if value.count(",") < minimum_delimiters:
        errors.append("insufficient_list_structure")

    return tuple(errors)
