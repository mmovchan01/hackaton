#!/usr/bin/env python3
"""Расчёт цен, бонусов, применимости акций и листинга."""
from __future__ import annotations

from datetime import datetime
from service import dsl
from service.cart_optimizer import distribute
from service.fast_listing import ListingIndex, calculate as calculate_fast_listing

MAX_PER_PAGE = 48
MAX_POSITIONS = 50
MAX_ACCRUALS = 50
SORTS = ("payable_asc", "payable_desc", "popularity_desc")
PRICE_BOUNDS = (100_000, 250_000, 500_000)
PRICE_RANGES = ("r1", "r2", "r3", "r4")
FACET_FIELDS = (
    "brand",
    "category",
    "color",
    "size",
    "tag",
    "price_range",
    "has_bonus_discount",
    "bonus_eligible",
)
ATTRIBUTE_FIELDS = ("brand", "category", "color", "size")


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


def normalize_text(value) -> str:
    return " ".join(str(value or "").lower().replace("ё", "е").split())


def price_range_of(payable_kopecks: int) -> str:
    index = sum(payable_kopecks >= bound for bound in PRICE_BOUNDS)
    return PRICE_RANGES[index]


class Dataset:
    """Неизменяемые в рамках версии датасета данные и матрица применимости."""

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
        self.rows: list[dict] = []
        self.index: dict[str, int] = {}
        self.promos: dict[str, dict] = {}
        self.conditions: dict[str, object] = {}
        self.matrix: dict[str, bytearray] = {}

        for position, promo in enumerate(promos):
            field = f"promos[{position}]"
            if not isinstance(promo, dict):
                raise bad("bad_dataset", field, "акция должна быть объектом")
            promo_id = promo.get("id")
            if not isinstance(promo_id, str) or not promo_id:
                raise bad("bad_dataset", f"{field}.id", "непустая строка обязательна")
            if promo_id in self.promos:
                raise bad("bad_dataset", f"{field}.id", "дубликат идентификатора акции")
            # Проверяем даты при загрузке, чтобы некорректная акция не попала в запрос.
            parse_time(promo.get("window_from"), f"{field}.window_from")
            parse_time(promo.get("window_to"), f"{field}.window_to")
            self.promos[promo_id] = promo

        for position, row in enumerate(catalog):
            field = f"catalog[{position}]"
            if not isinstance(row, dict):
                raise bad("bad_dataset", field, "товар должен быть объектом")
            sku = row.get("sku")
            if not isinstance(sku, str) or not sku or sku in self.index:
                raise bad("bad_dataset", f"{field}.sku", f"плохой или повторный sku {sku!r}")
            price = row.get("price_kopecks")
            if not isinstance(price, int) or isinstance(price, bool) or price < 0:
                raise bad("bad_dataset", f"{field}.price_kopecks", "ожидалось целое число >= 0")
            self.index[sku] = len(self.rows)
            self.rows.append(row)

        self.build_matrix()
        # Для экстремальных чисел или нестандартных атрибутов используем
        # эталонный целочисленный Python-путь, а не переполняем int64.
        try:
            self.listing_index = ListingIndex(self)
        except (OverflowError, ValueError, TypeError):
            self.listing_index = None

    @staticmethod
    def product_context(row: dict) -> dict:
        return {
            "ТОВАР.Цена": row.get("price_kopecks"),
            "ТОВАР.Бренд": row.get("brand"),
            "ТОВАР.Категория": row.get("category"),
            "ТОВАР.Цвет": row.get("color"),
            "ТОВАР.Размер": row.get("size"),
            "ТОВАР.Популярность": row.get("popularity"),
        }

    def build_matrix(self) -> None:
        """Разбирает каждое DSL-условие один раз и строит строки promo × SKU."""
        contexts = [self.product_context(row) for row in self.rows]

        for promo_id, promo in self.promos.items():
            try:
                condition = dsl.parse(promo.get("condition"))
            except dsl.DSLParseError as exc:
                raise bad(
                    "bad_dataset",
                    f"promos.{promo_id}.condition",
                    str(exc),
                ) from exc

            self.conditions[promo_id] = condition
            applicable = bytearray(len(self.rows))

            for index, row in enumerate(self.rows):
                if not row.get("active", True):
                    continue
                if condition is None or dsl.evaluate(condition, contexts[index]):
                    applicable[index] = 1

            self.matrix[promo_id] = applicable

    def is_applicable(self, promo_id: str, sku: str) -> bool:
        return bool(self.matrix[promo_id][self.index[sku]])

    def active(self) -> list[dict]:
        return [row for row in self.rows if row.get("active", True)]


class Solver:
    def __init__(self, dataset: Dataset):
        self.dataset = dataset

    # --- служебное ---------------------------------------------------------

    def health(self) -> dict:
        return {
            "status": "ok",
            "dataset_version": self.dataset.version,
            "sku_count": len(self.dataset.rows),
        }

    def reload(self, raw: dict) -> dict:
        # Новый Dataset строит собственные AST и матрицу. Старые данные не переиспользуются.
        try:
            dataset = Dataset(raw)
        except ApiError as exc:
            if exc.code == "bad_time":
                raise bad("bad_dataset", exc.field, exc.message) from exc
            raise
        self.dataset = dataset
        return {
            "dataset_version": dataset.version,
            "sku_count": len(dataset.rows),
            "promo_count": len(dataset.promos),
        }

    # --- общее -------------------------------------------------------------

    def accruals(self, raw, dataset=None) -> list[dict]:
        
        if dataset is None:
            dataset = self.dataset
            
        if not isinstance(raw, list):
            raise bad("bad_accruals", "accruals", "ожидался массив")
        if len(raw) > MAX_ACCRUALS:
            raise bad("bad_accruals", "accruals", f"не больше {MAX_ACCRUALS} начислений")

        seen = set()
        for position, row in enumerate(raw):
            field = f"accruals[{position}]"
            if not isinstance(row, dict):
                raise bad("bad_accruals", field, "начисление должно быть объектом")
            identifier = row.get("id")
            if not isinstance(identifier, str) or not identifier:
                raise bad("bad_accruals", f"{field}.id", "непустая строка обязательна")
            if identifier in seen:
                raise bad("bad_accruals", f"{field}.id", "дубликат идентификатора")
            seen.add(identifier)

            promo_id = row.get("promo_id")

            if not isinstance(promo_id, str) or not promo_id:
                raise bad(
                    "bad_accruals",
                    f"{field}.promo_id",
                    "идентификатор акции должен быть непустой строкой",
                )

            if promo_id not in dataset.promos:
                raise bad(
                    "unknown_promo",
                    f"{field}.promo_id",
                    f"неизвестная акция {promo_id!r}",
                )

            remaining = row.get("remaining_bonuses")
            if not isinstance(remaining, int) or isinstance(remaining, bool) or remaining < 0:
                raise bad("bad_quantity", f"{field}.remaining_bonuses", "целое >= 0")

            parse_time(row.get("expires_at"), f"{field}.expires_at")

        return raw

    def usable_accruals(self, accruals: list[dict], at: datetime, dataset=None) -> list[dict]:
        """Начисления с положительным остатком, действующие в момент at."""
        if dataset is None:
            dataset = self.dataset
        result = []
        for accrual in accruals:
            if accrual["remaining_bonuses"] <= 0:
                continue

            promo = dataset.promos[accrual["promo_id"]]
            expires_at = parse_time(accrual["expires_at"], "expires_at")
            window_from = parse_time(promo["window_from"], "window_from")
            window_to = parse_time(promo["window_to"], "window_to")

            if at <= expires_at and window_from <= at <= window_to:
                result.append(accrual)

        return result

    # --- карточка ----------------------------------------------------------

    def product(self, payload: dict) -> dict:
        dataset = self.dataset
        at = parse_time(payload.get("at"), "at")
        accruals = self.accruals(payload.get("accruals", []), dataset)

        sku = payload.get("sku")
        if not isinstance(sku, str) or sku not in dataset.index:
            raise bad("unknown_sku", "sku", f"нет товара {sku!r}")

        row = dataset.rows[dataset.index[sku]]
        if not row.get("active", True):
            raise bad("unknown_sku", "sku", f"товар {sku!r} неактивен")

        price = int(row["price_kopecks"])
        cap = cap_of(price)
        active_accruals = []
        reasons = []

        for accrual in accruals:
            promo = dataset.promos[accrual["promo_id"]]
            expires_at = parse_time(accrual["expires_at"], "expires_at")
            window_from = parse_time(promo["window_from"], "window_from")
            window_to = parse_time(promo["window_to"], "window_to")

            if accrual["remaining_bonuses"] == 0:
                continue

            if at > expires_at:
                reasons.append({"accrual_id": accrual["id"], "code": "EXPIRED"})
                continue

            if not (window_from <= at <= window_to):
                reasons.append({"accrual_id": accrual["id"], "code": "WINDOW_CLOSED"})
                continue

            if not dataset.is_applicable(accrual["promo_id"], sku):
                reasons.append({"accrual_id": accrual["id"], "code": "NOT_APPLICABLE"})
                continue

            active_accruals.append(accrual)

        # Специальные начисления идут раньше общих; затем срок и ID.
        active_accruals.sort(
            key=lambda accrual: (
                dataset.conditions[accrual["promo_id"]] is None,
                parse_time(accrual["expires_at"], "expires_at"),
                accrual["id"],
            )
        )

        discount = 0
        allocation = []

        for accrual in active_accruals:
            remaining = accrual["remaining_bonuses"]
            spent = min(remaining, cap - discount)

            if spent > 0:
                allocation.append({
                    "accrual_id": accrual["id"],
                    "bonuses": spent,
                })
                discount += spent

            if spent < remaining:
                reasons.append({"accrual_id": accrual["id"], "code": "CAP_REACHED"})

        payable = price - discount * 100
        reasons.sort(key=lambda reason: reason["accrual_id"])

        return {
            "dataset_version": dataset.version,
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
        dataset = self.dataset    
        at = parse_time(payload.get("at"), "at")
        accruals = self.accruals(payload.get("accruals", []), dataset)

        raw_positions = payload.get("positions")
        if not isinstance(raw_positions, list) or not raw_positions:
            raise bad("bad_quantity", "positions", "корзина не может быть пустой")

        merged: dict[str, int] = {}
        for position, row in enumerate(raw_positions):
            field = f"positions[{position}]"
            if not isinstance(row, dict):
                raise bad("bad_quantity", field, "позиция должна быть объектом")

            sku = row.get("sku")
            if not isinstance(sku, str) or sku not in dataset.index:
                raise bad("unknown_sku", f"{field}.sku", f"нет товара {sku!r}")

            if not dataset.rows[dataset.index[sku]].get("active", True):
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
            row = dataset.rows[dataset.index[sku]]
            cost = int(row["price_kopecks"]) * merged[sku]
            total_cost += cost
            positions.append({
                "sku": sku,
                "qty": merged[sku],
                "cost_kopecks": cost,
                "cap_bonuses": cap_of(cost),
                "discount_bonuses": 0,
                "payable_kopecks": cost,
                "spends": [],
            })

        eligible_accruals = []
        for accrual in accruals:
            if accrual["remaining_bonuses"] == 0:
                continue

            promo = dataset.promos[accrual["promo_id"]]
            expires_at = parse_time(accrual["expires_at"], "expires_at")
            window_from = parse_time(promo["window_from"], "window_from")
            window_to = parse_time(promo["window_to"], "window_to")

            if at > expires_at or not (window_from <= at <= window_to):
                continue

            eligible_positions = [
                index
                for index, position in enumerate(positions)
                if dataset.is_applicable(accrual["promo_id"], position["sku"])
            ]

            eligible_accruals.append({
                "accrual": accrual,
                "position_indexes": eligible_positions,
            })

        caps = [position["cap_bonuses"] for position in positions]
        balances = [
            item["accrual"]["remaining_bonuses"]
            for item in eligible_accruals
        ]
        allowed = [
            item["position_indexes"]
            for item in eligible_accruals
        ]

        priorities = []
        for item in eligible_accruals:
            accrual = item["accrual"]
            promo_id = accrual["promo_id"]
            bonus_type = 1 if dataset.conditions[promo_id] is None else 0
            priorities.append((
                bonus_type,
                parse_time(accrual["expires_at"], "expires_at"),
                accrual["id"],
            ))

        result = distribute(caps, balances, allowed, priorities)
        spent_by_id = {accrual["id"]: 0 for accrual in accruals}

        for j, item in enumerate(eligible_accruals):
            accrual = item["accrual"]
            for i, spent in enumerate(result[j]):
                if spent <= 0:
                    continue

                positions[i]["discount_bonuses"] += spent
                positions[i]["spends"].append({
                    "accrual_id": accrual["id"],
                    "bonuses": spent,
                })
                spent_by_id[accrual["id"]] += spent

        accrual_by_id = {accrual["id"]: accrual for accrual in accruals}
        for position in positions:
            position["payable_kopecks"] = (
                position["cost_kopecks"] - 100 * position["discount_bonuses"]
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

        allowed_by_id = {
            item["accrual"]["id"]: item["position_indexes"]
            for item in eligible_accruals
        }

        remainders = []
        reasons = []
        for accrual in sorted(accruals, key=lambda item: item["id"]):
            accrual_id = accrual["id"]
            before = accrual["remaining_bonuses"]
            after = before - spent_by_id[accrual_id]

            remainders.append({
                "accrual_id": accrual_id,
                "before": before,
                "after": after,
            })

            if after == 0:
                continue

            promo = dataset.promos[accrual["promo_id"]]
            expires_at = parse_time(accrual["expires_at"], "expires_at")
            window_from = parse_time(promo["window_from"], "window_from")
            window_to = parse_time(promo["window_to"], "window_to")

            if at > expires_at:
                code = "EXPIRED"
            elif not (window_from <= at <= window_to):
                code = "WINDOW_CLOSED"
            elif not allowed_by_id.get(accrual_id):
                code = "NOT_APPLICABLE"
            else:
                code = "CAP_REACHED"

            reasons.append({"accrual_id": accrual_id, "code": code})

        return {
            "dataset_version": dataset.version,
            "positions": positions,
            "total_cost_kopecks": total_cost,
            "total_discount_bonuses": total_discount,
            "total_payable_kopecks": total_payable,
            "remainders": remainders,
            "reasons": reasons,
        }

    # --- листинг -----------------------------------------------------------

    def listing(self, payload: dict) -> dict:
        dataset = self.dataset
        at = parse_time(payload.get("at"), "at")
        accruals = self.accruals(payload.get("accruals", []), dataset)

        sort = payload.get("sort", "payable_asc")
        if sort not in SORTS:
            raise bad("bad_sort", "sort", f"ожидается одно из {', '.join(SORTS)}")

        page = payload.get("page", 1)
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            raise bad("bad_page", "page", "целое >= 1")

        per_page = payload.get("per_page", MAX_PER_PAGE)
        if (
            not isinstance(per_page, int)
            or isinstance(per_page, bool)
            or not 1 <= per_page <= MAX_PER_PAGE
        ):
            raise bad("bad_page", "per_page", f"целое 1..{MAX_PER_PAGE}")

        filters = payload.get("filters", {})
        if not isinstance(filters, dict):
            raise bad("bad_filter", "filters", "ожидался объект")

        for field, values in filters.items():
            if field not in FACET_FIELDS:
                raise bad("bad_filter", f"filters.{field}", "неизвестное поле фильтра")
            if not isinstance(values, list):
                raise bad("bad_filter", f"filters.{field}", "ожидался массив")

            if field == "price_range":
                for value in values:
                    if not isinstance(value, str) or value not in PRICE_RANGES:
                        raise bad(
                            "bad_filter",
                            "filters.price_range",
                            f"ожидается одно из {', '.join(PRICE_RANGES)}",
                        )
            elif field in ("has_bonus_discount", "bonus_eligible"):
                for value in values:
                    if not isinstance(value, bool):
                        raise bad("bad_filter", f"filters.{field}", "ожидались true/false")
            elif field in ATTRIBUTE_FIELDS + ("tag",):
                for value in values:
                    if not isinstance(value, str):
                        raise bad("bad_filter", f"filters.{field}", "ожидались строки")

        query = payload.get("q", "")
        if not isinstance(query, str):
            raise bad("bad_query", "q", "ожидалась строка")
        tokens = normalize_text(query).split()

        # Временные проверки выполняются для начислений конкретного клиента.
        usable = self.usable_accruals(accruals, at, dataset)

        # Ускоренный путь использует индекс текущей версии датасета.
        # Инструментированные/переопределённые методы остаются на Python-пути.
        if dataset.listing_index is not None and "is_applicable" not in dataset.__dict__:
            try:
                return calculate_fast_listing(
                    dataset.listing_index, dataset, usable, tokens, filters,
                    sort, page, per_page,
                )
            except OverflowError:
                pass  # Без потери точности перейти к Python int.

        # Цены вычисляются для всего активного каталога до фильтров,
        # фасетов, сортировки и пагинации.
        products = []
        for row in dataset.active():
            if tokens and not all(token in normalize_text(row.get("title", "")) for token in tokens):
                continue
            sku = row["sku"]
            base = int(row["price_kopecks"])
            cap = cap_of(base)

            applicable = [
                accrual
                for accrual in usable
                if dataset.is_applicable(accrual["promo_id"], sku)
            ]

            available = sum(
                accrual["remaining_bonuses"] for accrual in applicable
            )
            discount = min(cap, available)
            payable = base - discount * 100

            products.append({
                "row": row,
                "sku": sku,
                "base_kopecks": base,
                "cap_bonuses": cap,
                "discount_bonuses": discount,
                "payable_kopecks": payable,
                "has_bonus_discount": discount > 0,
                "bonus_eligible": bool(applicable),
                "price_range": price_range_of(payable),
            })

        def matches_query(product: dict) -> bool:
            title = normalize_text(product["row"].get("title", ""))
            return all(token in title for token in tokens)

        def matches_one_filter(product: dict, field: str, values: list) -> bool:
            if not values:
                return True

            row = product["row"]
            if field in ATTRIBUTE_FIELDS:
                return row.get(field) in values
            if field == "tag":
                tags = set(row.get("tags") or [])
                return any(tag in tags for tag in values)
            if field == "price_range":
                return product["price_range"] in values
            if field == "has_bonus_discount":
                return product["has_bonus_discount"] in values
            if field == "bonus_eligible":
                return product["bonus_eligible"] in values
            return True

        def matches_filters(product: dict, excluded_field: str | None = None) -> bool:
            for field, values in filters.items():
                if field == excluded_field or not values:
                    continue
                if not matches_one_filter(product, field, values):
                    return False
            return True

        # Поиск вычисляется один раз; фасеты используют тот же набор.
        searched = products
        filtered = [product for product in searched if matches_filters(product)]

        if sort == "payable_asc":
            filtered.sort(key=lambda product: (
                product["payable_kopecks"],
                product["sku"],
            ))
        elif sort == "payable_desc":
            filtered.sort(key=lambda product: (
                -product["payable_kopecks"],
                product["sku"],
            ))
        else:
            filtered.sort(key=lambda product: (
                -int(product["row"].get("popularity", 0) or 0),
                product["sku"],
            ))

        def count_facet(field: str, subset: list[dict]) -> dict[str, int]:
            counts: dict[str, int] = {}

            if field in ATTRIBUTE_FIELDS:
                for product in subset:
                    value = product["row"].get(field)
                    if value is not None:
                        key = str(value)
                        counts[key] = counts.get(key, 0) + 1

            elif field == "tag":
                for product in subset:
                    # Один товар учитывается один раз для каждого своего тега.
                    for tag in set(product["row"].get("tags") or []):
                        key = str(tag)
                        counts[key] = counts.get(key, 0) + 1

            elif field == "price_range":
                counts = {value: 0 for value in PRICE_RANGES}
                for product in subset:
                    value = product["price_range"]
                    counts[value] += 1

            elif field == "has_bonus_discount":
                counts = {"false": 0, "true": 0}
                for product in subset:
                    key = str(product["has_bonus_discount"]).lower()
                    counts[key] += 1

            elif field == "bonus_eligible":
                counts = {"false": 0, "true": 0}
                for product in subset:
                    key = str(product["bonus_eligible"]).lower()
                    counts[key] += 1

            return counts

        # Вычисляем наборы self-excluding фасетов за один проход.
        # Товар с одним несовпадающим фильтром участвует только в
        # фасете этого поля; с двумя несовпадениями — ни в одном.
        active_filters = [(field, values) for field, values in filters.items() if values]
        if not active_filters:
            subsets = {field: searched for field in FACET_FIELDS}
        else:
            subsets = {field: [] for field in FACET_FIELDS}
            for product in searched:
                failed = [field for field, values in active_filters
                          if not matches_one_filter(product, field, values)]
                if not failed:
                    for field in FACET_FIELDS:
                        subsets[field].append(product)
                elif len(failed) == 1:
                    subsets[failed[0]].append(product)

        facets = {}
        for field in FACET_FIELDS:
            counts = count_facet(field, subsets[field])
            selected = filters.get(field) or []
            selected_keys = [
                str(value).lower() if isinstance(value, bool) else str(value)
                for value in selected
            ]

            facet_values = {
                value: count
                for value, count in counts.items()
                if count > 0 or value in selected_keys
            }
            for value in selected_keys:
                facet_values.setdefault(value, 0)

            if field == "price_range":
                ordered_keys = [value for value in PRICE_RANGES if value in facet_values]
            elif field in ("has_bonus_discount", "bonus_eligible"):
                ordered_keys = [
                    value for value in ("false", "true") if value in facet_values
                ]
            else:
                ordered_keys = sorted(facet_values)

            facets[field] = {
                value: facet_values[value]
                for value in ordered_keys
            }

        start = (page - 1) * per_page
        page_products = filtered[start:start + per_page]

        items = [
            {
                "sku": product["sku"],
                "base_kopecks": product["base_kopecks"],
                "discount_bonuses": product["discount_bonuses"],
                "payable_kopecks": product["payable_kopecks"],
                "has_bonus_discount": product["has_bonus_discount"],
            }
            for product in page_products
        ]

        return {
            "dataset_version": dataset.version,
            "total": len(filtered),
            "page": page,
            "per_page": per_page,
            "sort": sort,
            "items": items,
            "facets": facets,
        }
