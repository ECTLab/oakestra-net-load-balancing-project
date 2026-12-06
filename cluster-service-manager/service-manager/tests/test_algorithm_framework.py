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

    def test_existing_mqtt_response_calls_the_class(self):
        from interfaces import mqtt_client as routes

        self.tearDown()
        entries = [{"instance_number": 4}]
        with (
            patch.object(routes.resolution, "service_resolution", return_value=(entries, [])),
            patch.object(routes.resolution, "format_instance_response", return_value=entries),
            patch.object(routes.interests, "add_interest"),
            patch.object(routes, "mqtt_publish_tablequery_result") as publish,
            patch.object(routes, "run_algorithm", wraps=algorithms.run) as call,
        ):
            routes._tablequery_handler("example-source", {"sname": "example"})
        expected = {"app_name": "example", "instance_list": entries, "query_key": "example"}
        call.assert_called_once_with(expected)
        publish.assert_called_once_with("example-source", expected)


if __name__ == "__main__":
    unittest.main()
