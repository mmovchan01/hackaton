import unittest
import random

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
    def test_matches_brute_force_on_generated_examples(self):
        # Фиксированное значение делает проверку воспроизводимой:
        # при каждом запуске получаются одинаковые примеры.
        generator = random.Random(42)

        for case_number in range(10000):
            # От 1 до 3 товаров и начислений.
            position_count = generator.randint(1, 3)
            accrual_count = generator.randint(1, 3)

            # Маленькие лимиты и остатки: от 0 до 2 бонусов.
            # Это нужно, чтобы полный перебор работал быстро.
            caps = [
                generator.randint(0, 2)
                for _ in range(position_count)
            ]

            balances = [
                generator.randint(0, 2)
                for _ in range(accrual_count)
            ]

            # Для каждого начисления случайно выбираем,
            # каким позициям оно подходит.
            allowed = []

            for _ in range(accrual_count):
                position_indexes = [
                    i
                    for i in range(position_count)
                    if generator.choice([True, False])
                ]
                allowed.append(position_indexes)

            # Для простоты теста все даты в одном часовом поясе.
            # ID уникальны, даже если сроки совпадают.
            priorities = []

            for j in range(accrual_count):
                bonus_type = generator.choice([0, 1])
                expiry_day = generator.randint(1, 3)
                accrual_id = f"N{j}"

                priorities.append((
                    bonus_type,
                    f"2027-01-0{expiry_day}",
                    accrual_id,
                ))

            # Если проверка упадёт, subTest покажет данные
            # конкретного примера.
            with self.subTest(
                case=case_number,
                caps=caps,
                balances=balances,
                allowed=allowed,
                priorities=priorities,
            ):
                result = distribute(caps, balances, allowed, priorities)

                # Проверяем размер таблицы.
                self.assertEqual(len(result), accrual_count)

                for j, row in enumerate(result):
                    self.assertEqual(len(row), position_count)

                    # Начисление нельзя потратить сверх остатка.
                    self.assertLessEqual(sum(row), balances[j])

                    for i, amount in enumerate(row):
                        # Бонусы должны быть неотрицательными целыми.
                        self.assertIsInstance(amount, int)
                        self.assertGreaterEqual(amount, 0)

                        # На неподходящий товар списывать нельзя.
                        if i not in allowed[j]:
                            self.assertEqual(amount, 0)

                # Проверяем лимит каждой позиции.
                for i, cap in enumerate(caps):
                    position_spent = sum(
                        result[j][i]
                        for j in range(accrual_count)
                    )
                    self.assertLessEqual(position_spent, cap)

                # Сколько всего списано с каждого начисления.
                spent = [sum(row) for row in result]

                # Порядок начислений по сроку и ID.
                expiry_order = sorted(
                    range(accrual_count),
                    key=lambda j: (
                        priorities[j][1],
                        priorities[j][2],
                    ),
                )

                # Оцениваем результат основного алгоритма:
                # 1. общая скидка;
                # 2. сумма акционных бонусов;
                # 3. списания в порядке срока и ID.
                actual_score = (
                    sum(spent),
                    sum(
                        spent[j]
                        for j in range(accrual_count)
                        if priorities[j][0] == 0
                    ),
                    tuple(spent[j] for j in expiry_order),
                )

                # Получаем лучший результат полным перебором.
                expected_score = best_score(
                    caps,
                    balances,
                    allowed,
                    priorities,
                )

                self.assertEqual(actual_score, expected_score)
if __name__ == "__main__":
    unittest.main()