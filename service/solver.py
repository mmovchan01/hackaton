#!/usr/bin/env python3
"""Заглушка расчёта кейса 3.

Здесь и только здесь команда пишет ценовую логику. Сейчас сервис отвечает по
контракту, но скидок не считает: все цены базовые, бонусы не применяются.

План работы (подробности — в `case.md`):

1. Валидация запроса и датасета (частично есть ниже).
2. Применимость: скомпилировать `promo.condition` через `service.dsl` и один раз
   на версию датасета посчитать матрицу «акция × SKU» — она не зависит от клиента.
3. Цена одной позиции: `discount = min(cap, Σ остатков применимых начислений)`,
   где `cap = (3 × стоимость) // 1000` (case.md, R3 и §5.1).
4. Корзина: совместный оптимум, поток минимальной стоимости с уровнями 2–3
   (case.md, §5.3). Для одной позиции формула из п. 3 уже точна.
5. Листинг: посчитать цены всех подходящих SKU (не только страницы), затем
   фасеты по цене к оплате, сортировку по `payable` и пагинацию.
6. `reload` и инвалидация: всё, что посчитано по старому датасету, обязано
   пересчитаться (case.md, R18).
"""
from __future__ import annotations

from datetime import datetime
from service import dsl
from service.cart_optimizer import distribute

MAX_PER_PAGE = 48
MAX_POSITIONS = 50
MAX_ACCRUALS = 50
SORTS = ("payable_asc", "payable_desc", "popularity_desc")
PRICE_BOUNDS = (100_000, 250_000, 500_000)
PRICE_RANGES = ("r1", "r2", "r3", "r4")


class ApiError(Exception):
    def __init__(self, status: int, code: str, field: str = "", message: str = ""):
        super().__init__(code)
        self.status = status
        self.code = code
        self.field = field
        self.message = message

    def body(self) -> dict:
        details = [{"field": self.field, "message": self.message}] if self.field or self.message else []
        return {"error": {"code": self.code, "details": details}}


def bad(code: str, field: str = "", message: str = "") -> ApiError:
    return ApiError(400, code, field, message)


def parse_time(value, field: str) -> datetime:
    if not isinstance(value, str):
        raise bad("bad_time", field, "ожидалась строка ISO-8601")
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise bad("bad_time", field, f"неверное время {value!r}") from exc
    if moment.tzinfo is None:
        raise bad("bad_time", field, "нужен часовой пояс")
    return moment


def cap_of(cost_kopecks: int) -> int:
    return 3 * cost_kopecks // 1000


class Dataset:
    def __init__(self, raw: dict):
        if not isinstance(raw, dict):
            raise bad("bad_dataset", "", "датасет должен быть объектом")
        version = raw.get("dataset_version")
        if not isinstance(version, str) or not version:
            raise bad("bad_dataset", "dataset_version", "непустая строка обязательна")
        catalog = raw.get("catalog")
        if not isinstance(catalog, list) or not catalog:
            raise bad("bad_dataset", "catalog", "ожидался непустой массив")
        promos = raw.get("promos")
        if not isinstance(promos, list):
            raise bad("bad_dataset", "promos", "ожидался массив")
        self.version = version
        self.rows = []
        self.index = {}
        self.promos = {promo["id"]: promo for promo in promos}
        for row in catalog:
            sku = row.get("sku")
            if not isinstance(sku, str) or not sku or sku in self.index:
                raise bad("bad_dataset", "catalog", f"плохой или повторный sku {sku!r}")
            self.index[sku] = len(self.rows)
            self.rows.append(row)

    def active(self):
        return [row for row in self.rows if row.get("active", True)]


class Solver:
    def __init__(self, dataset: Dataset):
        self.dataset = dataset

    # --- служебное ---------------------------------------------------------

    def health(self) -> dict:
        return {"status": "ok", "dataset_version": self.dataset.version,
                "sku_count": len(self.dataset.rows)}

    def reload(self, raw: dict) -> dict:
        dataset = Dataset(raw)
        self.dataset = dataset
        return {"dataset_version": dataset.version,
                "sku_count": len(dataset.rows),
                "promo_count": len(dataset.promos)}

    # --- общее -------------------------------------------------------------

    def accruals(self, raw) -> list[dict]:
        if raw is None:
            raw = []
        if not isinstance(raw, list):
            raise bad("bad_accruals", "accruals", "ожидался массив")
        if len(raw) > MAX_ACCRUALS:
            raise bad("bad_accruals", "accruals", f"не больше {MAX_ACCRUALS} начислений")
        seen = set()
        for position, row in enumerate(raw):
            field = f"accruals[{position}]"
            identifier = row.get("id")
            if not isinstance(identifier, str) or not identifier:
                raise bad("bad_accruals", f"{field}.id", "непустая строка обязательна")
            if identifier in seen:
                raise bad("bad_accruals", f"{field}.id", "дубликат идентификатора")
            seen.add(identifier)
            if row.get("promo_id") not in self.dataset.promos:
                raise bad("unknown_promo", f"{field}.promo_id",
                          f"неизвестная акция {row.get('promo_id')!r}")
            remaining = row.get("remaining_bonuses")
            if not isinstance(remaining, int) or isinstance(remaining, bool) or remaining < 0:
                raise bad("bad_quantity", f"{field}.remaining_bonuses", "целое >= 0")
            parse_time(row.get("expires_at"), f"{field}.expires_at")
        return raw

    # --- карточка ----------------------------------------------------------

    def product(self, payload: dict) -> dict:
        at = parse_time(payload.get("at"), "at") # Сохраняем время и начисления
        accruals = self.accruals(payload.get("accruals"))
        sku = payload.get("sku")
        if not isinstance(sku, str) or sku not in self.dataset.index:
            raise bad("unknown_sku", "sku", f"нет товара {sku!r}")
        row = self.dataset.rows[self.dataset.index[sku]]
        if not row.get("active", True):
            raise bad("unknown_sku", "sku", f"товар {sku!r} неактивен")
        price = int(row["price_kopecks"])
        cap = cap_of(price)
        product_context = {
            "ТОВАР.Цена": row.get("price_kopecks"),
            "ТОВАР.Бренд": row.get("brand"),
            "ТОВАР.Категория": row.get("category"),
            "ТОВАР.Цвет": row.get("color"),
            "ТОВАР.Размер": row.get("size"),
            "ТОВАР.Популярность": row.get("popularity"),
        }
        # Сюда собираем начислениея, подходящие по сроку
        active_accruals = []
        # Сюда записываем причины, не использования бонусов
        reasons = []

        for accrual in accruals:
            # Поиск акции к которой относится начисление
            promo = self.dataset.promos[accrual["promo_id"]]
            
            # Превращаем строки дат в объекты
            expires_at = parse_time(accrual["expires_at"], "expires_at")
            window_from = parse_time(promo["window_from"], "window_from")
            window_to = parse_time(promo["window_to"], "window_to")

            # Если остатка нет, использовать начисление невозможно
            if accrual["remaining_bonuses"] == 0:
                continue

            # Проверка не сгорели ли бонусы
            if at > expires_at:
                reasons.append({
                    "accrual_id": accrual["id"],
                    "code": "EXPIRED",
                })
                continue

            # Затем проверяем, действует ли акция
            if not (window_from <= at <= window_to):
                reasons.append({
                    "accrual_id": accrual["id"],
                    "code": "WINDOW_CLOSED",
                })
                continue
            # Разбираем условие применимости акции.
            condition = dsl.parse(promo["condition"])

            # Если условие есть и товар ему не соответствует —
            # бонусы для этого товара использовать нельзя.
            if condition is not None and not dsl.evaluate(condition, product_context):
                reasons.append({
                    "accrual_id": accrual["id"],
                    "code": "NOT_APPLICABLE",
                })
                continue

            # Начисление прошло проверку сроков и подходит товару.
            active_accruals.append(accrual)
        active_accruals.sort(
            key=lambda accrual: (
                not bool(self.dataset.promos[accrual["promo_id"]]["condition"].strip()),
                parse_time(accrual["expires_at"], "expires_at"),
                accrual["id"],
            )
        )
        # Сколько бонусов уже списали.
        discount = 0

        # Из каких начислений и сколько списали.
        allocation = []

        for accrual in active_accruals:
            remaining = accrual["remaining_bonuses"]

            # Сколько ещё можно списать до достижения лимита товара.
            available_cap = cap - discount

            # Нельзя списать больше остатка или больше оставшегося лимита.
            spent = min(remaining, available_cap)

            if spent > 0:
                allocation.append({
                    "accrual_id": accrual["id"],
                    "bonuses": spent,
                })
                discount += spent

            # Если бонусы остались, значит лимит товара достигнут.
            if spent < remaining:
                reasons.append({
                    "accrual_id": accrual["id"],
                    "code": "CAP_REACHED",
                })

        payable = price - discount * 100

        # По условию причины возвращаются по возрастанию ID начисления.
        reasons.sort(key=lambda reason: reason["accrual_id"])
        # TODO: применить бонусы по case.md §5.1 и вернуть allocation/reasons
        return {
            "dataset_version": self.dataset.version,
            "sku": sku,
            "base_kopecks": price,
            "qty": 1,
            "cap_bonuses": cap,
            "discount_bonuses": discount,
            "payable_kopecks": payable,
            "allocation": allocation,
            "reasons": reasons,
        }

    # --- корзина -----------------------------------------------------------

    def cart(self, payload: dict) -> dict:
        at = parse_time(payload.get("at"), "at")
        accruals = self.accruals(payload.get("accruals"))
        raw_positions = payload.get("positions")
        if not isinstance(raw_positions, list) or not raw_positions:
            raise bad("bad_quantity", "positions", "корзина не может быть пустой")
        merged: dict[str, int] = {}
        for position, row in enumerate(raw_positions):
            field = f"positions[{position}]"
            sku = row.get("sku")
            if not isinstance(sku, str) or sku not in self.dataset.index:
                raise bad("unknown_sku", f"{field}.sku", f"нет товара {sku!r}")
            if not self.dataset.rows[self.dataset.index[sku]].get("active", True):
                raise bad("unknown_sku", f"{field}.sku", f"товар {sku!r} неактивен")
            qty = row.get("qty")
            if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
                raise bad("bad_quantity", f"{field}.qty", "целое >= 1")
            merged[sku] = merged.get(sku, 0) + qty
        if len(merged) > MAX_POSITIONS:
            raise bad("bad_quantity", "positions", f"не больше {MAX_POSITIONS} позиций")

        positions = []
        total_cost = 0
        for sku in sorted(merged):
            row = self.dataset.rows[self.dataset.index[sku]]
            cost = int(row["price_kopecks"]) * merged[sku]
            total_cost += cost
            positions.append({
                "sku": sku,
                "qty": merged[sku],
                "cost_kopecks": cost,
                "cap_bonuses": cap_of(cost),
                "discount_bonuses": 0,  # TODO: распределить бонусы совместно
                "payable_kopecks": cost,
                "spends": [],
            })
        # Начисления, действующие по времени, и подходящие для них позиции.
        eligible_accruals = []

        for accrual in accruals:
            # Если бонусов нет, распределять нечего.
            if accrual["remaining_bonuses"] == 0:
                continue

            # Находим акцию, связанную с начислением.
            promo = self.dataset.promos[accrual["promo_id"]]

            # Преобразуем даты из строк в объекты времени.
            expires_at = parse_time(accrual["expires_at"], "expires_at")
            window_from = parse_time(promo["window_from"], "window_from")
            window_to = parse_time(promo["window_to"], "window_to")

            # Не используем бонусы, если они сгорели.
            if at > expires_at:
                continue

            # Не используем бонусы, если акция сейчас не действует.
            if not (window_from <= at <= window_to):
                continue

            # Разбираем условие акции.
            condition = dsl.parse(promo["condition"])

            # Номера позиций корзины, к которым подходит начисление.
            eligible_positions = []

            for index, position in enumerate(positions):
                # Находим данные товара в каталоге.
                row = self.dataset.rows[self.dataset.index[position["sku"]]]

                product_context = {
                    "ТОВАР.Цена": row.get("price_kopecks"),
                    "ТОВАР.Бренд": row.get("brand"),
                    "ТОВАР.Категория": row.get("category"),
                    "ТОВАР.Цвет": row.get("color"),
                    "ТОВАР.Размер": row.get("size"),
                    "ТОВАР.Популярность": row.get("popularity"),
                }

                # Пустое условие — общие бонусы, подходящие всем товарам.
                if condition is None or dsl.evaluate(condition, product_context):
                    eligible_positions.append(index)

            eligible_accruals.append({
                "accrual": accrual,
                "position_indexes": eligible_positions,
            })

        # Лимит скидки каждой позиции корзины.
        caps = [position["cap_bonuses"] for position in positions]

        # Остаток каждого действующего начисления.
        balances = [
            item["accrual"]["remaining_bonuses"]
            for item in eligible_accruals
        ]

        # К каким позициям подходит каждое начисление.
        allowed = [
            item["position_indexes"]
            for item in eligible_accruals
        ]

        # Приоритет каждого начисления.
        priorities = []

        for item in eligible_accruals:
            accrual = item["accrual"]
            promo = self.dataset.promos[accrual["promo_id"]]

            # 0 — акционное начисление, 1 — общее.
            bonus_type = 0 if promo["condition"].strip() else 1

            priorities.append((
                bonus_type,
                parse_time(accrual["expires_at"], "expires_at"),
                accrual["id"],
            ))

        # result[j][i] — сколько бонусов начисления j
        # списано на позицию i.
        result = distribute(caps, balances, allowed, priorities)

        # Запоминаем, сколько списано с каждого начисления.
        spent_by_id = {accrual["id"]: 0 for accrual in accruals}

        for j, item in enumerate(eligible_accruals):
            accrual = item["accrual"]

            for i, spent in enumerate(result[j]):
                if spent == 0:
                    continue

                positions[i]["discount_bonuses"] += spent
                positions[i]["spends"].append({
                    "accrual_id": accrual["id"],
                    "bonuses": spent,
                })
                spent_by_id[accrual["id"]] += spent

        # Обновляем цену каждой позиции.
        # Списания в каждой позиции сортируются по сроку и ID.
        accrual_by_id = {accrual["id"]: accrual for accrual in accruals}

        for position in positions:
            position["payable_kopecks"] = (
                position["cost_kopecks"]
                - 100 * position["discount_bonuses"]
            )

            position["spends"].sort(
                key=lambda spend: (
                    parse_time(
                        accrual_by_id[spend["accrual_id"]]["expires_at"],
                        "expires_at",
                    ),
                    spend["accrual_id"],
                )
            )

        total_discount = sum(
            position["discount_bonuses"] for position in positions
        )
        total_payable = total_cost - 100 * total_discount

        # Для каждого действующего начисления запоминаем,
        # к каким позициям оно подходит.
        allowed_by_id = {
            item["accrual"]["id"]: item["position_indexes"]
            for item in eligible_accruals
        }

        remainders = []
        reasons = []

        # Сортируем по ID, как требует контракт.
        for accrual in sorted(accruals, key=lambda item: item["id"]):
            accrual_id = accrual["id"]
            before = accrual["remaining_bonuses"]
            after = before - spent_by_id[accrual_id]

            remainders.append({
                "accrual_id": accrual_id,
                "before": before,
                "after": after,
            })

            # Если остатка нет, причину указывать не нужно.
            if after == 0:
                continue

            promo = self.dataset.promos[accrual["promo_id"]]
            expires_at = parse_time(accrual["expires_at"], "expires_at")
            window_from = parse_time(promo["window_from"], "window_from")
            window_to = parse_time(promo["window_to"], "window_to")

            # Причины проверяем строго в порядке из case.md.
            if at > expires_at:
                code = "EXPIRED"
            elif not (window_from <= at <= window_to):
                code = "WINDOW_CLOSED"
            elif not allowed_by_id.get(accrual_id):
                code = "NOT_APPLICABLE"
            else:
                code = "CAP_REACHED"

            reasons.append({
                "accrual_id": accrual_id,
                "code": code,
            })

        return {
            "dataset_version": self.dataset.version,
            "positions": positions,
            "total_cost_kopecks": total_cost,
            "total_discount_bonuses": total_discount,
            "total_payable_kopecks": total_payable,
            "remainders": remainders,
            "reasons": reasons,
        }

    # --- листинг -----------------------------------------------------------

    def listing(self, payload: dict) -> dict:
        parse_time(payload.get("at"), "at")
        self.accruals(payload.get("accruals"))
        sort = payload.get("sort", "payable_asc")
        if sort not in SORTS:
            raise bad("bad_sort", "sort", f"ожидается одно из {', '.join(SORTS)}")
        page = payload.get("page", 1)
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            raise bad("bad_page", "page", "целое >= 1")
        per_page = payload.get("per_page", MAX_PER_PAGE)
        if not isinstance(per_page, int) or isinstance(per_page, bool) or not 1 <= per_page <= MAX_PER_PAGE:
            raise bad("bad_page", "per_page", f"целое 1..{MAX_PER_PAGE}")
        filters = payload.get("filters") or {}
        if not isinstance(filters, dict):
            raise bad("bad_filter", "filters", "ожидался объект")

        known = {"brand", "category", "color", "size", "tag", "price_range",
                 "has_bonus_discount", "bonus_eligible"}
        for field, values in filters.items():
            if field not in known:
                raise bad("bad_filter", f"filters.{field}", "неизвестное поле фильтра")
            if not isinstance(values, list):
                raise bad("bad_filter", f"filters.{field}", "ожидался массив")
            if field == "price_range":
                for value in values:
                    if value not in PRICE_RANGES:
                        raise bad("bad_filter", "filters.price_range",
                                  f"ожидается одно из {', '.join(PRICE_RANGES)}")
            if field in ("has_bonus_discount", "bonus_eligible"):
                for value in values:
                    if not isinstance(value, bool):
                        raise bad("bad_filter", f"filters.{field}", "ожидались true/false")
            if field in ("brand", "category", "color", "size", "tag"):
                for value in values:
                    if not isinstance(value, str):
                        raise bad("bad_filter", f"filters.{field}", "ожидались строки")

        tokens = " ".join(str(payload.get("q") or "").lower().replace("ё", "е").split()).split()

        def matches(row: dict) -> bool:
            title = " ".join(str(row.get("title", "")).lower().replace("ё", "е").split())
            if any(token not in title for token in tokens):
                return False
            for field, values in filters.items():
                if not values:
                    continue
                if field in ("brand", "category", "color", "size"):
                    if row.get(field) not in values:
                        return False
                elif field == "tag":
                    if not any(tag in values for tag in (row.get("tags") or [])):
                        return False
                elif field == "price_range":  # TODO: по цене к оплате, а не по базовой
                    price = int(row["price_kopecks"])
                    inside = False
                    for value in values:
                        index = PRICE_RANGES.index(value)
                        low, high = ((0, 99_999), (100_000, 249_999),
                                     (250_000, 499_999), (500_000, 10 ** 12))[index]
                        inside = inside or low <= price <= high
                    if not inside:
                        return False
                else:
                    return False
            return True

        rows = [row for row in self.dataset.active() if matches(row)]

        def item(row: dict) -> dict:
            price = int(row["price_kopecks"])
            return {"sku": row["sku"], "base_kopecks": price, "discount_bonuses": 0,
                    "payable_kopecks": price, "has_bonus_discount": False}

        if sort == "payable_asc":
            rows.sort(key=lambda row: (int(row["price_kopecks"]), row["sku"]))
        elif sort == "payable_desc":
            rows.sort(key=lambda row: (-int(row["price_kopecks"]), row["sku"]))
        else:
            rows.sort(key=lambda row: (-int(row.get("popularity", 0)), row["sku"]))

        def counts(field: str, subset: list[dict]) -> dict[str, int]:
            result: dict[str, int] = {}
            if field in ("brand", "category", "color", "size"):
                for row in subset:
                    result[str(row.get(field))] = result.get(str(row.get(field)), 0) + 1
            elif field == "tag":
                for row in subset:
                    for tag in row.get("tags") or []:
                        result[tag] = result.get(tag, 0) + 1
            elif field == "price_range":  # TODO: по цене к оплате
                result = {value: 0 for value in PRICE_RANGES}
                for row in subset:
                    price = int(row["price_kopecks"])
                    index = 0 if price < 100_000 else 1 if price < 250_000 else 2 if price < 500_000 else 3
                    result[PRICE_RANGES[index]] += 1
            else:
                result = {"false": len(subset)}
            return result

        facets = {}
        for field in known:
            without = {other: values for other, values in filters.items() if other != field}
            subset = [row for row in self.dataset.active()
                      if (not tokens or all(token in " ".join(str(row.get("title", "")).lower()
                                                             .replace("ё", "е").split())
                                            for token in tokens))]
            for other, values in without.items():
                if not values:
                    continue
                if other in ("brand", "category", "color", "size"):
                    subset = [row for row in subset if row.get(other) in values]
                elif other == "tag":
                    subset = [row for row in subset if any(tag in values for tag in row.get("tags") or [])]
            counts_field = counts(field, subset)
            chosen = filters.get(field) or []
            chosen = [str(value).lower() if isinstance(value, bool) else value for value in chosen]
            kept = {value: number for value, number in counts_field.items()
                    if number > 0 or value in chosen}
            for value in chosen:
                kept.setdefault(value, 0)
            facets[field] = kept

        start = (page - 1) * per_page
        return {
            "dataset_version": self.dataset.version,
            "total": len(rows),
            "page": page,
            "per_page": per_page,
            "sort": sort,
            "items": [item(row) for row in rows[start : start + per_page]],
            "facets": facets,
        }
