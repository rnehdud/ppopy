"""Prepare an inactive, pinned KB update on an explicit server archive. No network."""
from pathlib import Path

from tools import prepare_afa_v5_candidate as archive

ROOT = Path(__file__).resolve().parents[1]
MODULES = ('engine', 'special', 'routine', 'app_bridge', 'release_catalog',
           'member_afa', 'member_dryness', 'postwash_catalog', 'member_result', 'member_afa_public',
           'member_product_facts', 'member_review_questions', 'member_review_questions_v5',
           'member_focused_questions', 'member_weekly_moisture', 'evidence_pipeline', 'products',
           'historical_auth12_replay', 'historical_auth18_replay')
FILES = tuple('skin_engine/kb_preview/' + name + '.py' for name in MODULES) + (
    'skin_engine/kb_preview/rules_v062.json', 'skin_engine/kb_preview/v07_patch.json',
    'skin_engine/kb_preview/app_policy.json', 'skin_engine/config/app_kb_runtime.json',
    'skin_engine/kb_preview/app_policy_v060.json',
    'skin_engine/config/member_dryness_episode.json', 'skin_engine/config/cleanser_formulation_review.json',
    'skin_engine/config/member_focused_questions.json', 'skin_engine/config/member_weekly_moisture.json',
    'skin_engine/config/afa_v5_state_plans.json', 'skin_engine/kb_preview/ingredient_features_v3.json',
    'KB/Poppy_KB_v0.6.2/MANIFEST.json', 'KB/Poppy_KB_v0.6.2/Poppy_KB_seed_v0.6.2.json',
    'KB/Poppy_KB_v0.6.2/postwash_reference.py', 'KB/Poppy_KB_v0.6.2/B-I01-removal-v1.json',
    'skin_engine/config/afa_v5.json',
)


def prepare(base, expected_hash, output):
    # Validate the source and executable rules before producing an artifact.
    from skin_engine.kb_preview.engine import PreviewEngine
    PreviewEngine()
    return archive.prepare(Path(base), expected_hash, Path(output), files=FILES)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--expected-base-sha256', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    prepare(args.base, args.expected_base_sha256, args.output)
