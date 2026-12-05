import random
import threading
import unittest
from unittest.mock import patch

from service.solver import Dataset, Solver


def make_data(version='v1', price=None):
    rng = random.Random(183)
    rows = []
    for i in range(45):
        rows.append({
            'sku': f'SKU-{i:04}', 'title': rng.choice(['Ёж мяч', 'Бег обувь', 'Еж футбол']),
            'price_kopecks': price if price is not None else rng.randrange(1, 1_000_000),
            'brand': rng.choice(['A', 'B', 'C']), 'category': rng.choice(['X', 'Y']),
            'color': rng.choice(['red', 'blue']), 'size': rng.choice(['M', 'L']),
            'tags': rng.sample(['sale', 'new', 'run'], rng.randrange(4)),
            'popularity': rng.randrange(10), 'active': i % 9 != 0,
        })
    promos = [
        {'id':'P0', 'condition':'', 'window_from':'2026-01-01T00:00:00Z', 'window_to':'2027-12-31T23:59:59Z'},
        {'id':'P1', 'condition':"ТОВАР.Бренд = 'A'", 'window_from':'2026-01-01T00:00:00Z', 'window_to':'2027-12-31T23:59:59Z'},
    ]
    return {'dataset_version':version, 'catalog':rows, 'promos':promos}


class VectorizedListingTests(unittest.TestCase):
    def test_matches_python_reference_across_queries_and_filters(self):
        source = make_data()
        fast = Solver(Dataset(source))
        reference = Solver(Dataset(source))
        reference.dataset.listing_index = None
        self.assertIsNotNone(fast.dataset.listing_index)
        rng = random.Random(29)
        options = {
            'brand':['A', 'B', 'missing'], 'category':['X', 'Y'],
            'color':['red', 'blue'], 'size':['M', 'L'], 'tag':['run', 'sale', 'missing'],
            'price_range':['r1', 'r2', 'r3', 'r4'],
            'has_bonus_discount':[True, False], 'bonus_eligible':[True, False],
        }
        for iteration in range(600):
            filters = {field: rng.sample(values, rng.randrange(min(len(values), 2) + 1))
                       for field, values in options.items() if rng.random() < 0.5}
            accruals = [{'id':f'N{i}', 'promo_id':rng.choice(['P0', 'P1']),
                         'remaining_bonuses':rng.randrange(1000),
                         'expires_at':rng.choice(['2026-06-01T00:00:00Z','2027-02-01T00:00:00Z'])}
                        for i in range(rng.randrange(4))]
            req = {'at':'2026-06-01T00:00:00Z', 'q':rng.choice(['', 'еж', 'мяч', 'ЁЖ мяч', 'missing']),
                   'filters':filters, 'accruals':accruals, 'sort':rng.choice(['payable_asc', 'payable_desc', 'popularity_desc']),
                   'page':rng.randint(1,4), 'per_page':rng.randint(1,15)}
            with self.subTest(iteration=iteration):
                self.assertEqual(fast.listing(req), reference.listing(req))

    def test_large_integer_values_use_python_fallback_without_overflow(self):
        for source, bonus in [(make_data(price=2**70), 1), (make_data(), 2**70)]:
            fast = Solver(Dataset(source))
            reference = Solver(Dataset(source))
            reference.dataset.listing_index = None
            request = {'at':'2026-06-01T00:00:00Z', 'accruals':[
                {'id':'N', 'promo_id':'P0', 'remaining_bonuses':bonus, 'expires_at':'2027-02-01T00:00:00Z'}]}
            self.assertEqual(fast.listing(request), reference.listing(request))

    def test_reload_while_vector_path_is_running_keeps_snapshot(self):
        solver = Solver(Dataset(make_data('old')))
        entered, proceed = threading.Event(), threading.Event()
        import service.solver as module
        real = module.calculate_fast_listing
        result = {}
        def paused(*args, **kwargs):
            entered.set()
            if not proceed.wait(5):
                raise TimeoutError('test timed out')
            return real(*args, **kwargs)
        def request():
            try:
                result['value'] = solver.listing({'at':'2026-06-01T00:00:00Z'})
            except Exception as exc:
                result['error'] = exc
        with patch.object(module, 'calculate_fast_listing', side_effect=paused):
            worker = threading.Thread(target=request, daemon=True)
            worker.start()
            try:
                self.assertTrue(entered.wait(5))
                solver.reload(make_data('new'))
            finally:
                proceed.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertNotIn('error', result, str(result))
        self.assertEqual(result['value']['dataset_version'], 'old')
        self.assertEqual(solver.listing({'at':'2026-06-01T00:00:00Z'})['dataset_version'], 'new')
