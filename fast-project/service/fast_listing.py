"""Векторный листинг. Данные индекса неизменяемы для версии датасета."""
from collections import defaultdict
import numpy as np

FIELDS = ('brand', 'category', 'color', 'size', 'tag', 'price_range', 'has_bonus_discount', 'bonus_eligible')
ATTRS = ('brand', 'category', 'color', 'size')
RANGES = ('r1', 'r2', 'r3', 'r4')
MAX_INT = np.iinfo(np.int64).max


class ListingIndex:
    def __init__(self, dataset):
        rows = [row for row in dataset.rows if row.get('active', True)]
        self.rows = rows
        self.size = len(rows)
        self.skus = [row['sku'] for row in rows]
        self.titles = [' '.join(str(row.get('title') or '').lower().replace('ё', 'е').split()) for row in rows]
        prices = [int(row['price_kopecks']) for row in rows]
        popularity = [int(row.get('popularity', 0) or 0) for row in rows]
        if any(x < 0 or x > MAX_INT for x in prices) or any(x <= -MAX_INT or x > MAX_INT for x in popularity):
            raise OverflowError('catalog values exceed vector range')
        self.prices = np.asarray(prices, dtype=np.int64)
        self.caps = (self.prices // 1000) * 3 + ((self.prices % 1000) * 3) // 1000
        self.popularity = np.asarray(popularity, dtype=np.int64)
        ranks = {sku: i for i, sku in enumerate(sorted(self.skus))}
        self.sku_rank = np.asarray([ranks[sku] for sku in self.skus], dtype=np.int32)
        active_indices = np.asarray([dataset.index[sku] for sku in self.skus], dtype=np.intp)
        self.applicability = {promo_id: np.frombuffer(matrix, dtype=np.uint8)[active_indices].astype(bool)
                              for promo_id, matrix in dataset.matrix.items()}
        self.attr_codes = {}
        self.attr_names = {}
        self.attr_ids = {}
        for field in ATTRS:
            values = [row.get(field) for row in rows]
            if any(value is not None and not isinstance(value, str) for value in values):
                raise ValueError('attribute is not a string')
            names = sorted(set(value for value in values if value is not None))
            ids = {value: i + 1 for i, value in enumerate(names)}
            self.attr_names[field], self.attr_ids[field] = names, ids
            self.attr_codes[field] = np.fromiter((ids.get(value, 0) for value in values), dtype=np.int32, count=self.size)
        tag_indices = defaultdict(list)
        for i, row in enumerate(rows):
            for tag in set(row.get('tags') or []):
                if not isinstance(tag, str):
                    raise ValueError('tag is not a string')
                tag_indices[tag].append(i)
        self.tags = {}
        for tag, indices in tag_indices.items():
            mask = np.zeros(self.size, dtype=bool)
            mask[indices] = True
            self.tags[tag] = mask


def calculate(index, dataset, usable, tokens, filters, sort, page, per_page):
    n = index.size
    # Int64 не должен переполниться; редкие большие значения обрабатывает Python fallback.
    if sum(item['remaining_bonuses'] for item in usable) > MAX_INT:
        raise OverflowError('bonus sum exceeds vector range')
    available = np.zeros(n, dtype=np.int64)
    eligible = np.zeros(n, dtype=bool)
    grouped = defaultdict(int)
    for item in usable:
        grouped[item['promo_id']] += item['remaining_bonuses']
    for promo, amount in grouped.items():
        applies = index.applicability[promo]
        np.add(available, amount, out=available, where=applies)
        eligible |= applies
    discount = np.minimum(index.caps, available)
    payable = index.prices - discount * 100
    price_codes = np.searchsorted((100_000, 250_000, 500_000), payable, side='right')
    has_discount = discount > 0

    if tokens:
        query_mask = np.fromiter((all(token in title for token in tokens) for title in index.titles), dtype=bool, count=n)
    else:
        query_mask = np.ones(n, dtype=bool)

    def filter_mask(field, values):
        result = np.zeros(n, dtype=bool)
        if field in ATTRS:
            ids = [index.attr_ids[field][value] for value in values if value in index.attr_ids[field]]
            if ids:
                result = np.isin(index.attr_codes[field], ids)
        elif field == 'tag':
            for value in values:
                if value in index.tags:
                    result |= index.tags[value]
        elif field == 'price_range':
            for value in values:
                result |= price_codes == RANGES.index(value)
        elif field == 'has_bonus_discount':
            for value in values:
                result |= has_discount == value
        elif field == 'bonus_eligible':
            for value in values:
                result |= eligible == value
        return result

    masks = {field: filter_mask(field, values) for field, values in filters.items() if values}
    combined = query_mask.copy()
    for mask in masks.values():
        combined &= mask

    # Фасет учитывает все фильтры кроме собственного.
    facets = {}
    for field in FIELDS:
        if field not in masks:
            subset = combined
        else:
            subset = query_mask.copy()
            for other, mask in masks.items():
                if other != field:
                    subset &= mask
        selected = filters.get(field) or []
        selected_keys = [str(value).lower() if isinstance(value, bool) else str(value) for value in selected]
        counts = {}
        if field in ATTRS:
            values = np.bincount(index.attr_codes[field][subset], minlength=len(index.attr_names[field]) + 1)
            counts = {name: int(values[i + 1]) for i, name in enumerate(index.attr_names[field])}
        elif field == 'tag':
            counts = {tag: int(np.count_nonzero(subset & mask)) for tag, mask in index.tags.items()}
        elif field == 'price_range':
            values = np.bincount(price_codes[subset], minlength=4)
            counts = {name: int(values[i]) for i, name in enumerate(RANGES)}
        else:
            data = has_discount if field == 'has_bonus_discount' else eligible
            true = int(np.count_nonzero(subset & data))
            counts = {'false': int(np.count_nonzero(subset)) - true, 'true': true}
        kept = {key: count for key, count in counts.items() if count > 0 or key in selected_keys}
        for key in selected_keys:
            kept.setdefault(key, 0)
        if field == 'price_range':
            keys = [key for key in RANGES if key in kept]
        elif field in ('has_bonus_discount', 'bonus_eligible'):
            keys = [key for key in ('false', 'true') if key in kept]
        else:
            keys = sorted(kept)
        facets[field] = {key: kept[key] for key in keys}

    indices = np.flatnonzero(combined)
    if sort == 'payable_asc':
        order = np.lexsort((index.sku_rank[indices], payable[indices]))
    elif sort == 'payable_desc':
        order = np.lexsort((index.sku_rank[indices], -payable[indices]))
    else:
        order = np.lexsort((index.sku_rank[indices], -index.popularity[indices]))
    ordered = indices[order]
    start = (page - 1) * per_page
    items = [{
        'sku': index.skus[i], 'base_kopecks': int(index.prices[i]),
        'discount_bonuses': int(discount[i]), 'payable_kopecks': int(payable[i]),
        'has_bonus_discount': bool(has_discount[i]),
    } for i in ordered[start:start + per_page]]
    return {'dataset_version': dataset.version, 'total': int(len(indices)), 'page': page,
            'per_page': per_page, 'sort': sort, 'items': items, 'facets': facets}
