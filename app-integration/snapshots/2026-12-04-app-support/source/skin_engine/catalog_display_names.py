"""Single-product display labels, separate from immutable catalog entries."""
import hashlib
import json

from . import config_loader
from .bundle_split import split_targets
from .catalog_build import read_rows, split_ingredients
from .catalog_verification import ROOT


def project_display_names(products, sheet_report):
    config = config_loader.load('catalog_single_names')
    entries = {e['product']['product_id']: e for e in products}
    by_id = {pid: entry['product'] for pid, entry in entries.items()}
    source_links = {x['legacy_product_id']: x for x in sheet_report['legacy_offer_candidates_linked']}
    master = read_rows(ROOT / 'data/제품카탈로그_입력.xlsx')
    rows = {r['product_id']: r for r in master}
    splits = {p.parent_product_id: p for p in split_targets(master, config_loader.load('bundle_split_rules'))}
    notice_ledger_path = ROOT / 'docs/launch_evidence/ledger/P3-A05-three-official-notice-recheck-20261112.json'
    notices = json.loads(notice_ledger_path.read_text())
    notice_records = {x['product_id']: x for x in notices['results']}
    master_sha = hashlib.sha256((ROOT / 'data/제품카탈로그_입력.xlsx').read_bytes()).hexdigest()
    out, rejected = {}, []
    for item in config['names']:
        pid, expected, name = item['product_id'], item['original_name'], item['single_name']
        current = by_id.get(pid, {})
        valid = current.get('name') == expected
        if item['evidence'] == 'exact_listing_and_ordered_tokens':
            link = source_links.get(pid, {})
            valid = (valid and link.get('old_offer_name') == expected
                     and link.get('single_product_name') == name
                     and link.get('ordered_formula_tokens_equal') is True)
        elif item['evidence'] == 'exact_formula_distinct_listing':
            source_id = item.get('source_product_id')
            source = entries.get(source_id, {})
            candidate = source.get('product', {})
            left = [str(x.get('token_raw') or '').strip() for x in entries[pid].get('ingredients_raw', [])] if pid in entries else []
            right = [str(x.get('token_raw') or '').strip() for x in source.get('ingredients_raw', [])]
            valid = (valid and candidate.get('name') == item.get('source_name')
                     and len(left) > 3 and left == right)
        elif item['evidence'] == 'archived_official_notice_exact':
            notice = notice_records.get(pid, {})
            path = ROOT / notice.get('official_snapshot', '')
            raw = rows.get(pid, {}).get('full_ingredients', '')
            valid = (valid and notices.get('master_sha256') == master_sha and path.is_file()
                     and hashlib.sha256(path.read_bytes()).hexdigest() == notice.get('official_sha256')
                     and hashlib.sha256(raw.encode()).hexdigest() == notice.get('legacy_raw_sha256')
                     and notice.get('exact_ordered_sequence_found_in_notice') is True
                     and notice.get('current_market_version_confirmed') is False)
        elif item['evidence'] == 'archived_automated_official_capture':
            ledger_path = ROOT / 'docs/launch_evidence/ledger/P3-A05-numbuzin-28-bundle-recheck-20261112.json'
            ledger_bytes = ledger_path.read_bytes()
            capture = json.loads(ledger_bytes)
            capture_path = ROOT / capture['source_capture']
            raw = rows.get(pid, {}).get('full_ingredients', '')
            valid = (valid and hashlib.sha256(ledger_bytes).hexdigest() == item.get('evidence_sha256')
                     and capture.get('product_id') == pid and capture.get('single_name') == name
                     and capture.get('master_sha256') == master_sha and capture_path.is_file()
                     and hashlib.sha256(capture_path.read_bytes()).hexdigest() == capture.get('source_capture_sha256')
                     and hashlib.sha256(raw.encode()).hexdigest() == capture.get('legacy_raw_sha256')
                     and split_ingredients(raw) == capture.get('ordered_tokens')
                     and capture.get('exact_ordered_tokens_equal') is True
                     and capture.get('current_market_version_confirmed') is False)
        elif item['evidence'] == 'approved_parent_component_split':
            child = rows.get(pid, {})
            parent_id = child.get('parent_product_id')
            split = splits.get(parent_id)
            part = next((p for p in split.components if p.proposed_product_id == pid), None) if split else None
            parent_name = rows.get(parent_id, {}).get('name', '')
            valid = (valid and split is not None and split.exact_lossless and not split.review_reasons
                     and part is not None and split_ingredients(child.get('full_ingredients', '')) == split_ingredients(part.ingredient_text_raw)
                     and name in parent_name)
        else:
            valid = False
        if valid:
            out[pid] = {'name': name, 'original_name': expected, 'evidence': item['evidence'],
                        'user_confirmation_required': True, 'formula_version_confirmed': False}
        else:
            rejected.append(pid)
    return {'version': config['version'], 'scope': 'display_only_not_identity_or_formula_verification',
            'names': out, 'rejected': rejected}
