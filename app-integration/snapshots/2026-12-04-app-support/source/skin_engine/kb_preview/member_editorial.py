"""Opt-in member presentation of the already reviewed offline Luna copy.

No model client, inferred facts, selection changes or historical rewriting.
The intake fixes a copy version; recovery must reproduce its exact bytes.
This module is deliberately not selected by the public Lambda entry point.
"""
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path

from .app_bridge import canonical, digest


@lru_cache(maxsize=4)
def reviewed(bridge, version):
    from ..dev_kb_editorial import ReviewedCopy
    copy = ReviewedCopy(bridge)
    if version != copy.version:
        raise ValueError('The original offline editorial version is required')
    return copy


def validate_version(bridge, version):
    if version is not None:
        reviewed(bridge, version)
    return version


def package_version(bridge, root):
    """Validate a sealed candidate's exact static wording scope, not authority.

    A candidate entry may call this only after the existing public bootstrap.
    The ordinary entry does not select it. Public activation still requires
    its separate deployment manifest, gate and acknowledged owner operation.
    """
    p=Path(root)/'skin_engine/config/kb_member_editorial_candidate.json'
    if p.is_symlink():raise ValueError('Original editorial policy required')
    policy=json.loads(p.read_bytes())
    if (set(policy)!={'schema','scope','research_enabled','runtime_model_calls','version','source_sha256','questions','results'}
            or policy['schema']!='poppy-kb-member-editorial-candidate-v1'
            or policy['scope']!='closed_candidate_offline_copy_not_activation_authority'
            or policy['research_enabled'] is not False or type(policy['runtime_model_calls']) is not int
            or policy['runtime_model_calls']!=0):
        raise ValueError('Exact offline editorial candidate scope required')
    copy=reviewed(bridge,policy['version'])
    if (digest(copy.source)!=policy['source_sha256']
            or sorted(copy.output['questions'])!=policy['questions']
            or sorted(copy.output['results'])!=policy['results']):
        raise ValueError('Original reviewed editorial scope differs')
    return copy.version


def snapshot(result, bridge, version):
    from . import member_result
    raw = member_result.snapshot(result)
    if version is None:
        return raw
    copy = reviewed(bridge, version)
    presented = deepcopy(result)
    copy.apply(presented)
    display = json.loads(raw)
    # ReviewedCopy emits only exact-source matches. Keep both source text and
    # choice values in the engine; replace only these two display text slots.
    for original, output in zip(presented['questions'], display['questions'], strict=True):
        if original['path'] != output['path']:
            raise ValueError('Editorial question identity differs')
        output['text'] = original.get('display_text', output['text'])
    card = presented.get('action_review')
    if card:
        display['action_review']['body'] = card.get('display_body', display['action_review']['body'])
    display['editorial'] = {
        **presented['editorial'], 'source_sha256': digest(copy.source),
        'original_snapshot_sha256': digest(json.loads(raw)),
    }
    data = canonical(display).encode()
    member_result.stored_bytes(data)
    return data


def answer_controls(result, bridge, version):
    """Use the same pinned wording when revising a previously given answer."""
    controls=deepcopy(result.get('answer_controls',[]))
    if version is None:return controls
    for q in controls:
        parts=q['path'].split('.',2)
        if len(parts)==3 and parts[0]=='observations':
            q['card_ids']=[r['card_id'] for r in result['results'] if parts[1] in r['scope']]
    temporary={'questions':controls}
    reviewed(bridge,version).apply(temporary)
    for q in controls:
        q['text']=q.pop('display_text',q['text'])
        q.pop('card_ids',None)
    return controls
