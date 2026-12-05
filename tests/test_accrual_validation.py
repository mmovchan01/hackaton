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
            "promos": [],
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


if __name__ == "__main__":
    unittest.main()