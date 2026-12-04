"""Resumable, pinned MLX generation with unchanged serving output validators."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time

from mlx_lm import load, stream_generate
from mlx_lm.sample_utils import make_sampler
from tools.slm_grade import HardSafetyGuardrail, SLMRequest, SLMResponse, cleansing_answer_flags, extract_citations
from beauty_agent.slm.structured_output import render_structured_output


def validate_output(row, result):
    request = SLMRequest.model_validate(row['request'])
    try:
        if result['finish_reason'] != 'stop':
            raise ValueError('incomplete generation: '+str(result['finish_reason']))
        content = render_structured_output(result['raw'], request, profile='qwen35-routine-v4')
        answer = SLMResponse(mode=request.mode, content=content, cited_evidence_refs=extract_citations(content))
        flags = list(HardSafetyGuardrail(strict_evidence=True).validate(request, answer).flags)
        flags += cleansing_answer_flags(row['request'], content, require_summary=False)
        result.update(content=content, flags=flags, passed=not flags)
    except ValueError as error:
        result.update(error=str(error), passed=False)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('model', 'input', 'out'):
        parser.add_argument('--'+name, required=True, type=Path)
    parser.add_argument('--adapter', type=Path)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.input.open()]
    assert rows and len({r['case_id'] for r in rows}) == len(rows)
    pin = dict(input_sha256=sha256(args.input.read_bytes()).hexdigest(), model=str(args.model.resolve()),
               adapter_sha256=sha256((args.adapter/'adapters.safetensors').read_bytes()).hexdigest() if args.adapter else None,
               max_new_tokens=500, temperature=0, thinking=False,
               runner_sha256=sha256(Path(__file__).read_bytes()).hexdigest())
    meta = args.out.with_suffix('.meta.json')
    if meta.exists():
        assert json.loads(meta.read_text())['pin'] == pin, 'Resume must use the same inputs and configuration'
    done = set()
    if args.out.exists():
        for old in map(json.loads, args.out.open()):
            assert old['case_id'] not in done
            done.add(old['case_id'])
    assert done <= {r['case_id'] for r in rows}
    remaining = [r for r in rows if r['case_id'] not in done]
    if not remaining:
        return
    started = time.monotonic()
    model, tokenizer = load(str(args.model), adapter_path=str(args.adapter) if args.adapter else None)
    model.eval()
    load_seconds = time.monotonic() - started
    meta.write_text(json.dumps(dict(pin=pin, load_seconds=load_seconds), indent=2)+'\n')
    with args.out.open('a') as handle:
        for number, row in enumerate(remaining, 1):
            prompt = tokenizer.apply_chat_template(row['messages'], tokenize=False, add_generation_prompt=True, enable_thinking=False)
            ids = tokenizer.encode(prompt, add_special_tokens=False)
            assert len(ids) + 500 <= 8192
            tick = time.monotonic()
            parts = []
            for event in stream_generate(model, tokenizer, prompt=ids, max_tokens=500, sampler=make_sampler(temp=0)):
                parts.append(event.text)
            result = dict(case_id=row['case_id'], input_sha256=row['input_sha256'], raw=''.join(parts),
                          finish_reason=event.finish_reason, generation_tokens=event.generation_tokens,
                          prompt_tokens=len(ids), generation_seconds=time.monotonic()-tick,
                          first_generation=number == 1)
            validate_output(row, result)
            handle.write(json.dumps(result, ensure_ascii=False)+'\n')
            handle.flush()
            print(row['case_id'], result['passed'], result['generation_tokens'], round(result['generation_seconds'],2), flush=True)


if __name__ == '__main__':
    main()
