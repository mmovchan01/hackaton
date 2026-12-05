from collections import deque


def distribute(caps, balances, allowed, priorities=None):
    """
    Распределить бонусы между позициями.

    caps[i] — лимит позиции i.
    balances[j] — остаток начисления j.
    allowed[j] — индексы подходящих позиций для начисления j.

    priorities[j] — кортеж (тип, срок сгорания, ID):
        тип 0 — акционное начисление;
        тип 1 — общее начисление.

    result[j][i] — сколько бонусов начисления j
    списано на позицию i.
    """
    accrual_count = len(balances)
    position_count = len(caps)

    source = 0
    first_accrual = 1
    first_position = first_accrual + accrual_count
    sink = first_position + position_count
    node_count = sink + 1

    # Без priorities все начисления считаются равными.
    weights = [0] * accrual_count

    if priorities is not None:
        if len(priorities) != accrual_count:
            raise ValueError("Для каждого начисления нужен приоритет")

        # Чем раньше срок и ID, тем выше приоритет на третьем уровне.
        expiry_order = sorted(
            range(accrual_count),
            key=lambda j: (priorities[j][1], priorities[j][2]),
        )

        # Основание больше возможной суммы списанных бонусов.
        base = max(2, sum(balances) + 1)

        # Вес акционных бонусов выше всего третьего уровня вместе.
        promo_weight = base ** accrual_count

        for rank, j in enumerate(expiry_order):
            expiry_weight = base ** (accrual_count - rank - 1)

            if priorities[j][0] == 0:
                weights[j] = promo_weight + expiry_weight
            else:
                weights[j] = expiry_weight

    # Каждая связь: [куда, индекс обратной связи, остаток, стоимость].
    graph = [[] for _ in range(node_count)]

    def add_edge(start, end, capacity, cost):
        forward = [end, len(graph[end]), capacity, cost]
        backward = [start, len(graph[start]), 0, -cost]

        graph[start].append(forward)
        graph[end].append(backward)
        return forward

    # Источник → начисления.
    # Отрицательная стоимость означает предпочтительность списания.
    for j, balance in enumerate(balances):
        add_edge(source, first_accrual + j, balance, -weights[j])

    # Начисления → подходящие позиции.
    allocation_edges = {}

    for j, position_indexes in enumerate(allowed):
        for i in position_indexes:
            capacity = min(balances[j], caps[i])
            edge = add_edge(
                first_accrual + j,
                first_position + i,
                capacity,
                0,
            )
            allocation_edges[(j, i)] = (edge, capacity)

    # Позиции → приёмник.
    for i, cap in enumerate(caps):
        add_edge(first_position + i, sink, cap, 0)

    while True:
        # Ищем путь с минимальной стоимостью.
        # None означает, что до узла пока не нашли путь.
        distance = [None] * node_count
        parent = [None] * node_count
        distance[source] = 0

        # Алгоритм Беллмана — Форда позволяет работать
        # с отрицательными стоимостями связей.
        for _ in range(node_count - 1):
            changed = False

            for current in range(node_count):
                if distance[current] is None:
                    continue

                for edge_index, edge in enumerate(graph[current]):
                    next_node, _, capacity, cost = edge

                    if capacity <= 0:
                        continue

                    new_distance = distance[current] + cost

                    if distance[next_node] is None or new_distance < distance[next_node]:
                        distance[next_node] = new_distance
                        parent[next_node] = (current, edge_index)
                        changed = True

            if not changed:
                break

        # Нет пути — больше бонусов списать нельзя.
        if parent[sink] is None:
            break

        # Находим максимальный объём для найденного пути.
        amount = None
        node = sink

        while node != source:
            previous, edge_index = parent[node]
            edge = graph[previous][edge_index]

            if amount is None:
                amount = edge[2]
            else:
                amount = min(amount, edge[2])

            node = previous

        # Обновляем прямые и обратные связи.
        node = sink

        while node != source:
            previous, edge_index = parent[node]
            edge = graph[previous][edge_index]
            reverse_index = edge[1]

            edge[2] -= amount
            graph[node][reverse_index][2] += amount
            node = previous

    result = [
        [0 for _ in range(position_count)]
        for _ in range(accrual_count)
    ]

    for (j, i), (edge, original_capacity) in allocation_edges.items():
        result[j][i] = original_capacity - edge[2]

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
        
    return result