"""Generate six held-out comparisons with the locally cached base MLX model."""
import argparse
import json
from pathlib import Path

from mlx_lm import load, stream_generate
from mlx_lm.sample_utils import make_sampler
from tools.slm_grade import HardSafetyGuardrail, SLMRequest, SLMResponse, cleansing_answer_flags, extract_citations
from beauty_agent.slm.structured_output import render_structured_output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "test", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--profile", choices=["qwen35-routine-v4"], help="Serving profile used to build the input messages")
    parser.add_argument("--all-rows", action="store_true", help="Run every row of an explicitly prepared comparison set")
    args = parser.parse_args()
    model, tokenizer = load(str(args.model))
    chosen = {"sun_exposure-21-" + str(i) for i in (1, 3, 4)} | {"sun_removal-26-" + str(i) for i in (1, 2, 3)}
    rows = [r for r in map(json.loads, args.test.open()) if args.all_rows or r["case_id"] in chosen]
    assert rows and (args.all_rows or len(rows) == len(chosen))
    with args.out.open("x") as output:
        for row in rows:
            prompt = tokenizer.apply_chat_template(row["messages"], tokenize=False, add_generation_prompt=True, enable_thinking=False)
            parts = []
            for event in stream_generate(model, tokenizer, prompt=tokenizer.encode(prompt, add_special_tokens=False),
                                         max_tokens=500, sampler=make_sampler(temp=0)):
                parts.append(event.text)
            raw = ''.join(parts)
            request = SLMRequest.model_validate(row["request"])
            result = dict(case_id=row["case_id"], input_sha256=row["input_sha256"], raw=raw,
                          finish_reason=event.finish_reason, generation_tokens=event.generation_tokens)
            try:
                if event.finish_reason != 'stop':
                    raise ValueError('incomplete generation: ' + str(event.finish_reason))
                profile = args.profile or ('qwen35-routine-v4' if 'topics' in json.loads(row['messages'][1]['content']) else None)
                content = render_structured_output(raw, request, profile=profile)
                answer = SLMResponse(mode=request.mode, content=content, cited_evidence_refs=extract_citations(content))
                flags = list(HardSafetyGuardrail(strict_evidence=True).validate(request, answer).flags)
                flags.extend(cleansing_answer_flags(row["request"], content, require_summary=profile != "qwen35-routine-v4"))
                result.update(content=content, flags=flags, passed=not flags)
            except ValueError as error:
                result.update(error=str(error), passed=False)
            output.write(json.dumps(result, ensure_ascii=False) + "\n")
            output.flush()
            print(row["case_id"], result["passed"], flush=True)


if __name__ == "__main__":
    main()
