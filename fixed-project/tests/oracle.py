def best_score(caps, balances, allowed, priorities):
    """
    Полный перебор для маленьких примеров.

    Возвращает лучший результат в виде:
    (
        общая скидка,
        списано акционных бонусов,
        списано с начислений в порядке срока и ID,
    )
    """
    accrual_count = len(balances)
    position_count = len(caps)

    # Ячейка [j][i] — сколько списываем с начисления j
    # на позицию i.
    allocation = [
        [0] * position_count
        for _ in range(accrual_count)
    ]

    # Обрабатываем только разрешённые пары.
    cells = [
        (j, i)
        for j in range(accrual_count)
        for i in allowed[j]
    ]

    remaining_balances = balances.copy()
    remaining_caps = caps.copy()
    best = None

    expiry_order = sorted(
        range(accrual_count),
        key=lambda j: (priorities[j][1], priorities[j][2]),
    )

    def visit(cell_index):
        nonlocal best

        # Все пары обработаны — оцениваем результат.
        if cell_index == len(cells):
            spent = [sum(row) for row in allocation]

            total = sum(spent)
            promo_total = sum(
                spent[j]
                for j in range(accrual_count)
                if priorities[j][0] == 0
            )
            by_expiry = tuple(spent[j] for j in expiry_order)

            score = (total, promo_total, by_expiry)

            if best is None or score > best:
                best = score
            return

        j, i = cells[cell_index]

        # Перебираем все допустимые количества бонусов
        # для этой пары начисление → позиция.
        maximum = min(remaining_balances[j], remaining_caps[i])

        for amount in range(maximum + 1):
            allocation[j][i] = amount
            remaining_balances[j] -= amount
            remaining_caps[i] -= amount

            visit(cell_index + 1)

            remaining_balances[j] += amount
            remaining_caps[i] += amount
            allocation[j][i] = 0

    visit(0)
    return best