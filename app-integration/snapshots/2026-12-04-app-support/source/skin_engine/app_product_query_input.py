"""Product-identity input boundary, not a general personal-data classifier."""
import re
import unicodedata
from .config_loader import load


def validate_product_only_input(value):
    policy=load('app_product_query_input')
    if type(value) is not str:
        raise ValueError('product identity required')
    normalized=unicodedata.normalize('NFKC',value)
    if any(re.search(pattern,normalized,re.IGNORECASE) for pattern in policy['forbidden_patterns']):
        raise ValueError('product identity only; no personal context')
    return normalized
