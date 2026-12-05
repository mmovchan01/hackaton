import unittest

from service.solver import ApiError, Dataset, Solver


class AccrualValidationTests(unittest.TestCase):
    def setUp(self):
        dataset = {
            "dataset_version": "test-1",
            "catalog": [
                {
                    "sku": "SKU-1",
                    "price_kopecks": 10000,
                    "active": True,
                }
            ],
        "promos": [
            {
                "id": "P-TEST",
                "name": "Тестовая акция",
                "condition": "",
                "issue_condition": "",
                "window_from": "2026-01-01T00:00:00+00:00",
                "window_to": "2027-12-31T23:59:59+00:00",
            }
        ],
        }

        self.solver = Solver(Dataset(dataset))

    def test_accrual_must_be_an_object(self):
        # Каждый из этих вариантов недопустим вместо объекта начисления.
        invalid_items = [None, 123, "bonus", []]

        for item in invalid_items:
            with self.subTest(item=item):
                with self.assertRaises(ApiError) as caught:
                    self.solver.accruals([item])

                self.assertEqual(caught.exception.status, 400)
                self.assertEqual(caught.exception.code, "bad_accruals")

    def make_accrual(self, identifier):
        """Создать одно корректное начисление для теста."""
        return {
            "id": identifier,
            "promo_id": "P-TEST",
            "remaining_bonuses": 1,
            "expires_at": "2027-12-31T23:59:59+00:00",
        }

    def test_50_accruals_are_allowed(self):
        accruals = [
            self.make_accrual(f"N{i}")
            for i in range(50)
        ]

        result = self.solver.accruals(accruals)

        self.assertEqual(len(result), 50)

    def test_51_accruals_are_rejected(self):
        accruals = [
            self.make_accrual(f"N{i}")
            for i in range(51)
        ]

        with self.assertRaises(ApiError) as caught:
            self.solver.accruals(accruals)

        self.assertEqual(caught.exception.status, 400)
        self.assertEqual(caught.exception.code, "bad_accruals")

    def test_duplicate_accrual_id_is_rejected(self):
        accruals = [
            self.make_accrual("N1"),
            self.make_accrual("N1"),
        ]

        with self.assertRaises(ApiError) as caught:
            self.solver.accruals(accruals)

        self.assertEqual(caught.exception.status, 400)
        self.assertEqual(caught.exception.code, "bad_accruals")
    def test_promo_id_must_not_cause_internal_error(self):
        invalid_ids = [[], {}, 123, None]

        for promo_id in invalid_ids:
            with self.subTest(promo_id=promo_id):
                accrual = self.make_accrual("N1")
                accrual["promo_id"] = promo_id

                with self.assertRaises(ApiError) as caught:
                    self.solver.accruals([accrual])

                self.assertEqual(caught.exception.status, 400)

if __name__ == "__main__":
    unittest.main()