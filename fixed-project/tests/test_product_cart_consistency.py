import unittest

from service.solver import Dataset, Solver


class ProductCartConsistencyTests(unittest.TestCase):
    def setUp(self):
        # Маленький датасет специально для теста.
        dataset = {
            "dataset_version": "test-1",
            "catalog": [
                {
                    "sku": "BALL-1",
                    "title": "Мяч",
                    "price_kopecks": 9950,
                    "brand": "Test",
                    "category": "МЯЧИ",
                    "color": "белый",
                    "size": "M",
                    "popularity": 1,
                    "active": True,
                    "tags": [],
                }
            ],
            "promos": [
                {
                    "id": "P-GENERAL",
                    "name": "Общие бонусы",
                    "condition": "",
                    "issue_condition": "",
                    "window_from": "2026-01-01T00:00:00+00:00",
                    "window_to": "2026-12-31T23:59:59+00:00",
                }
            ],
        }

        self.solver = Solver(Dataset(dataset))

        self.accruals = [
            {
                "id": "N1",
                "promo_id": "P-GENERAL",
                "remaining_bonuses": 100,
                "expires_at": "2026-12-31T23:59:59+00:00",
            }
        ]

    def test_one_product_has_same_price_in_cart(self):
        at = "2026-06-01T12:00:00+00:00"

        product = self.solver.product({
            "at": at,
            "sku": "BALL-1",
            "accruals": self.accruals,
        })

        cart = self.solver.cart({
            "at": at,
            "positions": [{"sku": "BALL-1", "qty": 1}],
            "accruals": self.accruals,
        })

        # Сравниваем карточку и корзину из одной штуки.
        self.assertEqual(product["discount_bonuses"], 29)
        self.assertEqual(
            product["discount_bonuses"],
            cart["total_discount_bonuses"],
        )
        self.assertEqual(
            product["payable_kopecks"],
            cart["total_payable_kopecks"],
        )

    def test_two_items_use_limit_for_full_row(self):
        cart = self.solver.cart({
            "at": "2026-06-01T12:00:00+00:00",
            "positions": [{"sku": "BALL-1", "qty": 2}],
            "accruals": self.accruals,
        })

        # 99,50 ₽ × 2 = 199 ₽.
        # Лимит: (3 × 19 900) // 1000 = 59 бонусов.
        self.assertEqual(cart["positions"][0]["cost_kopecks"], 19900)
        self.assertEqual(cart["positions"][0]["cap_bonuses"], 59)
        self.assertEqual(cart["total_discount_bonuses"], 59)
        self.assertEqual(cart["total_payable_kopecks"], 14000)

    def test_bonus_works_exactly_at_end_time(self):
        # Граница окна и срока сгорания включается.
        at = "2026-12-31T23:59:59+00:00"

        product = self.solver.product({
            "at": at,
            "sku": "BALL-1",
            "accruals": self.accruals,
        })

        cart = self.solver.cart({
            "at": at,
            "positions": [{"sku": "BALL-1", "qty": 1}],
            "accruals": self.accruals,
        })

        self.assertEqual(product["discount_bonuses"], 29)
        self.assertEqual(cart["total_discount_bonuses"], 29)

    def test_bonus_does_not_work_after_expiration(self):
        # На секунду позже бонусы уже сгорели.
        at = "2027-01-01T00:00:00+00:00"

        product = self.solver.product({
            "at": at,
            "sku": "BALL-1",
            "accruals": self.accruals,
        })

        cart = self.solver.cart({
            "at": at,
            "positions": [{"sku": "BALL-1", "qty": 1}],
            "accruals": self.accruals,
        })

        self.assertEqual(product["discount_bonuses"], 0)
        self.assertEqual(cart["total_discount_bonuses"], 0)
        self.assertEqual(product["reasons"][0]["code"], "EXPIRED")
        self.assertEqual(cart["reasons"][0]["code"], "EXPIRED")


if __name__ == "__main__":
    unittest.main()