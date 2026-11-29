"""Windows CRLF 체크아웃과 Git 원본 바이트 검증을 구분해요."""
import hashlib,json,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];O=Path(__file__).resolve().parent
manifest=json.loads((ROOT/'docs/source-manifest.json').read_text(encoding='utf-8'))
checked=[]
with tempfile.TemporaryDirectory(prefix='ppopy-source-manifest-') as folder:
    target=Path(folder)
    files=[e['path'] for e in manifest['files']]+['docs/source-manifest.json','tools/verify_source_manifest.py']
    for name in files:
        raw=subprocess.check_output(['git','show','HEAD:'+name],cwd=ROOT)
        path=target/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        if name in {e['path'] for e in manifest['files']}:
            current=(ROOT/name).read_bytes()
            checked.append(dict(path=name,worktree_equals_git=current==raw,worktree_normalized_LF_equals_git=current.replace(b'\r\n',b'\n')==raw))
    result=subprocess.run([sys.executable,str(target/'tools/verify_source_manifest.py')],capture_output=True,text=True,encoding='utf-8')
    report=dict(git_blob_verification=json.loads(result.stdout),exit_code=result.returncode,checkout_comparison=checked,protected_worktree_files_modified=False)
    (O/'source_manifest_verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report['git_blob_verification'],ensure_ascii=False));assert result.returncode==0
