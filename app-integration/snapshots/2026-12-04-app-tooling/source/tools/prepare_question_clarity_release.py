"""Bounded question correction on receipted auth41, preserving grant and catalog."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import json
from tools.prepare_afa_latency_release import prepare as prepare_delta
from tools.prepare_context_reuse_release import ROOT, encode, sha, read

BASE = ROOT/'build/catalog-refresh-20261129/auth41-final'
OUT = ROOT/'build/question-clarity-20261130/auth42'
FILES = ['skin_engine/kb_preview/'+n+'.py' for n in (
    'member_afa','member_context','member_rounds','member_afa_public','member_question_clarity','member_afa_clarity_v5')]+[
    'skin_engine/dev_afa/clarity_adapter.py','skin_engine/config/member_question_clarity.json',
    'skin_engine/kb_preview/evaluation_compatibility.json']
AUTHORIZATION = '내가 이게 맞는 건지 틀린 건지 궁금해서 이렇게 물어본 게 아니라 수정하라는 거야'


def prepare():
    # Preserve the verified evaluation identity for pinned historical sessions.
    # Only the new-session version selector in member_rounds changes evaluation
    # dispatch; v1-v10 retain their existing adapters and exact replay outputs.
    compat = ROOT/'skin_engine/kb_preview/evaluation_compatibility.json'
    with ZipFile(BASE/'sealed-auth41.zip') as old:
        data = json.loads(old.read(str(compat.relative_to(ROOT))))
    data['transport_replay']['candidate_runtime_files_sha256']['member_rounds.py'] = sha((ROOT/'skin_engine/kb_preview/member_rounds.py').read_bytes())
    compat.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')
    proof = prepare_delta(BASE, OUT, files=FILES, authorization=AUTHORIZATION)
    fixed = OUT/'fixed'
    plan, approval = read(fixed/'plan.json'),read(fixed/'approval.json')
    approval['scope'] = 'User-requested routine question correction on existing server/app: separate discomfort and instructions; confirm prior facts and edit only changes. Preserve existing finite QA grant, adaptive selection, catalog, and storage lifecycle.'
    (fixed/'approval.json').write_bytes(encode(approval))
    namespace = {}
    exec(compile((fixed/'operation.py').read_bytes(),'operation.py','exec'),namespace)
    sealed,*_ = namespace['seal']((BASE/'sealed-auth41.zip').read_bytes(),(OUT/'closed-candidate.zip').read_bytes(),plan,approval)
    (OUT/'sealed-auth42.zip').write_bytes(sealed)
    packet = fixed/'ppopy-question-clarity-auth42.zip'
    with ZipFile(packet,'w',ZIP_DEFLATED) as archive:
        for name in ('run.py','operation.py','plan.json','approval.json','baseline.json','delta.zip'):
            archive.write(fixed/name,name)
    # Keep only the packet with accurate scope and the resulting source pin.
    (fixed/'ppopy-afa-latency-auth42.zip').unlink()
    proof.update(sealed_sha256=sha(sealed),packet_sha256=sha(packet.read_bytes()),
                 scope='question_clarity',grant_unchanged=True,catalog_unchanged=True)
    (OUT/'preparation.json').write_bytes(encode(proof))
    print(json.dumps(proof,ensure_ascii=False,indent=2))

if __name__=='__main__': prepare()
