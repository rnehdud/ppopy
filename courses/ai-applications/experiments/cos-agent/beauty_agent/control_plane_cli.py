"""Thin CLI wrapper over ControlPlaneV3 (pure I/O and formatting only)."""

from __future__ import annotations

import argparse
from pathlib import Path
import uuid

from .control_plane import ControlPlaneV3
from .v3_contracts import ChoiceSelectionV3, RuntimeTurnRequestV3

DEMO_ANSWERS = {
    "method.friction": "strong",
    "method.drying": "rubbing_strongly",
}


def _choose_interactive(choices: list) -> tuple[str, str]:
    while True:
        for idx, item in enumerate(choices, start=1):
            print(f"  {idx}. {item.label}")
        raw = input("> ").strip()
        if raw.isascii() and raw.isdecimal() and 1 <= int(raw) <= len(choices):
            chosen = choices[int(raw) - 1]
            return chosen.id, chosen.label
        print("목록에서 번호를 골라 주세요.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ppopy v3 Control Plane Thin CLI")
    parser.add_argument("--fixture", type=Path, default=None, help="Synthetic routine JSON fixture")
    parser.add_argument("--demo", action="store_true", help="Non-interactive demo playback")
    parser.add_argument(
        "--one-turn-solution",
        action="store_true",
        help="Auto-complete synthetic AFA v5 turns silently and print only the RAG+SLM Solution turn",
    )
    parser.add_argument("--slm-base-url", type=str, default=None, help="OpenAI-compatible SLM base URL")
    parser.add_argument("--slm-model", type=str, default="qwen3-4b-instruct", help="SLM model name")
    parser.add_argument("--api-key", type=str, default=None, help="Optional Bearer API key")
    parser.add_argument("--modal", action="store_true", help="RAG and SLM on the authenticated Modal T4 worker")
    parser.add_argument("--modal-app", default="ppopy-rag-slm", help="Deployed Modal app name")
    parser.add_argument("--modal-environment", default=None, help="Optional Modal environment name")
    parser.add_argument(
        "--local-catalog",
        type=Path,
        default=None,
        help="Optional local CSV/JSON/JSONL catalog export path",
    )
    args = parser.parse_args(argv)

    if args.modal and args.slm_base_url:
        parser.error("--modal and --slm-base-url are mutually exclusive")
    if args.modal:
        hub = ControlPlaneV3.with_modal_inference(
            app_name=args.modal_app,
            environment_name=args.modal_environment,
            fixture_path=args.fixture,
            local_catalog_path=args.local_catalog,
        )
    elif args.slm_base_url:
        hub = ControlPlaneV3.with_openai_compat_slm(
            base_url=args.slm_base_url,
            model=args.slm_model,
            api_key=args.api_key,
            fixture_path=args.fixture,
            local_catalog_path=args.local_catalog,
        )
    else:
        hub = ControlPlaneV3(fixture_path=args.fixture, local_catalog_path=args.local_catalog)

    request_id = f"cli-{uuid.uuid4().hex[:8]}"
    print(f"Ppopy v3 Control Plane · session={request_id}")

    response = hub.handle_turn_sync(RuntimeTurnRequestV3(request_id=request_id))
    while response.status == "awaiting_user":
        question = response.questions[0]
        if not args.one_turn_solution:
            print(f"\n[Turn {question.turn_index}] {question.text}")
        if args.demo or args.one_turn_solution:
            field_id = question.id.split("|")[-1]
            choice_ids = {c.id for c in question.choices if c.id != "stop"}
            chosen_id = DEMO_ANSWERS.get(
                field_id,
                "ordinary" if "ordinary" in choice_ids else "unknown",
            )
            chosen_label = next(c.label for c in question.choices if c.id == chosen_id)
            if not args.one_turn_solution:
                print(f"  -> {chosen_label} ({chosen_id})")
            q_id = question.id
        else:
            chosen_id, _ = _choose_interactive(question.choices)
            q_id = "afa.stop" if chosen_id == "stop" else question.id

        response = hub.handle_turn_sync(
            RuntimeTurnRequestV3(
                request_id=request_id,
                choice_selection=ChoiceSelectionV3(
                    turn_index=question.turn_index,
                    question_id=q_id,
                    choice_id=chosen_id,
                ),
            )
        )

    print(f"\n=== 최종 상태: {response.status} ===")
    if response.hold_reason:
        print(f"보류 사유: {response.hold_reason}")
    print(response.message)
    if response.evidence_refs:
        print(f"인용 근거: {', '.join(response.evidence_refs)}")
    if response.trace is not None:
        print(
            f"Trace: slm_mode={response.trace.slm_mode}, "
            f"fallback={response.trace.slm_fallback_used}, "
            f"rag_refs={len(response.trace.rag_chunk_refs)}, "
            f"guardrail_flags={response.trace.guardrail_flags}, "
            f"latency_ms={response.trace.latency_ms}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
