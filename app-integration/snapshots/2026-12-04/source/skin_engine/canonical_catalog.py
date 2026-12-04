"""The versioned application catalog. Import adapters are build-time inputs only."""
from functools import lru_cache
from pathlib import Path
import json
import re
import unicodedata

RESOURCE = Path(__file__).parent / 'config/product_catalog.json'
SCHEMA = 'poppy-product-catalog/1'


def compact(value):
    return ''.join(re.findall(r'[0-9a-z가-힣]+', unicodedata.normalize('NFKC', value).casefold()))


@lru_cache(maxsize=1)
def decode(raw):
    def distinct(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError('Duplicate canonical catalog key')
            result[key]=value
        return result
    document = json.loads(raw,object_pairs_hook=distinct)
    if document.get('schema') != SCHEMA or not document.get('records'):
        raise ValueError('Canonical product catalog required')
    for pid, row in document['records'].items():
        if (row['product']['id'] != pid or not row['product']['version']
                or (row['active'] and (not row['name'] or row['name_status'] != 'single'))
                or row['product']['name'] != (row['name'] or row['unresolved_label'])):
            raise ValueError('Invalid canonical product identity')
    return document


def _stamp(path):
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=1)
def _read(path, stamp):
    raw = path.read_bytes()
    if _stamp(path) != stamp:
        raise ValueError('Canonical catalog changed while reading')
    return raw


def raw_catalog():
    # Deployment manifests pin these bytes. The offline builder replaces the
    # file atomically; any local replacement/edit invalidates this cache.
    # Routine checks must not reread 17 MB for every owned product.
    return _read(RESOURCE, _stamp(RESOURCE))


def load():
    return decode(raw_catalog())
