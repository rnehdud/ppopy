"""Original-task loading check; not a new explanation quality estimate."""
from copy import deepcopy
import gc
from tools.slm_explanation_experiment import ROOT, write


def main():
    from skin_engine.kb_preview.qwen_night import loadsplit
    from skin_engine.kb_preview.qwen_action_transport import ActionQwenTransport
    from skin_engine.kb_preview.qwen_actions import resolve
    import mlx.core as mx
    path=ROOT/'original-checkpoint-sanity.json'
    if path.exists():raise FileExistsError(path)
    cases=loadsplit('train')[:3];rows=[]
    for adapter in (None,'build/qwen-night-20261106/lora-b'):
        provider=ActionQwenTransport(adapter_path=adapter,max_calls=3)
        for case in cases:
            raw=provider.generate_choice(case['packet'],seed=case['seed'])
            try:
                resolved=resolve(case['packet'],raw,case['seed']);error=None
            except ValueError as e:
                resolved=None;error=type(e).__name__
            rows.append({'case':case['id'],'adapter':adapter,'identity':provider.model_identity,
                'raw':raw,'resolved':resolved,'error':error,'generation':deepcopy(provider.last_run),
                'expected_actions':case['allowed_actions'],'purpose':'original-task smoke, previously trained examples, not generalization'})
        del provider;gc.collect();mx.clear_cache()
    write(path,{'actual_calls':6,'rows':rows,'native_runtime':'same pinned MLX versions','conversion':'not performed or needed','old_budget_modified':False})


if __name__=='__main__':main()
