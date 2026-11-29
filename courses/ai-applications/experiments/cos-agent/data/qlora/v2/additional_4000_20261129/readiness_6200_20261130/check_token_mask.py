"""CPU/offline preflight: tokenizer + exact prior training encode, no weights/GPU."""
import ast
import csv
import hashlib
import json
import sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
MODEL=Path('C:/Users/ling/.cache/huggingface/hub/models--Qwen--Qwen3-4B-Instruct-2507/snapshots/cdbee75f17c01a7cc42f958dc650907174af0554')
TRAINING=Path('C:/Users/ling/Desktop/projects/ppopy-qlora-training/outputs/kaggle_solution_2200_standard_2epoch_20261129')


def main():
    from transformers import AutoTokenizer
    tokenizer=AutoTokenizer.from_pretrained(MODEL,local_files_only=True,trust_remote_code=False)
    core_path=TRAINING/'code/core.py'
    tree=ast.parse(core_path.read_text(encoding='utf-8'))
    function=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='encode')
    namespace={};exec(compile(ast.Module(body=[function],type_ignores=[]),str(core_path),'exec'),namespace)
    encode=namespace['encode']
    notebook=TRAINING/'upload/train_solution_2200_2epoch.ipynb'
    cells=json.loads(notebook.read_text(encoding='utf-8'))['cells'];config=None
    for cell in cells:
        source=cell.get('source','');source=''.join(source) if isinstance(source,list) else source
        if source.startswith('CONFIG='):
            config=ast.literal_eval(ast.parse(source).body[0].value)
    assert config and config['max_seq_length']==2048
    manifest=json.loads((HERE/'summary.json').read_text(encoding='utf-8'))['inputs']
    results=[];stats={};failures=[]
    for name,meta in manifest.items():
        path=Path(meta['path']);raw=path.read_bytes();assert hashlib.sha256(raw).hexdigest()==meta['sha256']
        data=[json.loads(line) for line in raw.decode('utf-8').splitlines()]
        local=[]
        for row in data:
            try:
                encoded=encode(row,tokenizer,config['max_seq_length'])
                n=encoded['prefix_length'];labels=encoded['labels'];ids=encoded['input_ids']
                assert labels[:n]==[-100]*n and labels[n:]==ids[n:] and len(labels[n:])>0
                rendered=tokenizer.apply_chat_template(row['messages'],tokenize=False,add_generation_prompt=False)
                assert all(m['content'] in rendered for m in row['messages'])
                assert rendered.endswith('<|im_end|>\n')
                record=dict(dataset=name,row_id=row['id'],mode=row['mode'],split=row['split'],total_tokens=len(ids),
                    prompt_tokens=n,assistant_tokens=encoded['assistant_tokens'],prompt_masked=True,assistant_supervised=True)
                results.append(record);local.append(record)
            except Exception as exc:failures.append(dict(dataset=name,row_id=row['id'],error=repr(exc)))
        lengths=sorted(x['total_tokens'] for x in local)
        stats[name]=dict(rows=len(data),encoded=len(local),max_total_tokens=max(lengths),p95_total_tokens=lengths[(len(lengths)*95+99)//100-1],
            maximum_assistant_tokens=max(x['assistant_tokens'] for x in local),
            exceeding_1800=sum(x['total_tokens']>1800 for x in local),exceeding_2048=sum(x['total_tokens']>2048 for x in local),
            assistant_tokens_at_least_generation_limit=sum(x['assistant_tokens']>=config['generation_max_new_tokens'] for x in local))
        print(json.dumps({name:stats[name]}),flush=True)
    combined=dict(rows=len(results),max_total_tokens=max(x['total_tokens'] for x in results),max_assistant_tokens=max(x['assistant_tokens'] for x in results),
        exceeding_1800=sum(x['total_tokens']>1800 for x in results),exceeding_2048=sum(x['total_tokens']>2048 for x in results),encoding_failures=len(failures),
        prefix_mask_and_assistant_supervision_passed=len(results))
    result=dict(model='Qwen/Qwen3-4B-Instruct-2507',revision=MODEL.name,local_files_only=True,
        encoder_source=str(core_path),encoder_source_sha256=hashlib.sha256(core_path.read_bytes()).hexdigest(),
        encoder_function_raw=ast.get_source_segment(core_path.read_text(encoding='utf-8'),function),
        notebook_path=str(notebook),notebook_sha256=hashlib.sha256(notebook.read_bytes()).hexdigest(),
        inspected_existing_config=config,groups=stats,combined=combined,failures=failures,
        model_weights_loaded=False,model_inference_executed=False,training_executed=False,GPU_memory_tested=False,
        qualification='CPU tokenization/masking only. Existing verify_input is hardcoded to 2200/1976/224 and old format; it does not accept a 6200 bundle unchanged.')
    (HERE/'token_mask_report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    with (HERE/'per_row_tokens.csv').open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(results[0]),lineterminator='\n');writer.writeheader();writer.writerows(results)
    assert len(results)==6200 and not failures
    print(json.dumps(combined),flush=True)


if __name__=='__main__':main()
