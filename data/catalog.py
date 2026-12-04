#!/usr/bin/env python3
"""Генератор данных и запросов кейса 3 «Персональные цены».

Даёт воспроизводимый датасет (каталог + акции) и запросы профилей A–E.
Один и тот же seed — один и тот же файл: тесты и анти-чит опираются на это.

Запуск:
    python catalog.py --out data/dataset.json --seed 1
    python catalog.py --profile a --seed 1 --count 2 --print
    python catalog.py --profile c --seed 7 --count 1 --dataset data/dataset.json --out req.json

Зависимости: стандартная библиотека.
"""
from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timedelta, timezone

MSK = timezone(timedelta(hours=3))

BRANDS = [
    "Demix", "Nordway", "Outventure", "Termit", "Haka", "Torx", "Trek Planet",
    "Bask", "Campus", "Craft", "Regatta", "Karrimor", "Salomon", "Merrell",
    "Vauhti", "Stels", "Forward", "Avalon", "Nordway Pro", "Demix Active",
    "Gralsport", "Sportsmaster", "Atom", "Rider",
]
CATEGORIES = {
    "ОБУВЬ": ("Кроссовки", 2500, 12000),
    "ОДЕЖДА": ("Куртка", 1500, 15000),
    "АКСЕССУАРЫ": ("Рюкзак", 300, 4000),
    "ТУРИЗМ": ("Палатка", 1000, 30000),
    "ТРЕНИНГ": ("Гантель", 500, 8000),
    "ПЛАВАНИЕ": ("Плавки", 700, 6000),
    "ЛЫЖИ": ("Лыжи", 3000, 40000),
    "ВЕЛО": ("Велосипед", 5000, 90000),
}
COLORS = ["чёрный", "белый", "серый", "синий", "красный", "зелёный", "бежевый"]
SIZES = ["36", "37", "38", "39", "40", "41", "42", "43", "44", "45", "46",
         "XS", "S", "M", "L", "XL", "XXL", "onesize"]
TAGS = ["бег", "трейл", "зал", "плавание", "лыжи", "вело", "sale", "новинка", "эко"]
MODELS = ["Run", "Trail", "Light", "Pro", "Active", "Terra", "Aqua", "Snow",
          "City", "Sport", "Flex", "Peak", "Nord", "Storm", "Alpha", "Beta"]

WIDE_FROM = "2026-01-01T00:00:00+03:00"
WIDE_TO = "2027-12-31T23:59:59+03:00"


def _price_kopecks(rng: random.Random, low: int, high: int) -> int:
    rubles = rng.randint(low, high)
    kop = rng.choice([0, 0, 0, 50, 90, 99])
    return rubles * 100 + kop


def build_catalog(seed: int, count: int = 15000) -> list[dict]:
    rng = random.Random(seed * 1000003 + 17)
    catalog = []
    for index in range(count):
        category = rng.choice(list(CATEGORIES))
        noun, low, high = CATEGORIES[category]
        brand = rng.choice(BRANDS)
        size = rng.choice(SIZES)
        color = rng.choice(COLORS)
        tags = [tag for tag in TAGS if rng.random() < 0.18]
        catalog.append(
            {
                "sku": f"SKU-{index + 1:05d}",
                "title": f"{noun} {brand} {rng.choice(MODELS)} {color}",
                "price_kopecks": _price_kopecks(rng, low, high),
                "brand": brand,
                "category": category,
                "color": color,
                "size": size,
                "tags": tags,
                "popularity": rng.randint(0, 1000),
                "active": rng.random() > 0.03,
            }
        )
    return catalog


def build_promos(seed: int, count: int = 300) -> list[dict]:
    rng = random.Random(seed * 7919 + 3)
    promos = []
    for index in range(count):
        if index < max(1, count // 15):  # ~7% общих бонусов
            condition = ""
        elif index % 7 == 0:
            brand = rng.choice(BRANDS)
            category = rng.choice(list(CATEGORIES))
            condition = f"(ТОВАР.Бренд = '{brand}') и (ТОВАР.Категория = '{category}')"
        elif index % 7 == 1:
            category = rng.choice(list(CATEGORIES))
            condition = f"ТОВАР.Категория = '{category}'"
        elif index % 7 == 2:
            pair = rng.sample(list(CATEGORIES), 2)
            condition = f"ТОВАР.Категория in ['{pair[0]}', '{pair[1]}']"
        elif index % 7 == 3:
            threshold = rng.choice([1000, 2000, 3000, 5000, 10000]) * 100
            condition = f"ТОВАР.Цена >= {threshold}"
        elif index % 7 == 4:
            condition = f"ТОВАР.Популярность >= {rng.choice([100, 300, 500, 700])}"
        elif index % 7 == 5:
            color = rng.choice(COLORS)
            condition = f"не (ТОВАР.Цвет = '{color}')"
        else:
            size = rng.choice(SIZES)
            condition = f"ТОВАР.Размер = '{size}'"

        if rng.random() < 0.85:
            window_from, window_to = WIDE_FROM, WIDE_TO
        else:
            start = datetime(2026, 1, 1, tzinfo=MSK) + timedelta(days=rng.randint(0, 640))
            length = timedelta(days=rng.randint(5, 60))
            window_from = start.isoformat()
            window_to = (start + length).isoformat()

        promos.append(
            {
                "id": f"P-{index + 1:04d}",
                "name": f"Акция {index + 1}",
                "condition": condition,
                "issue_condition": "" if rng.random() < 0.5 else "ПОКУПКА.Сумма >= 1000",
                "window_from": window_from,
                "window_to": window_to,
            }
        )
    return promos


def build_dataset(seed: int = 1, skus: int = 15000, promos: int = 300) -> dict:
    return {
        "dataset_version": f"seed-{seed}",
        "catalog": build_catalog(seed, skus),
        "promos": build_promos(seed, promos),
    }


def build_accruals(seed: int, promos: list[dict], count: int = 30,
                   at: str = "2026-11-15T12:00:00+03:00") -> list[dict]:
    rng = random.Random(seed * 104729 + 11)
    chosen = rng.sample(range(len(promos)), min(count, len(promos)))
    now = datetime.fromisoformat(at)
    accruals = []
    for number, promo_index in enumerate(chosen, start=1):
        if rng.random() < 0.08:  # часть начислений уже сгорела
            expires = now - timedelta(days=rng.randint(1, 60))
        else:
            expires = now + timedelta(days=rng.randint(5, 400))
        accruals.append(
            {
                "id": f"N{number:02d}",
                "promo_id": promos[promo_index]["id"],
                "remaining_bonuses": rng.choice([20, 50, 90, 150, 300, 500, 800, 1500, 3000]),
                "expires_at": expires.replace(microsecond=0).isoformat(),
                "accrued_at": (now - timedelta(days=rng.randint(1, 300))).date().isoformat(),
            }
        )
    return accruals


def build_request(dataset: dict, profile: str, seed: int,
                  at: str = "2026-11-15T12:00:00+03:00") -> dict:
    rng = random.Random(seed * 31337 + 5)
    catalog = dataset["catalog"]
    active = [row for row in catalog if row["active"]]

    if profile == "a":
        return {
            "at": at,
            "accruals": build_accruals(seed, dataset["promos"], 30, at),
            "filters": {},
            "sort": "payable_asc",
            "page": 1,
            "per_page": 48,
        }
    if profile == "b":
        return {
            "at": at,
            "accruals": build_accruals(seed, dataset["promos"], 50, at),
            "filters": {"category": [rng.choice(list(CATEGORIES))]},
            "sort": rng.choice(["payable_asc", "payable_desc", "popularity_desc"]),
            "page": rng.randint(1, 60),
            "per_page": 48,
        }
    if profile == "c":
        skus = rng.sample(active, 50)
        return {
            "at": at,
            "accruals": build_accruals(seed, dataset["promos"], 50, at),
            "positions": [{"sku": row["sku"], "qty": rng.randint(1, 3)} for row in skus],
        }
    if profile == "d":
        return {
            "at": at,
            "accruals": build_accruals(seed, dataset["promos"], 30, at),
            "sku": rng.choice(active)["sku"],
        }
    if profile == "e":
        noun = CATEGORIES[rng.choice(list(CATEGORIES))][0]
        return {
            "at": at,
            "accruals": build_accruals(seed, dataset["promos"], 30, at),
            "q": f"{noun} {rng.choice(BRANDS)}".lower(),
            "filters": {},
            "sort": "payable_asc",
            "page": rng.randint(1, 20),
            "per_page": 48,
        }
    raise SystemExit(f"неизвестный профиль {profile!r}: ожидается a, b, c, d или e")


def main() -> int:
    helper = argparse.ArgumentParser(description="Генератор данных кейса 3")
    helper.add_argument("--out", help="куда записать датасет")
    helper.add_argument("--dataset", help="прочитать существующий датасет")
    helper.add_argument("--seed", type=int, default=1)
    helper.add_argument("--skus", type=int, default=15000)
    helper.add_argument("--promos", type=int, default=300)
    helper.add_argument("--profile", choices=list("abcde"), help="сгенерировать запрос профиля")
    helper.add_argument("--count", type=int, default=1)
    helper.add_argument("--print", action="store_true", dest="to_stdout")
    args = helper.parse_args()

    if args.dataset:
        with open(args.dataset, encoding="utf-8") as handle:
            dataset = json.load(handle)
    else:
        dataset = build_dataset(args.seed, args.skus, args.promos)

    if args.out and not args.profile:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(dataset, handle, ensure_ascii=False)
        print(f"{args.out}: {len(dataset['catalog'])} SKU, {len(dataset['promos'])} акций")
        return 0

    if not args.profile:
        raise SystemExit("нужен --profile или --out")

    requests = [build_request(dataset, args.profile, args.seed + number) for number in range(args.count)]
    payload = requests[0] if args.count == 1 else requests
    if args.to_stdout or not args.out:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        print(f"{args.out}: {args.count} запрос(ов) профиля {args.profile}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
