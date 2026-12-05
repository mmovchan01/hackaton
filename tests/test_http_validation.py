import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from service import main
from service.solver import Dataset, Solver


class HttpValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Маленький датасет для проверки HTTP-обработчика.
        dataset = {
            "dataset_version": "test-1",
            "catalog": [
                {
                    "sku": "SKU-1",
                    "price_kopecks": 10000,
                    "active": True,
                }
            ],
            "promos": [],
        }

        # Сохраняем прежний объект, чтобы восстановить его после тестов.
        cls.previous_solver = main.SOLVER
        main.SOLVER = Solver(Dataset(dataset))

        # Создаём тестовый сервер на свободном локальном порту.
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
        cls.thread = threading.Thread(
            target=cls.server.serve_forever,
            daemon=True,
        )
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        main.SOLVER = cls.previous_solver

    def test_request_body_must_be_json_object(self):
        # Все эти значения являются допустимым JSON,
        # но ни одно из них не является JSON-объектом.
        invalid_bodies = [
            [],
            "текст",
            123,
            None,
        ]

        for body in invalid_bodies:
            with self.subTest(body=body):
                connection = http.client.HTTPConnection(
                    "127.0.0.1",
                    self.server.server_port,
                    timeout=5,
                )

                try:
                    connection.request(
                        "POST",
                        "/v1/product",
                        body=json.dumps(body),
                        headers={"Content-Type": "application/json"},
                    )

                    response = connection.getresponse()
                    status = response.status
                    result = json.loads(response.read())

                    self.assertEqual(status, 400)
                    self.assertEqual(result["error"]["code"], "bad_request")
                finally:
                    connection.close()


if __name__ == "__main__":
    unittest.main()