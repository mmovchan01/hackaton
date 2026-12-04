#!/usr/bin/env python3
"""Нагрузочный тест кейса 3: профили A–E, p50/p95/p99.

    python tests/load.py --base-url http://localhost:8080 --profile a --concurrency 8 --duration 20
    python tests/load.py --base-url http://calc:8080 --profile c --concurrency 4

Профили (case.md §10):
    a — листинг: 48 плиток, 8 фасетов, sort=payable_asc, 30 начислений
    b — тяжёлый листинг: 15 000 SKU, пагинация вглубь
    c — корзина: 50 позиций × 50 начислений
    d — карточка: 1 SKU, 30 начислений
    e — поиск и фасеты: q из 2–3 частых токенов

Мерить изнутри docker-сети: на Windows проброс порта добавляет 40–50 мс и портит
замер. Зависимости: стандартная библиотека.
"""
from __future__ import annotations

import argparse
import http.client
import json
import statistics
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))

KINDS = {"a": "listing", "b": "listing", "c": "cart", "d": "product", "e": "listing"}


def build_payloads(dataset_path: Path, profile: str, workers: int) -> list[dict]:
    import catalog as generator

    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    payloads = []
    for worker in range(workers):
        request = generator.build_request(dataset, profile, 7000 + worker)
        payloads.append(request)
    return payloads


def worker(host: str, port: int, kind: str, payload: dict, duration: float,
           out: list, index: int, stop: threading.Event) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    latencies: list[float] = []
    errors = 0
    connection = http.client.HTTPConnection(host, port, timeout=30)
    started = time.perf_counter()
    while time.perf_counter() - started < duration:
        moment = time.perf_counter()
        try:
            connection.request("POST", f"/v1/{kind}", body=body,
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            response.read()
            if response.status != 200:
                errors += 1
        except Exception:  # noqa: BLE001
            errors += 1
            connection.close()
            connection = http.client.HTTPConnection(host, port, timeout=30)
        latencies.append((time.perf_counter() - moment) * 1000)
    connection.close()
    out[index] = (latencies, errors)


def percentile(values: list[float], share: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = min(len(ordered) - 1, int(round(share * (len(ordered) - 1))))
    return ordered[position]


def main() -> int:
    helper = argparse.ArgumentParser(description="Нагрузка кейса 3")
    helper.add_argument("--base-url", default="http://localhost:8080")
    helper.add_argument("--profile", default="a", choices=list("abcde"))
    helper.add_argument("--concurrency", type=int, default=8)
    helper.add_argument("--duration", type=float, default=20.0)
    helper.add_argument("--dataset", default=str(ROOT / "data" / "dataset.json"))
    helper.add_argument("--json", action="store_true", help="машинный вывод")
    args = helper.parse_args()

    url = urlparse(args.base_url)
    host = url.hostname or "localhost"
    port = url.port or (443 if url.scheme == "https" else 80)

    payloads = build_payloads(Path(args.dataset), args.profile, args.concurrency)
    kind = KINDS[args.profile]
    results: list = [None] * args.concurrency
    stop = threading.Event()
    threads = [threading.Thread(target=worker,
                                args=(host, port, kind, payloads[index], args.duration,
                                      results, index, stop))
               for index in range(args.concurrency)]

    started = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    elapsed = time.perf_counter() - started

    latencies: list[float] = []
    errors = 0
    for entry in results:
        if entry:
            latencies.extend(entry[0])
            errors += entry[1]

    total = len(latencies)
    summary = {
        "profile": args.profile,
        "kind": kind,
        "concurrency": args.concurrency,
        "duration_s": round(elapsed, 2),
        "requests": total,
        "rps": round(total / elapsed, 1) if elapsed else 0.0,
        "errors": errors,
        "p50_ms": round(percentile(latencies, 0.50), 1),
        "p95_ms": round(percentile(latencies, 0.95), 1),
        "p99_ms": round(percentile(latencies, 0.99), 1),
        "mean_ms": round(statistics.fmean(latencies), 1) if latencies else 0.0,
        "max_ms": round(max(latencies), 1) if latencies else 0.0,
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False))
    else:
        print(f"профиль {summary['profile']} ({summary['kind']}), "
              f"{summary['concurrency']} потоков, {summary['duration_s']} с")
        print(f"запросов: {summary['requests']}, ошибок: {summary['errors']}")
        print(f"rps: {summary['rps']}")
        print(f"p50 {summary['p50_ms']} мс · p95 {summary['p95_ms']} мс · "
              f"p99 {summary['p99_ms']} мс · max {summary['max_ms']} мс")
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
