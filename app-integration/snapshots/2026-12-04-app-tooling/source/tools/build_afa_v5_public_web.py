"""Build the staged real member AFA entry, rejecting the two legacy fallbacks."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


def build(stage,output,resource,*,timing_review=False):
    stage,output,resource=Path(stage).resolve(),Path(output).resolve(),Path(resource).resolve()
    kb=json.loads((stage.parent/'skin_engine/config/kb_choice_member_candidate.json').read_bytes())
    binding=json.loads(resource.read_bytes())['transport']['binding']
    # Client capability binding intentionally uses the closed client policy;
    # replacing it with the server publication flag selects the old loop.
    if kb['production_enabled'] is not False or kb['version']!=binding['route_contract_version']:
        raise ValueError('Original member KB client capability required')
    flags={'VITE_APP_MODE':'app_public_candidate','VITE_PUBLIC_INGREDIENT_DISCLOSURE':'true',
           'VITE_MEMBER_ROUTINE_AFA':'1','VITE_IPHONE_TEST_MODE':'false',
           'VITE_AFA_TIMING_REVIEW':'1' if timing_review else '0'}
    if output.exists():raise ValueError('Fresh public web output required')
    subprocess.run([str(stage/'node_modules/.bin/vite'),'build','--outDir',str(output)],
                   cwd=stage,env={**os.environ,**flags},check=True)
    html=(output/'index.html').read_text()
    entry=re.search(r'<script[^>]*src="([^"]+)"',html).group(1)
    script=(output/entry.lstrip('/')).read_text()
    if ('<title>뽀피</title>' not in html or 'PoppyPublicRuntime' not in script
            or '선택한 실행계획' not in script or '합성 통합 시제품' in script
            or not re.search(r'command:"start_afa",confirmed:',script)):
        raise ValueError('Compiled public member start_afa entry required')
    digest=lambda data:hashlib.sha256(data).hexdigest()
    proof={'environment':flags,'member_kb_selected':True,'compiled_start_afa':True,
           'native_resource_sha256':digest(resource.read_bytes()),
           'files':{str(p.relative_to(output)):digest(p.read_bytes()) for p in output.rglob('*') if p.is_file()},
           'sources':{str(p.relative_to(stage.parent)):digest(p.read_bytes())
                      for folder in (stage/'src',stage.parent/'skin_engine/config')
                      for p in folder.rglob('*') if p.is_file()}}
    output.with_suffix('.manifest.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('stage');p.add_argument('output');p.add_argument('resource')
    p.add_argument('--timing-review',action='store_true')
    a=p.parse_args();build(a.stage,a.output,a.resource,timing_review=a.timing_review)
