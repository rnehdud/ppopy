"""Build the static KB-only input for the development app's offline Luna review."""
import json
from pathlib import Path
from skin_engine.kb_preview.app_bridge import AppBridge, digest
from skin_engine.kb_preview.action_review import COPY

QUESTION_CARDS = {
    'skin.dryness': 'B-M03', 'method.tools': 'B-C02',
    'moisturizing.after_wash_delay': 'B-M01',
}
RESULT_CARDS = {'cleanse': ['B-C01', 'B-C02'], 'maintain': ['B-M02']}


def packet(bridge=None):
    bridge = bridge or AppBridge()
    cards = bridge.engine.legacy.cards
    ids = sorted(set(QUESTION_CARDS.values()).union(*RESULT_CARDS.values()))
    return {
        'cards': {cid: {k: cards[cid][k] for k in ('id', 'title', 'scope', 'comparison_spec', 'evidence')} for cid in ids},
        'questions': {key: {'card': cid, 'field': bridge.app_policy['fields'][key]}
                      for key, cid in QUESTION_CARDS.items()},
        'results': {key: {'cards': refs, 'title': COPY[key][0], 'body': COPY[key][1]}
                    for key, refs in RESULT_CARDS.items()},
    }


def validate(source, output):
    if not isinstance(output, dict) or set(output) != {'questions', 'results', 'reviews'}:
        raise ValueError('Unexpected editorial response')
    for kind in ('questions', 'results'):
        if set(output[kind]) != set(source[kind]):
            raise ValueError('Copy identifiers changed')
        for text in output[kind].values():
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 240:
                raise ValueError('Invalid static copy')
    if set(output['reviews']) != set(source['cards']):
        raise ValueError('Missing KB review')
    for cid, review in output['reviews'].items():
        card = source['cards'][cid]
        expected = {
            'source_ids': card['evidence']['source_ids'],
            'evidence_quote': card['evidence']['source_supported_content'],
            'service_quote': card['evidence']['service_interpretation'],
            'exceptions': card['comparison_spec']['exception_when'],
        }
        if review != expected:
            raise ValueError('Source, interpretation or exception mismatch: ' + cid)


BUNDLE = Path(__file__).with_name('dev_kb_luna_copy.json')


class ReviewedCopy:
    """Offline copy bound to the KB excerpts, original wording and choice values."""

    def __init__(self, bridge):
        self.source = packet(bridge)
        bundle = json.loads(BUNDLE.read_text())
        self.output = bundle['output']
        if bundle['source_sha256'] != digest(self.source) or bundle['output_sha256'] != digest(self.output):
            raise ValueError('Editorial snapshot mismatch')
        validate(self.source, self.output)
        self.version = bundle['output_sha256']

    def apply(self, result):
        used = []
        for q in result['questions']:
            parts = q['path'].split('.', 2)
            if len(parts) != 3 or parts[0] != 'observations':
                continue
            field = parts[2]
            rule = self.source['questions'].get(field)
            if not rule or rule['card'] not in q.get('card_ids', []):
                continue
            original, options = rule['field']
            prefix, separator, suffix = q['text'].rpartition(' · ')
            if suffix != original or set(q['options']) - {'unknown', 'skipped', 'conflicting'} != set(options):
                continue
            q['display_text'] = prefix + separator + self.output['questions'][field]
            used.append(field)
        card = result.get('action_review')
        if card and card['kind'] in self.output['results']:
            rule = self.source['results'][card['kind']]
            if card['title'] == rule['title'] and card['body'] == rule['body']:
                card['display_body'] = self.output['results'][card['kind']]
                used.append(card['kind'])
        result['editorial'] = {'version': self.version, 'luna_copy_keys': used,
                               'generation': 'offline', 'runtime_model_calls': 0}
