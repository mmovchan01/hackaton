#!/usr/bin/env python3
"""Чекер кейса 3: гоняет тесты против сервиса команды.

    python tests/run.py --base-url http://localhost:8080
    python tests/run.py --base-url http://localhost:8080 --tests tests/hidden   # только у жюри
    python tests/run.py --base-url http://localhost:8080 --only 01 --verbose

Формат файла теста:

    {"name": "01-product-basic",
     "cases": [
        {"kind": "product", "request": {...}, "expected": {...}},
        {"reload": {...датасет...}},
        {"kind": "cart", "request": {...}, "expected": {"http": 400, "error_code": "bad_time"}}
     ],
     "restore": true}

`expected` сравнивается как подмножество: лишние поля в ответе допустимы.
Зависимости: стандартная библиотека.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SINGLE_FIELDS = ("brand", "category", "color", "size", "price_range",
                 "has_bonus_discount", "bonus_eligible")


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------


def post(base_url: str, path: str, payload: dict, timeout: float) -> tuple[int, dict]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        base_url.rstrip("/") + path, data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw) if raw else {}
        except ValueError:
            return exc.code, {"raw": raw[:200]}


# --------------------------------------------------------------------------
# Сравнение
# --------------------------------------------------------------------------


def subset(expected, actual) -> bool:
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        for key, value in expected.items():
            if key.endswith("_prefix"):  # первые N элементов списка
                field = key[: -len("_prefix")]
                if not isinstance(actual.get(field), list):
                    return False
                if len(actual[field]) < len(value):
                    return False
                if not subset(value, actual[field][: len(value)]):
                    return False
                continue
            if key not in actual or not subset(value, actual[key]):
                return False
        return True
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(expected) != len(actual):
            return False
        return all(subset(left, right) for left, right in zip(expected, actual))
    return expected == actual


def consistency(kind: str, body: dict, request: dict) -> list[str]:
    problems: list[str] = []
    if kind == "product":
        base = body.get("base_kopecks")
        discount = body.get("discount_bonuses")
        payable = body.get("payable_kopecks")
        cap = body.get("cap_bonuses")
        if None in (base, discount, payable, cap):
            return ["product: нет обязательных полей"]
        if payable != base - 100 * discount:
            problems.append("product: payable != base - 100*discount")
        if not 0 <= discount <= cap:
            problems.append("product: 0 <= discount <= cap нарушено")
    elif kind == "cart":
        total_cost = body.get("total_cost_kopecks")
        total_discount = body.get("total_discount_bonuses")
        total_payable = body.get("total_payable_kopecks")
        positions = body.get("positions") or []
        if None in (total_cost, total_discount, total_payable):
            return ["cart: нет итоговых полей"]
        if total_payable != total_cost - 100 * total_discount:
            problems.append("cart: total_payable != total_cost - 100*total_discount")
        if sum(position.get("discount_bonuses", 0) for position in positions) != total_discount:
            problems.append("cart: сумма скидок по позициям != общей")
        for position in positions:
            if not 0 <= position.get("discount_bonuses", 0) <= position.get("cap_bonuses", 0):
                problems.append(f"cart: скидка вне лимита у {position.get('sku')}")
            if position.get("payable_kopecks") != position.get("cost_kopecks", 0) - 100 * position.get("discount_bonuses", 0):
                problems.append(f"cart: payable != cost - 100*discount у {position.get('sku')}")
        if sum(position.get("cost_kopecks", 0) for position in positions) != total_cost:
            problems.append("cart: сумма cost_kopecks != total_cost")
    elif kind == "listing":
        items = body.get("items")
        facets = body.get("facets")
        total = body.get("total")
        if items is None or facets is None or total is None:
            return ["listing: нет items/facets/total"]
        if len(items) > (body.get("per_page") or 0) > 0:
            problems.append("listing: товаров больше per_page")
        applied = set((request.get("filters") or {}).keys())
        for field in SINGLE_FIELDS:
            if field == "tag" or field in applied:
                continue  # фасет self-excluding: сумма != total при своём фильтре
            if field in facets and sum(facets[field].values()) != total:
                problems.append(f"listing: сумма фасета {field} != total")
        for item in items:
            if item.get("payable_kopecks") != item.get("base_kopecks", 0) - 100 * item.get("discount_bonuses", 0):
                problems.append(f"listing: payable != base - 100*discount у {item.get('sku')}")
    return problems


def score_case(kind: str, status: int, expected: dict, body: dict,
               request: dict | None = None) -> tuple[float, list[str]]:
    if "error_code" in expected or "http" in expected:
        want_status = expected.get("http", 400)
        want_code = expected.get("error_code")
        actual_code = (body.get("error") or {}).get("code")
        if status != want_status:
            return 0.0, [f"статус {status} вместо {want_status}"]
        if want_code and actual_code != want_code:
            return 0.0, [f"код {actual_code!r} вместо {want_code!r}"]
        return 1.0, []

    if status != 200:
        return 0.0, [f"статус {status}"]

    problems = consistency(kind, body, request or {})
    if problems:
        return 0.0, problems

    if subset(expected, body):
        return 1.0, []

    # частичный зачёт: главное сходится, детали — нет
    if kind == "cart":
        keys = ("total_cost_kopecks", "total_discount_bonuses", "total_payable_kopecks")
        if all(expected.get(key) == body.get(key) for key in keys):
            return 0.5, ["итоги верны, но остатки/причины/позиции расходятся"]
    if kind == "listing":
        if expected.get("total") == body.get("total"):
            expected_items = expected.get("items") or expected.get("items_prefix") or []
            actual_items = body.get("items") or []
            if expected_items and actual_items and subset(expected_items[0], actual_items[0]):
                return 0.5, ["выдача начинается верно, но дальше расходится"]
    if kind == "product":
        if expected.get("payable_kopecks") == body.get("payable_kopecks"):
            return 0.5, ["цена верна, но разбивка или причины расходятся"]
    return 0.0, ["ответ не совпал"]


# --------------------------------------------------------------------------
# Прогон
# --------------------------------------------------------------------------


def load_tests(directory: Path, only: list[str]) -> list[dict]:
    tests = []
    for path in sorted(directory.glob("*.json")):
        if only and not any(path.name.startswith(prefix) for prefix in only):
            continue
        with open(path, encoding="utf-8") as handle:
            test = json.load(handle)
        test["_path"] = path
        tests.append(test)
    return tests


def run(base_url: str, tests: list[dict], dataset_path: str | None,
        timeout: float, verbose: bool) -> int:
    base_dataset = None
    if dataset_path:
        with open(dataset_path, encoding="utf-8") as handle:
            base_dataset = json.load(handle)

    total = 0.0
    worst: list[tuple[str, list[str]]] = []
    started = time.perf_counter()
    for test in tests:
        scores = []
        messages: list[str] = []
        for case in test["cases"]:
            if "reload" in case:
                status, body = post(base_url, "/v1/admin/reload", case["reload"], timeout)
                if status != 200:
                    scores.append(0.0)
                    messages.append(f"reload: статус {status} {body}")
                continue
            kind = case["kind"]
            path = "/v1/admin/reload" if kind == "reload" else f"/v1/{kind}"
            status, body = post(base_url, path, case["request"], timeout)
            score, problems = score_case(kind, status, case["expected"], body, case["request"])
            scores.append(score)
            if problems:
                messages.append(f"{kind}: " + "; ".join(problems))
                if verbose:
                    messages.append("  ожидание: " + json.dumps(case["expected"], ensure_ascii=False)[:400])
                    messages.append("  ответ:    " + json.dumps(body, ensure_ascii=False)[:400])
        test_score = sum(scores) / len(scores) if scores else 0.0
        total += test_score
        flag = "ок" if test_score == 1.0 else ("ЧАСТ" if test_score > 0 else "ПРОВАЛ")
        print(f"{test['name'][:44]:46s} {test_score:4.1f}  {flag}")
        for message in messages:
            print(f"    {message}")
        if test_score < 1.0:
            worst.append((test["name"], messages))
        if test.get("restore") and base_dataset is not None:
            status, body = post(base_url, "/v1/admin/reload", base_dataset, timeout)
            if status != 200:
                print(f"    ! не удалось вернуть базовый датасет: {status} {body}")

    elapsed = time.perf_counter() - started
    print(f"\nитого: {total:.1f} из {len(tests)} за {elapsed:.1f} с")
    return 0 if abs(total - len(tests)) < 1e-9 else 1


def main() -> int:
    helper = argparse.ArgumentParser(description="Чекер кейса 3")
    helper.add_argument("--base-url", default="http://localhost:8080")
    helper.add_argument("--tests", default=str(Path(__file__).resolve().parent / "open"))
    helper.add_argument("--dataset", default=str(Path(__file__).resolve().parent.parent / "data" / "dataset.json"),
                        help="базовый датасет для восстановления после reload-тестов")
    helper.add_argument("--only", action="append", default=[], help="префикс имени теста")
    helper.add_argument("--timeout", type=float, default=60.0)
    helper.add_argument("--verbose", action="store_true")
    args = helper.parse_args()

    directory = Path(args.tests)
    if not directory.is_dir():
        print(f"нет папки с тестами: {directory}")
        return 2
    tests = load_tests(directory, args.only)
    if not tests:
        print(f"в {directory} нет тестов")
        return 2
    return run(args.base_url, tests, args.dataset, args.timeout, args.verbose)


if __name__ == "__main__":
    sys.exit(main())
