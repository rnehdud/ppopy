"""Original formula identity excludes separately versioned care annotations."""
def formula_catalog(catalog):
    if not any('care_profile' in entry['product'] for entry in catalog['products']):
        return catalog
    return {**catalog, 'products': [
        {**entry, 'product': {k: v for k, v in entry['product'].items() if k != 'care_profile'}}
        for entry in catalog['products']]}
