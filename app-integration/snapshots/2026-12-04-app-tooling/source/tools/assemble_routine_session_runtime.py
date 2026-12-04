"""Build a disposable local member runtime from the sealed catalog/SLM snapshot."""
import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

BASE_SHA='4f6618ddacfb13e0676a5232471f93610b95b0f20f3c812b1e2b9a1ca175032a'
OVERLAY=('skin_engine/config/member_dryness_episode.json','skin_engine/kb_preview/member_dryness.py',
         'skin_engine/kb_preview/member_review_questions.py','skin_engine/kb_preview/member_review_questions_v5.py',
         'skin_engine/kb_preview/member_focused_questions.py','skin_engine/config/member_focused_questions.json',
         'skin_engine/kb_preview/member_weekly_moisture.py','skin_engine/config/member_weekly_moisture.json',
         'skin_engine/kb_preview/member_product_facts.py','skin_engine/kb_preview/member_slm_request.py')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive',required=True,type=Path)
    parser.add_argument('--out',required=True,type=Path)
    args=parser.parse_args()
    if sha256(args.archive.read_bytes()).hexdigest()!=BASE_SHA:
        raise ValueError('The corpus requires its original sealed runtime')
    root=Path(__file__).resolve().parents[1]
    # Refuse to overwrite a working tree or an existing runtime.
    args.out.mkdir(exist_ok=False,parents=True)
    with ZipFile(args.archive) as z:
        for name in z.namelist():
            if name.endswith('/') or not (name.startswith(('skin_engine/','KB/')) or name=='public-engine-catalog.json'):
                continue
            path=args.out/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(z.read(name))
        for name in OVERLAY:
            (args.out/name).write_bytes((root/name).read_bytes())
        name='skin_engine/kb_preview/member_afa.py'
        current=(root/name).read_text()
        original=z.read(name).decode()
        # Keep the release's actual field-context, weather-independent SLM projection,
        # and result format. Overlay the AFA entry, history, controls and editing functions for this comparison.
        start,end='def begin(','def assess('
        runtime=original[:original.index(start)]+current[current.index(start):current.index(end)]+original[original.index(end):]
        guard='    if pair_review:\n'
        if runtime.count(guard)!=1:
            raise ValueError('Unexpected release pair guard')
        (args.out/name).write_text(runtime.replace(guard,'    if pair_review and "dryness_episode" not in env:\n'))


if __name__=='__main__':
    main()
