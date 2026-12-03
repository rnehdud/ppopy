"""Verify modal_qwen35_preview.py pins PPO-50 compatible 9B QLoRA/Base versions and routes."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import pytest
import sys

ROOT = Path(__file__).resolve().parents[2]
MODAL_PREVIEW = ROOT / "courses/ai-applications/experiments/cos-agent/deploy/modal_qwen35_preview.py"


def test_rpc_prompt_preserves_current_context_contract_and_rejects_legacy_kb():
    sys.path.insert(0,str(ROOT/'courses/ai-applications/experiments/cos-agent'))
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_build_prompt_messages')
    namespace={}
    exec(compile(ast.Module(body=[function],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    payload={'mode':'hold','user_context':{'context_as_of':'2026-12-03T00:30:00+09:00',
               'previous_reports':[{'recorded_at':'2026-12-01T15:30:00Z','value':'gentle'}]}}
    request,messages=namespace['_build_prompt_messages'](payload,daily_mode=False)
    assert request.user_context is not None
    assert json.loads(messages[1]['content'])['user_context']['previous_reports'][0]['days_ago']==1
    for key in ('kb_card_context','afa_plan','kb_judgments'):
        with pytest.raises(ValueError):namespace['_build_prompt_messages']({**payload,key:{}},daily_mode=False)


def test_ppo51_http_server_pins_merged_epoch1_and_thinking_off():
    source=MODAL_PREVIEW.read_text(encoding='utf-8')
    tree=ast.parse(source)
    for required in ('vllm==0.18.0','nvidia/cuda:12.8.1-devel-ubuntu24.04',
                     'flashinfer-cubin==0.6.6','torch==2.10.0','transformers==4.57.6',
                     'checkpoint-280','safe_merge=True',
                     'VLLM_SCALEDOWN_SECONDS = 900','min_containers=0'):
        assert required in source
    command=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='vllm_command')
    namespace={'json':__import__('json'),'VLLM_SERVED_MODEL':'test-model'}
    exec(compile(ast.Module(body=[command],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    args=namespace['vllm_command']('/merged','test-key')
    assert args[:3]==['vllm','serve','/merged']
    assert args[args.index('--dtype')+1]=='bfloat16'
    assert __import__('json').loads(args[args.index('--default-chat-template-kwargs')+1])=={'enable_thinking':False}
    assert __import__('json').loads(args[args.index('--override-generation-config')+1])=={'temperature':0.0}


@pytest.mark.parametrize('corruption',[None,'revision','missing_shard','path_escape'])
def test_existing_epoch1_export_is_checked_without_loading_torch(tmp_path,corruption):
    exported=tmp_path/'epoch1_merged_bf16';exported.mkdir()
    (exported/'config.json').write_text(json.dumps({'model_type':'qwen3_5','dtype':'bfloat16'}))
    (tmp_path/'training_summary.json').write_text(json.dumps({'base_model':'Qwen/Qwen3.5-9B',
        'model_revision':'wrong' if corruption=='revision' else 'c202236235762e1c871ad0ccb60c8ee5ba337b9a'}))
    shard='../escape.safetensors' if corruption=='path_escape' else 'model.safetensors'
    (exported/'model.safetensors.index.json').write_text(json.dumps({'weight_map':{'weight':shard}}))
    for filename in ('tokenizer.json','chat_template.jinja','model.safetensors'):
        if filename=='model.safetensors' and corruption=='missing_shard':continue
        (exported/filename).write_bytes(b'synthetic test artifact')
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    resolver=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='merge_epoch1_checkpoint')
    namespace={'Path':lambda p:exported if p.startswith('/qlora-outputs/') else Path(p),
               'json':json,'MODEL':'Qwen/Qwen3.5-9B','REVISION':'c202236235762e1c871ad0ccb60c8ee5ba337b9a'}
    exec(compile(ast.Module(body=[resolver],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    if corruption:
        with pytest.raises(ValueError):namespace['merge_epoch1_checkpoint']()
    else:assert namespace['merge_epoch1_checkpoint']()==str(exported)


def test_modal_qwen35_preview_pins_ppo50_versions_and_dual_routes():
    source = MODAL_PREVIEW.read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn_names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"load", "_infer", "generate", "generate_solution", "generate_daily", "health", "main"} <= fn_names

    for required in (
        'REVISION = "c202236235762e1c871ad0ccb60c8ee5ba337b9a"',
        "transformers==5.17.0",
        "peft==0.22.0",
        "accelerate==1.16.0",
        "bitsandbytes==0.50.2",
        "flash-linear-attention==0.6.0",
        "triton==3.7.1",
        "enable_thinking=False",
        "disable_adapter()",
        "daily_slm_client=",
    ):
        assert required in source, f"Missing required pin/config: {required}"
