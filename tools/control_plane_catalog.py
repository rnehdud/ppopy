"""Read-only local catalog port. Bundled factual products or an explicit external root; no user records."""
from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata

from skin_engine.kb_preview.app_bridge import AppBridge
from skin_engine.kb_preview.routine import RoutineEngine

DEFAULT_CATALOG_ROOT = Path(__file__).resolve().parents[1] / 'app-preview/catalog'

LABELS = {'toner':'스킨/토너', 'serum':'에센스/세럼/앰플', 'cream':'크림',
          'lotion':'로션', 'sunscreen':'썬케어', 'cleanser':'클렌저', 'moisturizer':'보습제', '':'카테고리 미확인'}
STATUS = {'usable':'전성분 확인', 'shared_label':'공유 전성분 · 제품별 확인 필요',
          'unconfirmed':'전성분 확인 필요', 'conflict':'전성분 정보 충돌', 'missing':'전성분 미등록'}


def compact(text):
    return ''.join(re.findall(r'[0-9a-z가-힣]+', unicodedata.normalize('NFKC', text).casefold()))


class Catalog:
    def __init__(self, root):
        root = Path(root)
        raw = (root / 'skin_engine/config/member_sheet_catalog.json').read_bytes()
        types = json.loads((root / 'skin_engine/config/routine_display_product_types.json').read_bytes())
        self.version = sha256(raw).hexdigest()
        if types['catalog_sha256'] != self.version:
            raise ValueError('Catalog/category versions do not match; rebuild source projection first')
        self.products = {}
        for pid, row in json.loads(raw).items():
            version, state = row['version'], row['status']
            if (not re.fullmatch(r'[0-9a-f]{64}', version) or not pid.endswith('-'+version[:16])
                    or state not in STATUS or row['category'] not in LABELS
                    or state != 'usable' and row['features']):
                raise ValueError('Invalid versioned catalog record')
            category = row['category']
            display = types['types'].get(pid, category)
            if display not in LABELS:
                raise ValueError('Unknown catalog display category')
            facts = {k: {'state':'known','value':v,'source':'catalog_record',
                      'reference':pid+'@'+version,'derivation':{'validator_passed':True}}
                     for k,v in row['features'].items()}
            self.products[pid] = {'id':pid,'version':version,'name':row['name'],'brand':row['brand'],
                'category':category,'role':category or 'unknown','display_category':display,'roles':[category] if category in ('cleanser','moisturizer','sunscreen') else [],
                'kind':'public_catalog_record','source':{'record_version':version},
                'evidence_status':'review_required','formula_status':state,
                'ingredient_disclosure':{'text':row['text']} if state=='usable' and row['text'] else None,
                'facts':facts,'instructions':None}
        self.index = {pid:compact(p['brand']+' '+p['name']) for pid,p in self.products.items()}

    def public(self, p):
        return {'product_id':p['id'],'version':p['version'],'name':p['name'],'brand':p['brand'],
                'category':p['display_category'],'category_label':LABELS[p['display_category']],
                'formula_status':p['formula_status'],'formula_label':STATUS[p['formula_status']]}

    def search(self, query='', category=''):
        words = [compact(w) for w in query.split() if compact(w)]
        rows = [p for pid,p in self.products.items() if (not category or p['display_category']==category)
                and all(w in self.index[pid] for w in words)]
        rows.sort(key=lambda p:(compact(p['name']) != compact(query),p['name'],p['id']))
        return {'catalog_version':self.version,'total':len(self.products),'matched':len(rows),
                'products':[self.public(p) for p in rows[:30]]}

    def start(self, selections, goal):
        if not selections or len(selections)>12 or len({s.product_id for s in selections})!=len(selections):
            raise ValueError('Choose 1–12 distinct catalog products')
        catalog={}
        for item in selections:
            p=self.products.get(item.product_id)
            if p is None or p['version']!=item.version:
                raise ValueError('Selected product version is unavailable; search again')
            catalog[p['id']]=deepcopy(p)
        bridge=AppBridge(RoutineEngine(catalog=catalog))
        doc=bridge.draft([{'product_id':item.product_id} for item in selections])
        for order,(row,item) in enumerate(zip(doc['rows'],selections),1):
            row.update(schedule=item.schedule,order=order,site='face',frequency='regular')
        doc=bridge.confirm(doc)
        doc=bridge.edit(doc,{'context.goal':goal})
        # Context stays unknown until explicitly answered; no fixture symptoms.
        doc['app_observations']={}
        doc['product_versions']={pid:p['version'] for pid,p in catalog.items()}
        doc['preview_catalog']={'version':self.version,'product_count':len(catalog),'scenario':'local_test'}
        doc['afa_review']={'version':'member-whole-afa-v12','day':datetime.now(ZoneInfo('Asia/Seoul')).date().isoformat(),
                           'history':[],'recent_change_concern':False}
        return bridge,doc
