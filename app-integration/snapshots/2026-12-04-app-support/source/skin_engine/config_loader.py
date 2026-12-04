"""Config 로더. 임계값/팔레트/게이트 규칙을 JSON에서 읽어온다.

원칙(로드맵 4.3): 임계값을 코드에 하드코딩하지 않고 config 파일로 분리한다.
캘리브레이션 데이터 확보 후에는 이 JSON만 교체하면 코드 수정 없이 재보정된다.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_CONFIG_DIR = Path(__file__).resolve().parent / "config"


@lru_cache(maxsize=None)
def load(name: str) -> dict:
    """config/<name>.json 을 로드(캐시)."""
    path = _CONFIG_DIR / f"{name}.json"
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def classifier_thresholds() -> dict:
    return load("classifier_thresholds")


def safety_gate_rules() -> dict:
    return load("safety_gate_rules")


def ingredient_palette() -> dict:
    return load("ingredient_palette")
