import unittest

from service.cart_optimizer import distribute
from oracle import best_score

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

    def test_matches_brute_force_on_small_examples(self):
        examples = [
            {
                "caps": [1, 1],
                "balances": [1, 1],
                "allowed": [[0, 1], [0]],
                "priorities": [
                    (0, "2027-01-01", "A"),
                    (1, "2027-02-01", "B"),
                ],
            },
            {
                "caps": [2, 1],
                "balances": [2, 1],
                "allowed": [[0, 1], [0]],
                "priorities": [
                    (1, "2027-01-01", "A"),
                    (0, "2027-02-01", "B"),
                ],
            },
            {
                "caps": [1, 2],
                "balances": [1, 2],
                "allowed": [[1], [0, 1]],
                "priorities": [
                    (0, "2027-02-01", "A"),
                    (0, "2027-01-01", "B"),
                ],
            },
        ]

        for example in examples:
            with self.subTest(example=example):
                caps = example["caps"]
                balances = example["balances"]
                allowed = example["allowed"]
                priorities = example["priorities"]

                result = distribute(caps, balances, allowed, priorities)

                # Проверяем ограничения начислений.
                for j, row in enumerate(result):
                    self.assertLessEqual(sum(row), balances[j])

                    for i, amount in enumerate(row):
                        self.assertGreaterEqual(amount, 0)
                        if i not in allowed[j]:
                            self.assertEqual(amount, 0)

                # Проверяем лимиты позиций.
                for i, cap in enumerate(caps):
                    self.assertLessEqual(
                        sum(result[j][i] for j in range(len(balances))),
                        cap,
                    )

                spent = [sum(row) for row in result]
                expiry_order = sorted(
                    range(len(balances)),
                    key=lambda j: (priorities[j][1], priorities[j][2]),
                )

                actual_score = (
                    sum(spent),
                    sum(
                        spent[j]
                        for j in range(len(balances))
                        if priorities[j][0] == 0
                    ),
                    tuple(spent[j] for j in expiry_order),
                )

                expected_score = best_score(
                    caps, balances, allowed, priorities
                )

                self.assertEqual(actual_score, expected_score)

if __name__ == "__main__":
    unittest.main()