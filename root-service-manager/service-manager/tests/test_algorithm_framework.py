"""Class registration and routing-payload compatibility; no database needed."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import algorithms


@algorithms.register
class CountingTestAlgorithm(algorithms.Algorithm):
    name = "test-counting"

    def __init__(self):
        self.calls = 0

    def run(self, payload):
        self.calls += 1
        return payload


@algorithms.register
class InvalidTestAlgorithm(algorithms.Algorithm):
    name = "test-invalid"

    def run(self, payload):
        return []


class AlgorithmFrameworkTest(unittest.TestCase):
    def tearDown(self):
        with patch.dict("os.environ", {"OAK_TEST_ALGORITHM": "passthrough"}):
            algorithms.initialize(SimpleNamespace(extensions={}), "OAK_TEST_ALGORITHM")

    def test_default_preserves_existing_payload(self):
        self.tearDown()
        payload = {"app_name": "example", "instance_list": [{"instance_number": 4}]}
        self.assertIs(algorithms.run(payload), payload)
        self.assertEqual(payload, {"app_name": "example", "instance_list": [{"instance_number": 4}]})

    def test_selected_class_is_reused(self):
        app = SimpleNamespace(extensions={})
        with patch.dict("os.environ", {"OAK_TEST_ALGORITHM": "test-counting"}):
            selected = algorithms.initialize(app, "OAK_TEST_ALGORITHM")
        algorithms.run({})
        algorithms.run({})
        self.assertEqual(selected.calls, 2)
        self.assertIs(app.extensions["load_balancing_algorithm"], selected)
        self.assertIs(algorithms.current(), selected)

    def test_duplicate_and_unknown_names_fail(self):
        with self.assertRaises(ValueError):
            algorithms.register(CountingTestAlgorithm)
        with self.assertRaises(ValueError):
            algorithms.create("not-registered")

    def test_invalid_output_is_rejected(self):
        with patch.dict("os.environ", {"OAK_TEST_ALGORITHM": "test-invalid"}):
            algorithms.initialize(SimpleNamespace(extensions={}), "OAK_TEST_ALGORITHM")
        with self.assertRaises(TypeError):
            algorithms.run({})

    def test_existing_root_response_calls_the_class(self):
        from operations import instances_management as routes

        self.tearDown()
        payload = {"_id": "example-id", "job_name": "example", "instance_list": []}
        with (
            patch.object(routes.mongodb_requests, "mongo_get_cluster_by_ip", return_value={"cluster_id": "example-cluster"}),
            patch.object(routes.tablequery, "service_resolution", return_value=payload),
            patch.object(routes.mongodb_requests, "mongo_register_cluster_job_interest"),
            patch.object(routes, "run_algorithm", wraps=algorithms.run) as call,
        ):
            body, status = routes.get_service_instances(
                name="example", cluster_ip="127.0.0.1", cluster_name="example-cluster"
            )
        self.assertEqual(status, 200)
        self.assertIs(body, payload)
        call.assert_called_once_with(payload)


if __name__ == "__main__":
    unittest.main()
