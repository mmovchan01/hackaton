import unittest

from service.cart_optimizer import distribute


class CartOptimizerTests(unittest.TestCase):
    def test_common_balance_is_not_spent_twice(self):
        # Две позиции с лимитом 100 бонусов каждая.
        caps = [100, 100]

        # Одно начисление с остатком 100 бонусов.
        balances = [100]

        # Начисление подходит обеим позициям.
        allowed = [[0, 1]]

        result = distribute(caps, balances, allowed)

        # Всего можно списать 100, а не 200.
        self.assertEqual(sum(result[0]), 100)
        self.assertLessEqual(result[0][0], 100)
        self.assertLessEqual(result[0][1], 100)

    def test_finds_maximum_when_one_bonus_is_restricted(self):
        caps = [1, 1]
        balances = [1, 1]

        # Первое начисление подходит обеим позициям,
        # второе — только позиции 0.
        allowed = [[0, 1], [0]]

        result = distribute(caps, balances, allowed)

        # Для максимальной скидки нужно списать оба бонуса.
        self.assertEqual(sum(sum(row) for row in result), 2)
        self.assertEqual(result[0][1], 1)
        self.assertEqual(result[1][0], 1)
        self.assertEqual(result[1][1], 0)


    def test_prefers_promo_bonus_over_general(self):
        # Позиция может принять только 1 бонус.
        caps = [1]

        # Два начисления подходят одной позиции.
        balances = [1, 1]
        allowed = [[0], [0]]

        # Первое — общее, второе — акционное.
        # Меньшее значение в начале кортежа означает больший приоритет:
        # 0 — акционное, 1 — общее.
        priorities = [
            (1, "2027-01-01", "general"),
            (0, "2027-12-01", "promo"),
        ]

        result = distribute(caps, balances, allowed, priorities)

        # Акционный бонус важнее общего,
        # даже если общий сгорает раньше.
        self.assertEqual(result[0][0], 0)
        self.assertEqual(result[1][0], 1)

    def test_prefers_bonus_that_expires_earlier(self):
        caps = [1]
        balances = [1, 1]
        allowed = [[0], [0]]

        # Оба начисления акционные.
        priorities = [
            (0, "2027-12-01", "later"),
            (0, "2027-01-01", "earlier"),
        ]

        result = distribute(caps, balances, allowed, priorities)

        # При одинаковом типе раньше расходуем то,
        # которое раньше сгорает.
        self.assertEqual(result[0][0], 0)
        self.assertEqual(result[1][0], 1)

    def test_maximum_discount_is_more_important_than_priority(self):
        # По одному бонусу можно списать на каждую позицию.
        caps = [1, 1]

        # Одно акционное и одно общее начисление.
        balances = [1, 1]

        # Акционное подходит обеим позициям,
        # общее — только позиции 0.
        allowed = [[0, 1], [0]]

        priorities = [
            (0, "2027-01-01", "promo"),
            (1, "2027-01-01", "general"),
        ]

        result = distribute(caps, balances, allowed, priorities)

        # Чтобы списать оба бонуса, акционный нужно направить
        # на позицию 1, а общий — на позицию 0.
        self.assertEqual(result[0], [0, 1])
        self.assertEqual(result[1], [1, 0])

    def test_equal_expiry_uses_accrual_id(self):
        caps = [1]
        balances = [1, 1]
        allowed = [[0], [0]]

        # Тип и срок одинаковы. ID "A" меньше, чем "B".
        priorities = [
            (0, "2027-01-01", "B"),
            (0, "2027-01-01", "A"),
        ]

        result = distribute(caps, balances, allowed, priorities)

        self.assertEqual(result[0][0], 0)
        self.assertEqual(result[1][0], 1)

if __name__ == "__main__":
    unittest.main()