"""Ppopy v3 Control Plane Hub integrating PR #42 AFA v5 + RAG + SLM + Hard Guardrail.

Orchestrates a single-turn Pause/Resume state machine keyed by `request_id`:
- Stage 0: Choice Fast Path (0ms, bypasses NLU/RAG/SLM)
- Stage 1: Whole-routine AFA v5 (`tools.afa_preview` / `skin_engine.dev_afa`)
- Stage 2 (Stop -> SOLUTION_MODE only): Local Reference Vector RAG (`beauty_agent.rag`)
- Stage 3 (Stop): OpenAI-Compatible SLM (`beauty_agent.slm`) with 15s Timeout Fallback
- Stage 4 (Stop): Deterministic Hard Safety Guardrail (`beauty_agent.guardrail`)

Strictly preserves:
- SLM-KB decoupling (`SLMRequest` carries only `confirmed_observations`,
  `product_evidence`, `rag_chunks`, and optional regional `weather_context`; never `kb_judgments`)
- `mode="development_preview"`, `production_enabled=False`,
  `requires_approval=True`, `saved=False`
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
import sys
from time import perf_counter
from typing import Any, Protocol

from .weather import DEFAULT_WEATHER_PROVIDER, WeatherRegion
from .contracts import ObservationSlot
from .guardrail.hard_guardrail import HardSafetyGuardrail
from .local_catalog import LocalCatalogOverlay
from .modal_inference import ModalInferenceClient, RAGUnavailable
from .rag.backends import HashFallback, NoOpReranker
from .rag.corpus import load_corpus_entries
from .rag.handoff import prepare_rag_input
from .rag.retriever import TwoStageReferenceRetriever
from .slm.openai_compat_client import OpenAICompatSLMClient
from .slm.rule_fallback import RuleBaselineFallback
from .v3_contracts import (
    AFAStepDecision,
    Layer2Selection,
    QuestionChoiceV3,
    RuntimeQuestionV3,
    RuntimeTurnRequestV3,
    RuntimeTurnResponseV3,
    SLMMode,
    SLMRequest,
    SLMResponse,
    SolutionGenerator,
    TurnTrace,
)

COS_AGENT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[5]
DEFAULT_CORPUS_DIR = COS_AGENT_ROOT / "data" / "rag" / "corpus"
DEFAULT_LAYER2_CORPUS_DIR = COS_AGENT_ROOT / "data" / "rag" / "layer2" / "corpus"


def _ensure_repo_root_on_path() -> None:
    root_str = str(REPO_ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)


def _import_afa_v5():
    _ensure_repo_root_on_path()
    from tools.afa_preview import FIXTURE, assess, edit, start

    return FIXTURE, start, assess, edit


class _FallbackOnlyGenerator:
    """Offline deterministic generator when no live SLM endpoint is configured."""

    def __init__(self, fallback: RuleBaselineFallback | None = None) -> None:
        self._fallback = fallback if fallback is not None else RuleBaselineFallback()

    async def generate(self, request: SLMRequest) -> SLMResponse:
        return self._fallback.build(request, reason="network_error")


def build_default_offline_retriever(
    corpus_dir: Path | None = None,
    *,
    additional_corpus_dirs: Sequence[Path] | None = None,
    include_layer2: bool = True,
    threshold: float = 0.0,
) -> TwoStageReferenceRetriever:
    """Build a deterministic CPU-only ReferenceRetriever over Tier 1 (+ Tier 2) corpora."""
    target = corpus_dir if corpus_dir is not None else DEFAULT_CORPUS_DIR
    if additional_corpus_dirs is not None:
        extra = tuple(additional_corpus_dirs)
    elif include_layer2 and corpus_dir is None and DEFAULT_LAYER2_CORPUS_DIR.is_dir():
        extra = (DEFAULT_LAYER2_CORPUS_DIR,)
    else:
        extra = ()
    entries = load_corpus_entries(target, additional_corpus_dirs=extra)
    return TwoStageReferenceRetriever(
        entries,
        HashFallback(),
        NoOpReranker(),
        threshold=threshold,
    )


@dataclass
class _ControlPlaneSession:
    request_id: str
    fixture_path: Path
    bridge: Any
    doc: dict[str, Any]
    turn_index: int = 0
    last_question_id: str | None = None
    last_choices: dict[str, str] = field(default_factory=dict)
    last_controls: list[dict[str, Any]] = field(default_factory=list)
    last_afa_result: dict[str, Any] | None = None
    weather_region: WeatherRegion | None = None
    last_solution_message: str | None = None
    last_solution_status: str | None = None
    last_response_status: str | None = None
    last_solution_evidence_refs: list[str] = field(default_factory=list)
    source_question: str | None = None
    source_scope: list[Layer2Selection] = field(default_factory=list)
    user_context: dict[str, Any] | None = None
    ios_projection: dict[str, Any] | None = None
    ios_pending_answers: dict[str, str] = field(default_factory=dict)
    context_as_of: str = field(default_factory=lambda:datetime.now(timezone.utc).isoformat())


class ControlPlaneV3:
    """Deterministic 1-turn Pause/Resume Control Plane Hub for Ppopy v3."""

    def __init__(
        self,
        *,
        fixture_path: Path | None = None,
        retriever: TwoStageReferenceRetriever | None = None,
        slm_client: SolutionGenerator | None = None,
        daily_slm_client: Any | None = None,
        guardrail: HardSafetyGuardrail | None = None,
        local_catalog_path: Path | None = None,
        local_catalog: LocalCatalogOverlay | None = None,
        top_k: int = 5,
        enable_default_offline_rag: bool = True,
        weather_provider=DEFAULT_WEATHER_PROVIDER,
        remote_rag: ModalInferenceClient | None = None,
    ) -> None:
        default_fixture, self._afa_start, self._afa_assess, self._afa_edit = _import_afa_v5()
        self.fixture_path = Path(fixture_path) if fixture_path is not None else Path(default_fixture)
        if remote_rag is not None and retriever is not None:
            raise ValueError("Select either remote Modal RAG or a local retriever")
        self.remote_rag = remote_rag
        if remote_rag is not None:
            self.retriever = None
        elif retriever is not None:
            self.retriever: TwoStageReferenceRetriever | None = retriever
        elif enable_default_offline_rag and DEFAULT_CORPUS_DIR.is_dir():
            self.retriever = build_default_offline_retriever()
        else:
            self.retriever = None
        self.slm_client: SolutionGenerator = (
            slm_client if slm_client is not None else _FallbackOnlyGenerator()
        )
        self.daily_slm_client = daily_slm_client
        self.guardrail = guardrail if guardrail is not None else HardSafetyGuardrail()
        self.weather_provider = weather_provider
        if local_catalog is not None:
            self.local_catalog: LocalCatalogOverlay | None = local_catalog
        elif local_catalog_path is not None:
            self.local_catalog = LocalCatalogOverlay.from_file(local_catalog_path)
        else:
            self.local_catalog = None
        self.top_k = top_k
        self._sessions: dict[str, _ControlPlaneSession] = {}

    @classmethod
    def with_modal_inference(
        cls,
        *,
        client: ModalInferenceClient | None = None,
        app_name: str = "ppopy-rag-slm",
        environment_name: str | None = None,
        fixture_path: Path | None = None,
        local_catalog_path: Path | None = None,
        top_k: int = 5,
    ) -> ControlPlaneV3:
        remote = client if client is not None else ModalInferenceClient(
            app_name=app_name, environment_name=environment_name
        )
        return cls(
            fixture_path=fixture_path,
            local_catalog_path=local_catalog_path,
            slm_client=remote,
            remote_rag=remote,
            top_k=top_k,
        )

    @classmethod
    def with_openai_compat_slm(
        cls,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        daily_base_url: str | None = None,
        daily_model: str = 'ppopy-qwen35-9b-base',
        daily_api_key: str | None = None,
        max_tokens: int = 512,
        fixture_path: Path | None = None,
        retriever: TwoStageReferenceRetriever | None = None,
        local_catalog_path: Path | None = None,
        local_catalog: LocalCatalogOverlay | None = None,
        top_k: int = 5,
    ) -> ControlPlaneV3:
        """Convenience factory wired to an OpenAI-Compatible vLLM/Ollama/Modal SLM server."""
        client = OpenAICompatSLMClient(base_url=base_url, model=model, api_key=api_key,
                                       max_tokens=max_tokens)
        daily = OpenAICompatSLMClient(base_url=daily_base_url or base_url, model=daily_model,
            api_key=daily_api_key if daily_api_key is not None else api_key,max_tokens=max_tokens,
            daily_mode=True)
        return cls(
            fixture_path=fixture_path,
            retriever=retriever,
            slm_client=client,
            daily_slm_client=daily,
            local_catalog_path=local_catalog_path,
            local_catalog=local_catalog,
            top_k=top_k,
        )

    def get_session_snapshot(self, request_id: str) -> dict[str, Any] | None:
        session = self._sessions.get(request_id)
        if session is None:
            return None
        return {
            "request_id": session.request_id,
            "turn_index": session.turn_index,
            "last_question_id": session.last_question_id,
            "afa_review": deepcopy(session.doc.get("afa_review", {})),
            "last_afa_result": deepcopy(session.last_afa_result),
        }

    def _get_or_create_session(self, request_id: str) -> _ControlPlaneSession:
        existing = self._sessions.get(request_id)
        if existing is not None:
            return existing
        bridge, doc = self._afa_start(self.fixture_path)
        session = _ControlPlaneSession(
            request_id=request_id,
            fixture_path=self.fixture_path,
            bridge=bridge,
            doc=doc,
        )
        self._sessions[request_id] = session
        return session

    def _apply_choice_fast_path(
        self,
        session: _ControlPlaneSession,
        question_id: str,
        choice_id: str,
        *,
        ios_replay: bool = False,
    ) -> None:
        if question_id == "afa.stop" and choice_id == "stop":
            session.doc = self._afa_edit(session.bridge, session.doc, "afa.stop", "stop")
            return
        if question_id == "afa.resume" and choice_id == "resume":
            session.doc = self._afa_edit(session.bridge, session.doc, "afa.resume", "resume")
            return

        allowed_choices: dict[str, str] | None = None
        if session.last_question_id == question_id:
            allowed_choices = session.last_choices
        else:
            for ctrl in session.last_controls:
                if ctrl.get("path") == question_id:
                    allowed_choices = ctrl.get("labels") or {}
                    break

        if allowed_choices is None:
            raise ValueError(f"Unknown or inactive question_id for choice_selection: {question_id!r}")
        if choice_id not in allowed_choices:
            raise ValueError(
                f"Invalid choice_id {choice_id!r} for question_id {question_id!r}; "
                f"allowed={sorted(allowed_choices)}"
            )

        session.doc = self._afa_edit(session.bridge, session.doc, question_id, choice_id)
        session.ios_pending_answers.pop(question_id, None)
        if session.ios_projection is not None and not ios_replay:
            # Subsequent /v3/turns answers must not leave the initial iOS projection stale.
            field_id = question_id.split('|')[-1]
            state = {'unknown':'unknown','skipped':'unknown','skip':'unknown',
                     'declined':'declined','conflicting':'conflicting',
                     'not_applicable':'not_applicable'}.get(choice_id, 'known')
            slot = ObservationSlot(
                variable_id=field_id,state=state,value=choice_id,source='user_report',
                confirmed_by_user=state == 'known')
            self._record_ios_followup(session, question_id, slot)

    @staticmethod
    def _record_ios_followup(session, fact_id: str, slot: ObservationSlot) -> None:
        """Latest explicit confirmation replaces that fact, never other product scopes.

        /v3/turns carries no observation timestamp/reference. Do not transplant the
        old report's provenance or pretend context_as_of is the new observation time.
        Automatic iOS replay does not call this: it retains the original report intact.
        """
        session.ios_projection['confirmed_observations'][fact_id] = slot
        session.ios_pending_answers.pop(fact_id, None)
        reports = session.user_context['current_reports']
        reports[:] = [r for r in reports if r.get('fact_id') != fact_id]
        reports.append({'fact_id':fact_id, 'field':slot.variable_id,
            'scope':fact_id.split('|')[0] if '|' in fact_id else None,
            'state':slot.state, 'value':deepcopy(slot.value), 'source':slot.source,
            'reused':False, 'recorded_at':None})

    @staticmethod
    def _validate_structured_observations(
        observations: dict[str, ObservationSlot],
    ) -> dict[str, ObservationSlot]:
        validated_observations = {}
        for key, slot in observations.items():
            validated = ObservationSlot.model_validate(slot)
            if key != validated.variable_id or not validated.confirmed_by_user or key.startswith("product."):
                raise ValueError(f"Invalid confirmed user observation slot: {key!r}")
            validated_observations[key] = validated
        return validated_observations

    def _apply_structured_observations(
        self, session: _ControlPlaneSession, observations: dict[str, ObservationSlot],
    ) -> None:
        validated = self._validate_structured_observations(observations)
        session.doc.setdefault("app_observations", {}).update(
            {key: slot.value for key, slot in validated.items() if slot.state == "known"}
        )
        if session.ios_projection is not None:
            for key, slot in validated.items():
                self._record_ios_followup(session, key, slot)

    @staticmethod
    def _extract_confirmed_observations(
        session: _ControlPlaneSession, *, preserve_scope: bool = False,
    ) -> dict[str, ObservationSlot]:
        confirmed: dict[str, ObservationSlot] = {}
        if preserve_scope:
            context = session.doc.get("context", {})
            for key, value in context.items():
                field_id = f"context.{key}"
                state = {None: "unknown", "unknown": "unknown", "skipped": "declined",
                         "conflicting": "conflicting"}.get(value, "known")
                confirmed[field_id] = ObservationSlot(
                    variable_id=field_id, state=state,
                    value=value if state == "known" else None,
                    source="synthetic_fixture" if not session.doc.get("preview_catalog") else "user_report",
                    confirmed_by_user=state in ("known", "declined"),
                )
        history = session.doc.get("afa_review", {}).get("history", [])
        for raw_key, raw_val in history:
            if not isinstance(raw_key, str) or raw_key.startswith("afa."):
                continue
            field_id = raw_key if preserve_scope else raw_key.split("|")[-1]
            if not field_id or field_id.startswith("product."):
                continue
            if raw_val == "unknown":
                slot = ObservationSlot(
                    variable_id=field_id,
                    state="unknown",
                    value=None,
                    source="user_report",
                    confirmed_by_user=True,
                )
            elif raw_val in ("skip", "declined"):
                slot = ObservationSlot(
                    variable_id=field_id,
                    state="declined",
                    value=None,
                    source="user_report",
                    confirmed_by_user=True,
                )
            else:
                slot = ObservationSlot(
                    variable_id=field_id,
                    state="known",
                    value=raw_val,
                    source="user_report",
                    confirmed_by_user=True,
                )
            confirmed[field_id] = slot

        for key, val in session.doc.get("app_observations", {}).items():
            if isinstance(key, str) and key and not key.startswith("product.") and key not in confirmed:
                confirmed[key] = ObservationSlot(
                    variable_id=key,
                    state="known",
                    value=val,
                    source="user_report",
                    confirmed_by_user=True,
                )
        return confirmed

    def _extract_product_evidence(self, session: _ControlPlaneSession) -> tuple[list[dict[str, Any]], list[str]]:
        evidence: list[dict[str, Any]] = []
        allowed_refs: list[str] = []
        catalog = getattr(session.bridge.engine, "catalog", {})
        versions = session.doc.get("product_versions", {})
        for product_id, meta in catalog.items():
            version = str(versions.get(product_id, meta.get("version", "unknown")))
            ref = f"catalog:{product_id}@{version}"
            status = "verified" if meta.get("verified") is True else "unverified"
            roles = meta.get("roles")
            role_val = roles[0] if isinstance(roles, list) and roles else meta.get("role", "unknown")
            fallback_record = {
                "product_id": str(product_id),
                "version": version,
                "name": str(meta.get("name", product_id)),
                "role": str(role_val),
                "status": status,
                "evidence_ref": ref,
            }
            # Only the versioned usable catalog may provide non-clinical label facts.
            if (meta.get("kind") == "public_catalog_record"
                    and meta.get("formula_status") == "usable" and version == meta.get("version")):
                fallback_record.update({
                    "brand": meta.get("brand"), "display_category": meta.get("display_category"),
                    "formula_status": "usable", "verification_scope": "nonclinical_catalog_fields",
                    "confirmed_facts": {
                        key: value for key, value in meta.get("facts", {}).items()
                        if key in {"product.fragrance", "product.alcohol", "product.surfactant_class",
                                   "product.rinse_required", "product.format"}
                        and isinstance(value, dict) and value.get("state") == "known"
                        and value.get("reference") and value.get("derivation", {}).get("validator_passed") is True
                    },
                    "status": "verified",
                })
                status = "verified"
            if self.local_catalog is not None:
                merged, allowed_ref = self.local_catalog.enrich_product_evidence(
                    str(product_id),
                    fallback_record,
                )
            else:
                merged = fallback_record
                allowed_ref = ref if status == "verified" else None
            evidence.append(merged)
            if allowed_ref is not None:
                allowed_refs.append(allowed_ref)
        return evidence, allowed_refs

    @staticmethod
    def _determine_stop_mode(
        afa_result: dict[str, Any], *, proactive_maintain: bool = False,
    ) -> tuple[SLMMode, str | None]:
        judgment_status = str(afa_result.get("judgment", {}).get("status", "")).upper()
        decisions = afa_result.get("decisions") or []
        withheld = afa_result.get("withheld") or []
        stop_trigger = str(afa_result.get("stop_trigger") or "")

        safety = judgment_status in {"SAFETY_HOLD", "STOP_HOLD"} or stop_trigger == "GLOBAL_SAFETY_STOP"
        if not safety and proactive_maintain:
            return "solution", None
        if not decisions or judgment_status in {"HOLD", "SAFETY_HOLD", "STOP_HOLD"} or safety:
            reason = (
                " / ".join(str(item) for item in withheld)
                if withheld
                else f"확인된 근거가 충분하지 않아 개별 권고를 보류합니다 ({stop_trigger or judgment_status or 'HOLD'})."
            )
            return "hold", reason
        return "solution", None

    async def handle_turn(self, request: RuntimeTurnRequestV3) -> RuntimeTurnResponseV3:
        """Resume AFA and consume still-pending iOS facts at each active question.

        Reuse works both on the first bridge request and after a manual follow-up.
        Only current user reports matching an actual active choice are eligible.
        """
        response = await self._handle_single_turn(request)
        session = self._sessions[request.request_id]
        for _ in range(len(session.ios_pending_answers)):
            if response.status != 'awaiting_user':
                break
            question = response.questions[0]
            value = session.ios_pending_answers.get(question.id)
            if value not in {c.id for c in question.choices if c.id != 'stop'}:
                break
            response = await self._handle_single_turn(RuntimeTurnRequestV3(
                request_id=request.request_id, choice_selection={
                    'turn_index':question.turn_index, 'question_id':question.id, 'choice_id':value}),
                ios_replay=True)
        return response

    async def _handle_single_turn(
        self, request: RuntimeTurnRequestV3, *, ios_replay: bool = False,
    ) -> RuntimeTurnResponseV3:
        """Execute one non-blocking Control Plane turn and return a v3 response."""
        turn_start = perf_counter()
        latency_ms: dict[str, float] = {}
        session = self._get_or_create_session(request.request_id)

        if request.weather_region is not None:
            session.weather_region = request.weather_region

        # Stage 0: Input Routing (0ms Choice Fast Path vs structured observations)
        nlu_skipped = False
        if request.choice_selection is not None:
            self._apply_choice_fast_path(
                session,
                request.choice_selection.question_id,
                request.choice_selection.choice_id,
                ios_replay=ios_replay,
            )
            nlu_skipped = True
        elif request.observations:
            self._apply_structured_observations(session, request.observations)

        if request.source_question is not None:
            session.source_question = request.source_question
            session.source_scope = list(request.source_scope)

        # Stage 1: Whole-Routine AFA v5 Assessment
        afa_start = perf_counter()
        afa_result, controls = self._afa_assess(session.bridge, session.doc)
        latency_ms["afa_ms"] = round((perf_counter() - afa_start) * 1000.0, 3)

        session.turn_index += 1
        session.last_controls = list(controls)
        session.last_afa_result = deepcopy(afa_result)

        question = afa_result.get("question")
        if question is not None:
            session.last_response_status = 'awaiting_user'
            # Question turn: 0ms Quick Reply Fast Path (NO RAG, NO SLM)
            q_id = str(question["id"])
            scope_label = question.get("scope_label")
            q_text = f"{scope_label} · {question['text']}" if scope_label else str(question["text"])
            raw_choices = dict(question.get("choices") or {})
            session.last_question_id = q_id
            session.last_choices = raw_choices

            choices = [
                QuestionChoiceV3(id=str(cid), label=str(label))
                for cid, label in raw_choices.items()
            ]
            # Expose non-blocking early-stop choice matching PR #42 controls
            choices.append(QuestionChoiceV3(id="stop", label="현재 답으로 점검 마치기 (afa.stop)"))

            latency_ms["total_ms"] = round((perf_counter() - turn_start) * 1000.0, 3)
            trace = TurnTrace(
                request_id=request.request_id,
                turn_index=session.turn_index,
                nlu_skipped_fast_path=nlu_skipped,
                afa_decision=AFAStepDecision(
                    action="acquire",
                    target_feature=q_id,
                    policy_source="myopic_voi",
                ),
                rag_chunk_refs=[],
                slm_mode=None,
                slm_fallback_used=False,
                guardrail_flags=[],
                latency_ms=latency_ms,
            )
            return RuntimeTurnResponseV3(
                request_id=request.request_id,
                status="awaiting_user",
                message="",
                questions=[
                    RuntimeQuestionV3(
                        id=q_id,
                        text=q_text,
                        turn_index=session.turn_index,
                        choices=choices,
                    )
                ],
                requires_approval=True,
                saved=False,
                trace=trace,
            )

        # A previous completed result is not approval authority during model I/O.
        session.last_response_status = 'processing'
        response = await self._finish_turn(session, afa_result, nlu_skipped, turn_start, latency_ms)
        session.last_response_status = response.status
        return response

    def prepare_daily_session(self, request_id: str):
        """Read a completed confirmed routine without modifying its session."""
        session = self._sessions.get(request_id)
        if (session is None or session.last_afa_result is None
                or session.last_afa_result.get("question") is not None):
            raise ValueError("Complete a routine check before requesting a daily preview")
        return replace(
            session, doc=deepcopy(session.doc), last_afa_result=deepcopy(session.last_afa_result),
            last_choices=dict(session.last_choices), last_controls=deepcopy(session.last_controls),
            last_solution_message=deepcopy(session.last_solution_message),
            last_solution_status=deepcopy(session.last_solution_status),
            last_solution_evidence_refs=deepcopy(session.last_solution_evidence_refs),
        )

    def daily_must_hold(self, session) -> bool:
        from skin_engine.kb_preview.member_afa import _environment

        result = session.last_afa_result
        if (result.get("stop_trigger") == "GLOBAL_SAFETY_STOP"
                or result.get("judgment", {}).get("status") in {"SAFETY_HOLD", "STOP_HOLD"}):
            return True
        env = _environment(session.bridge, session.doc)
        if env["exceptions"] or env["blocked"] or session.doc.get("afa_review", {}).get("memory", {}).get("risks"):
            return True
        observations = self._extract_confirmed_observations(session, preserve_scope=True)
        for key, slot in observations.items():
            if ((key == "context.discomfort" and slot.value == "current")
                    or key.endswith("|context.product_discomfort") and slot.value == "exception"
                    or key.endswith("|moisturizing.comfort") and slot.value in {"persistent_pain", "persistent_stinging"}
                    or key == "person.clinician_plan" and slot.value == "yes"
                    or key == "safety" and slot.value in {"persistent", "worsening", "individual"}):
                return True
        guards = [slot for key, slot in observations.items() if key.endswith("|context.product_discomfort")]
        expected = {uid for uid in env["plan_uses"]}
        guarded_scopes = {key.split("|")[0] for key in observations if key.endswith("|context.product_discomfort")}
        if (not guards or guarded_scopes != expected
                or any(slot.state != "known" or slot.value != "ordinary" for slot in guards)):
            return True
        if session.doc.get("preview_catalog") and observations.get("preview.skin_state", ObservationSlot(
            variable_id="preview.skin_state")).state != "known":
            return True
        return False

    async def generate_daily(self, session, observations):
        held = self.daily_must_hold(session)
        result = deepcopy(session.last_afa_result)
        if held:
            result.update(judgment={"status": "SAFETY_HOLD"}, decisions=[],
                          stop_trigger="GLOBAL_SAFETY_STOP")
        return await self._finish_turn(
            session, result, True, perf_counter(), {}, proactive_maintain=not held,
            external_observations=observations,
        )

    async def handle_ios_bridge_turn(self, request_id, payload, *, catalog=None):
        """Replay supplied facts through actual AFA controls; never accept caller judgments."""
        from .ios_bridge import adapt_ios_context
        from skin_engine.kb_preview.app_bridge import AppBridge
        from skin_engine.kb_preview.routine import RoutineEngine

        if request_id in self._sessions:
            raise ValueError('iOS bridge request_id already exists')
        mapped = adapt_ios_context(payload, catalog=catalog)
        rows = mapped['user_context']['selected_routine']
        if not rows or len({r.get('row_id') for r in rows}) != len(rows):
            raise ValueError('distinct routine row IDs required')
        products = {}
        for row in rows:
            pid = row['product_id']
            source = (catalog or {}).get(pid, {})
            matched = bool(row.get('product_version') and source.get('version') == row['product_version'])
            products[pid] = deepcopy(source) if matched else {
                'id':pid, 'name':row.get('name') or pid, 'roles':[],
                'version':'unknown', 'facts':{}, 'kind':'unverified_ios_selection'}
        bridge = AppBridge(RoutineEngine(catalog=products))
        doc = bridge.draft([{'product_id':r['product_id']} for r in rows])
        for target, row in zip(doc['rows'], rows):
            if target['id'] != row['row_id']:
                raise ValueError('iOS row IDs must match the v3 routine projection')
            raw_frequency=(row.get('frequency') or {}).get('raw_value')
            frequency='regular' if raw_frequency=='7' else 'occasional' if raw_frequency in ('1','2','3','4','5','6') else 'unknown'
            target.update(schedule=row.get('schedule','unknown'),site=row.get('site','unknown'),frequency=frequency)
        doc = bridge.confirm(doc)
        doc = bridge.edit(doc, {'context.goal': payload.get('goal', 'review')})
        doc['app_observations'] = {}
        doc['product_versions'] = {r['product_id']:r.get('product_version') or 'unknown' for r in rows}
        from .slm.prompt_builder import _kst_date
        doc['afa_review'] = {'version':'member-whole-afa-v12',
                            'day':_kst_date(mapped['user_context']['context_as_of']).isoformat(),
                            'history':[], 'recent_change_concern':False}
        session = _ControlPlaneSession(request_id,self.fixture_path,bridge,doc,
                                       user_context=mapped['user_context'],ios_projection=mapped)
        self._sessions[request_id] = session
        # Apply only explicit current facts that exactly match the active AFA choices.
        # Reused facts remain history; explicit current nonresponses can answer only
        # an identical active option, without promoting them to known observations.
        session.ios_pending_answers = {
            r['fact_id']:r['value'] for r in mapped['user_context']['current_reports']
            if r.get('source') == 'user_report' and isinstance(r.get('value'), str)
            and (r.get('state') == 'known' or
                 r.get('value') in ('unknown','skipped','declined','conflicting'))}
        return await self.handle_turn(RuntimeTurnRequestV3(request_id=request_id))

    def _session_user_context(self, session):
        from .ios_bridge import strip_decisions
        from .slm.prompt_builder import enrich_user_context_with_days_ago

        context = session.user_context or session.doc.get('user_context')
        if context is None and session.doc.get('context_as_of'):
            context = {key: session.doc[key] for key in ('context_as_of', 'previous_reports')
                       if key in session.doc}
        labels={c['path']:dict(c.get('labels') or {}) for c in session.last_controls if c.get('path')}
        if not isinstance(context, dict):
            observations=self._extract_confirmed_observations(session,preserve_scope=True)
            catalog=getattr(session.bridge.engine,'catalog',{})
            context={
                'schema_version':'authenticated-user-context-v3',
                'context_as_of':session.context_as_of, 'data_kind':'synthetic_test',
                'selected_routine':[{**row,'row_id':row['id'],
                    'product_version':session.doc.get('product_versions',{}).get(row['product_id'],
                        catalog.get(row['product_id'],{}).get('version','unknown'))}
                    for row in session.doc.get('rows',[])],
                'current_reports':[{'fact_id':key,'field':key.rsplit('|',1)[-1],
                    'state':slot.state,'value':slot.value,'source':slot.source,
                    'recorded_at':None} for key,slot in observations.items()
                    if not (key.rsplit('|', 1)[-1].startswith('context.')
                            and slot.value is None and not slot.confirmed_by_user
                            and session.doc.get('context', {}).get(key.split('.')[-1]) is None
                            and slot.state not in ('declined', 'skipped'))],
                'previous_reports':[],
            }
        result=enrich_user_context_with_days_ago(strip_decisions(context))[0]
        result['_report_labels']=labels
        return result

    async def _finish_turn(
        self, session, afa_result, nlu_skipped, turn_start, latency_ms, *,
        proactive_maintain=False, external_observations=None,
    ):
        # Stage 2: Stop Turn -> SLM-KB Decoupled Handoff
        session.last_question_id = None
        session.last_choices = {}
        slm_mode, hold_reason = self._determine_stop_mode(afa_result, proactive_maintain=proactive_maintain)
        confirmed_observations = self._extract_confirmed_observations(
            session, preserve_scope=True)
        confirmed_observations.update(external_observations or {})
        product_evidence, allowed_refs = self._extract_product_evidence(session)
        if session.ios_projection is not None:
            confirmed_observations = {**session.ios_projection['confirmed_observations'],
                                      **(external_observations or {})}
            # Apply the same server-owned nonclinical catalog policy as normal turns.
            # A caller's identity/version alone never creates facts or citations.
            server_products={(p['product_id'],p['version']):p for p in product_evidence}
            server_refs=set(allowed_refs)
            product_evidence=[]
            allowed_refs=[]
            for item in session.ios_projection['product_evidence']:
                server=server_products.get((item['product_id'],item['version']))
                if server and server.get('status') == 'verified':
                    product_evidence.append({**item,**server,
                        **{key:item.get(key) for key in ('row_id','schedule','site','frequency')}})
                    ref=server.get('evidence_ref')
                    if ref in server_refs and ref not in allowed_refs: allowed_refs.append(ref)
                else:
                    product_evidence.append(item)

        weather_context = None
        if slm_mode == "solution" and session.weather_region is not None:
            weather_start = perf_counter()
            weather_context = await self.weather_provider.get_context(session.weather_region)
            latency_ms["weather_ms"] = round((perf_counter() - weather_start) * 1000.0, 3)

        slm_request = SLMRequest(
            weather_context=weather_context,
            mode=slm_mode,
            confirmed_observations=confirmed_observations,
            product_evidence=product_evidence,
            rag_chunks=[],
            allowed_evidence_refs=allowed_refs,
            distractor_refs=[],
            user_context=self._session_user_context(session),
        )

        # Stage 2b: Local Reference Vector RAG (SOLUTION_MODE ONLY; Tier 1 + Tier 2)
        rag_chunk_refs: list[str] = []
        rag_failure: str | None = None
        if slm_mode == "solution" and self.remote_rag is not None:
            rag_start = perf_counter()
            try:
                prepared = await self.remote_rag.prepare(slm_request, top_k=self.top_k)
                if prepared.request is None:
                    rag_failure = "invalid_response"
                else:
                    slm_request = prepared.request
                    rag_chunk_refs = [c.evidence_ref for c in prepared.retrieval.chunks]
            except RAGUnavailable as error:
                rag_failure = str(error)
            latency_ms["rag_ms"] = round((perf_counter() - rag_start) * 1000.0, 3)
        elif slm_mode == "solution" and self.retriever is not None:
            rag_start = perf_counter()
            prepared = prepare_rag_input(
                slm_request,
                self.retriever,
                source_question=session.source_question,
                source_scope=session.source_scope,
                top_k=self.top_k,
            )
            latency_ms["rag_ms"] = round((perf_counter() - rag_start) * 1000.0, 3)
            rag_chunk_refs = [chunk.evidence_ref for chunk in prepared.retrieval.chunks]
            if prepared.source_miss:
                # Selected Tier 2 source supplied no usable evidence: skip the SLM call.
                latency_ms["total_ms"] = round((perf_counter() - turn_start) * 1000.0, 3)
                miss_reason = "선택한 Tier 2 문헌 범위에서 질문에 해당하는 확인 가능한 근거를 찾지 못했습니다."
                trace = TurnTrace(
                    request_id=session.request_id,
                    turn_index=session.turn_index,
                    nlu_skipped_fast_path=nlu_skipped,
                    afa_decision=AFAStepDecision(
                        action="stop",
                        stop_reason="insufficient",
                        policy_source="myopic_voi",
                    ),
                    rag_chunk_refs=[],
                    slm_mode=None,
                    slm_fallback_used=False,
                    guardrail_flags=["tier2_source_miss"],
                    latency_ms=latency_ms,
                )
                return RuntimeTurnResponseV3(
                    request_id=session.request_id,
                    status="held",
                    message=(
                        "### 개별 권고 보류 안내\n"
                        "요청하신 문헌·판본 범위에서 질문에 직접 답할 수 있는 근거를 찾지 못해 안내를 보류해요.\n\n"
                        "### 필요한 다음 단계\n"
                        "문헌 출처·관할·판본·기준일 정보를 확인한 뒤 다시 요청해 주세요."
                    ),
                    questions=[],
                    hold_reason=miss_reason,
                    evidence_refs=[],
                    requires_approval=True,
                    saved=False,
                    trace=trace,
                )
            slm_request = prepared.request  # type: ignore[assignment]

        # Stage 3: OpenAI-Compat SLM Generation (with 15s Timeout Fallback)
        slm_start = perf_counter()
        if rag_failure is not None:
            # Never silently switch to local HashFallback or invoke the SLM
            # with missing/stale remote evidence after a retrieval failure.
            raw_response = RuleBaselineFallback().build(slm_request, reason=rag_failure)
        else:
            active_slm_client = self.slm_client
            if external_observations is not None:
                active_slm_client = self.daily_slm_client or self.slm_client
            raw_response = await active_slm_client.generate(slm_request)
        latency_ms["slm_ms"] = round((perf_counter() - slm_start) * 1000.0, 3)

        # Stage 4: Hard Safety Guardrail
        guard_start = perf_counter()
        guard_result = self.guardrail.validate(slm_request, raw_response)
        latency_ms["guardrail_ms"] = round((perf_counter() - guard_start) * 1000.0, 3)
        final_response = guard_result.safe_response

        latency_ms["total_ms"] = round((perf_counter() - turn_start) * 1000.0, 3)
        stop_reason = "sufficient" if slm_mode == "solution" else "insufficient"
        trace = TurnTrace(
            request_id=session.request_id,
            turn_index=session.turn_index,
            nlu_skipped_fast_path=nlu_skipped,
            afa_decision=AFAStepDecision(
                action="stop",
                stop_reason=stop_reason,
                policy_source="myopic_voi",
            ),
            rag_chunk_refs=rag_chunk_refs,
            slm_mode=slm_mode,
            slm_fallback_used=final_response.fallback_used,
            guardrail_flags=list(guard_result.flags),
            latency_ms=latency_ms,
        )

        response = RuntimeTurnResponseV3(
            request_id=session.request_id,
            status="held" if slm_mode == "hold" else "completed",
            message=final_response.content,
            questions=[],
            hold_reason=hold_reason,
            evidence_refs=list(final_response.cited_evidence_refs),
            requires_approval=True,
            saved=False,
            trace=trace,
        )
        if external_observations is None:
            # Daily briefing generation must never replace the consultation result.
            session.last_solution_message = final_response.content
            session.last_solution_status = response.status
            session.last_solution_evidence_refs = list(final_response.cited_evidence_refs)
        return response

    def handle_turn_sync(self, request: RuntimeTurnRequestV3) -> RuntimeTurnResponseV3:
        """Synchronous convenience wrapper for Thin CLI usage."""
        return asyncio.run(self.handle_turn(request))
