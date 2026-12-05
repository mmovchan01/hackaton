import threading
import unittest

from service.solver import ApiError, Dataset, Solver

def make_dataset(version, price):
    """Создать маленький датасет с одним товаром и одной акцией."""
    return {
        "dataset_version": version,
        "catalog": [
            {
                "sku": "SKU-1",
                "title": "Тестовый товар",
                "price_kopecks": price,
                "brand": "Test",
                "category": "TEST",
                "color": "белый",
                "size": "M",
                "popularity": 1,
                "active": True,
                "tags": [],
            }
        ],
        "promos": [
            {
                "id": "P-1",
                "name": "Общие бонусы",
                "condition": "",
                "issue_condition": "",
                "window_from": "2026-01-01T00:00:00+00:00",
                "window_to": "2027-12-31T23:59:59+00:00",
            }
        ],
    }


class ReloadConsistencyTests(unittest.TestCase):
    def test_product_uses_one_dataset_during_reload(self):
        old_dataset = Dataset(make_dataset("old", 10000))
        solver = Solver(old_dataset)

        # События помогут точно остановить запрос во время расчёта.
        calculation_paused = threading.Event()
        continue_calculation = threading.Event()

        original_is_applicable = old_dataset.is_applicable

        def paused_is_applicable(promo_id, sku):
            # Сообщаем тесту, что расчёт дошёл до проверки акции.
            calculation_paused.set()

            # Ждём, пока основной поток выполнит reload.
            if not continue_calculation.wait(timeout=10):
                raise TimeoutError("Тест не дождался продолжения расчёта")

            return original_is_applicable(promo_id, sku)

        # На время теста подменяем проверку применимости в старом датасете.
        old_dataset.is_applicable = paused_is_applicable

        request = {
            "at": "2026-06-01T12:00:00+00:00",
            "sku": "SKU-1",
            "accruals": [
                {
                    "id": "N1",
                    "promo_id": "P-1",
                    "remaining_bonuses": 10,
                    "expires_at": "2027-01-01T00:00:00+00:00",
                }
            ],
        }

        result = {}

        def calculate_product():
            try:
                result["response"] = solver.product(request)
            except Exception as exc:
                result["error"] = exc

        worker = threading.Thread(target=calculate_product, daemon=True)
        worker.start()

        try:
            # Запрос должен дойти до проверки акции.
            paused = calculation_paused.wait(timeout=10)
            self.assertTrue(paused, "Расчёт не дошёл до точки проверки")

            # Пока запрос остановлен, загружаем новую версию датасета.
            solver.reload(make_dataset("new", 20000))
        finally:
            # Всегда освобождаем поток, даже если проверка не прошла.
            continue_calculation.set()
            worker.join(timeout=10)

        self.assertFalse(worker.is_alive(), "Расчёт не завершился")
        self.assertNotIn("error", result, f"Ошибка расчёта: {result.get('error')}")

        response = result["response"]

        # Ответ должен целиком соответствовать одной версии:
        # старая версия + старая цена ИЛИ новая версия + новая цена.
        self.assertIn(
            (response["dataset_version"], response["base_kopecks"]),
            {
                ("old", 10000),
                ("new", 20000),
            },
        )

    def test_cart_uses_one_dataset_during_reload(self):
        # Старая версия: товар стоит 100 рублей.
        old_dataset = Dataset(make_dataset("old", 10000))
        solver = Solver(old_dataset)

        calculation_paused = threading.Event()
        continue_calculation = threading.Event()

        original_is_applicable = old_dataset.is_applicable

        def paused_is_applicable(promo_id, sku):
            # Останавливаем расчёт на проверке акции.
            calculation_paused.set()

            if not continue_calculation.wait(timeout=10):
                raise TimeoutError("Тест не дождался продолжения расчёта")

            return original_is_applicable(promo_id, sku)

        old_dataset.is_applicable = paused_is_applicable

        request = {
            "at": "2026-06-01T12:00:00+00:00",
            "positions": [
                {"sku": "SKU-1", "qty": 1}
            ],
            "accruals": [
                {
                    "id": "N1",
                    "promo_id": "P-1",
                    "remaining_bonuses": 10,
                    "expires_at": "2027-01-01T00:00:00+00:00",
                }
            ],
        }

        result = {}

        def calculate_cart():
            try:
                result["response"] = solver.cart(request)
            except Exception as exc:
                result["error"] = exc

        worker = threading.Thread(target=calculate_cart, daemon=True)
        worker.start()

        try:
            paused = calculation_paused.wait(timeout=10)
            self.assertTrue(paused, "Расчёт корзины не дошёл до проверки акции")

            # Новая версия: товар стоит 200 рублей.
            solver.reload(make_dataset("new", 20000))
        finally:
            continue_calculation.set()
            worker.join(timeout=10)

        self.assertFalse(worker.is_alive(), "Расчёт корзины не завершился")
        self.assertNotIn("error", result, f"Ошибка расчёта: {result.get('error')}")

        response = result["response"]

        # Версия и стоимость должны относиться к одному датасету.
        self.assertIn(
            (response["dataset_version"], response["total_cost_kopecks"]),
            {
                ("old", 10000),
                ("new", 20000),
            },
        )

    def test_invalid_reload_keeps_previous_dataset(self):
        # Загружаем исходный корректный датасет.
        solver = Solver(Dataset(make_dataset("old", 10000)))

        # Создаём новую версию с неправильной датой акции.
        invalid_dataset = make_dataset("new", 20000)
        invalid_dataset["promos"][0]["window_from"] = "неверная дата"

        # reload должен сообщить об ошибке датасета.
        with self.assertRaises(ApiError) as caught:
            solver.reload(invalid_dataset)

        self.assertEqual(caught.exception.status, 400)
        self.assertEqual(caught.exception.code, "bad_dataset")

        # После ошибки прежний датасет должен остаться активным.
        self.assertEqual(solver.health()["dataset_version"], "old")
        self.assertEqual(
            solver.dataset.rows[solver.dataset.index["SKU-1"]]["price_kopecks"],
            10000,
        )

if __name__ == "__main__":
    unittest.main()