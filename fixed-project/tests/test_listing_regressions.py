import threading
import unittest
from service.solver import ApiError, Dataset, Solver


def dataset(version, price):
    return {'dataset_version': version, 'catalog': [{'sku':'S', 'title':'Мяч', 'price_kopecks': price, 'active':True, 'brand':'B', 'category':'C', 'color':'red', 'size':'M', 'tags':[], 'popularity':1}], 'promos':[{'id':'P', 'condition':'', 'window_from':'2026-01-01T00:00:00Z', 'window_to':'2027-01-01T00:00:00Z'}]}


class ListingRegressionTests(unittest.TestCase):
    def setUp(self):
        self.solver = Solver(Dataset(dataset('old', 10000)))
        self.base = {'at':'2026-06-01T00:00:00Z'}

    def test_query_must_be_string_when_supplied(self):
        for value in [None, 1, False, [], {}]:
            with self.subTest(value=value):
                with self.assertRaises(ApiError) as ctx:
                    self.solver.listing({**self.base, 'q': value})
                self.assertEqual((ctx.exception.status, ctx.exception.code), (400, 'bad_query'))
        self.assertEqual(self.solver.listing(self.base)['total'], 1)

    def test_filters_must_be_object_when_supplied(self):
        for value in [None, [], '', False, 0, [1]]:
            with self.subTest(value=value):
                with self.assertRaises(ApiError) as ctx:
                    self.solver.listing({**self.base, 'filters': value})
                self.assertEqual((ctx.exception.status, ctx.exception.code), (400, 'bad_filter'))
        self.assertEqual(self.solver.listing(self.base)['total'], 1)

    def test_missing_accruals_defaults_to_empty_but_null_is_invalid(self):
        self.assertEqual(self.solver.listing(self.base)['total'], 1)
        with self.assertRaises(ApiError) as ctx:
            self.solver.listing({**self.base, 'accruals': None})
        self.assertEqual((ctx.exception.status, ctx.exception.code), (400, 'bad_accruals'))

    def test_null_accruals_are_rejected_on_product_and_cart(self):
        requests = [
            (self.solver.product, {**self.base, 'sku': 'S', 'accruals': None}),
            (self.solver.cart, {**self.base, 'positions': [{'sku':'S', 'qty':1}], 'accruals': None}),
        ]
        for method, payload in requests:
            with self.subTest(method=method.__name__):
                with self.assertRaises(ApiError) as ctx:
                    method(payload)
                self.assertEqual((ctx.exception.status, ctx.exception.code), (400, 'bad_accruals'))

    def test_expiration_and_window_boundaries(self):
        accrual = {'id':'N', 'promo_id':'P', 'remaining_bonuses':10, 'expires_at':'2026-12-01T00:00:00Z'}
        request = {'at':'2026-12-01T00:00:00Z', 'accruals':[accrual]}
        self.assertEqual(self.solver.listing(request)['items'][0]['discount_bonuses'], 10)
        request['at'] = '2026-12-01T00:00:01Z'
        self.assertEqual(self.solver.listing(request)['items'][0]['discount_bonuses'], 0)

    def test_reload_during_listing_uses_consistent_snapshot(self):
        old = self.solver.dataset
        hit, release = threading.Event(), threading.Event()
        original = old.is_applicable
        def pause(promo_id, sku):
            hit.set()
            if not release.wait(5):
                raise TimeoutError('test timed out')
            return original(promo_id, sku)
        old.is_applicable = pause
        result = {}
        request = {**self.base, 'accruals':[{'id':'N','promo_id':'P','remaining_bonuses':1,'expires_at':'2026-12-01T00:00:00Z'}]}
        def call():
            try:
                result['response'] = self.solver.listing(request)
            except Exception as exc:
                result['error'] = exc
        thread = threading.Thread(target=call, daemon=True)
        thread.start()
        try:
            self.assertTrue(hit.wait(5))
            self.solver.reload(dataset('new', 20000))
        finally:
            release.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertNotIn('error', result, str(result))
        response = result['response']
        self.assertEqual((response['dataset_version'],response['items'][0]['base_kopecks']), ('old',10000))
        self.assertEqual(self.solver.listing(self.base)['dataset_version'], 'new')
