"""CYD protocol regression tests."""

import json
from unittest import TestCase

from custom_components.airradar.cyd import parse_cyd_passage, valid_topic

EVENT = {
    "event_type": "passage", "callsign": "TEST42", "registration": "F-TEST",
    "distance_km": 1.2, "altitude_m": 2000, "speed_kmh": 280, "heading_deg": 250,
}


class CydTests(TestCase):
    def test_decodes_actual_firmware_message(self):
        result = parse_cyd_passage(json.dumps(EVENT), False)
        self.assertEqual(result["callsign"], "TEST42")
        self.assertEqual(result["distance_km"], 1.2)

    def test_ignores_replayed_and_invalid_messages(self):
        self.assertIsNone(parse_cyd_passage(json.dumps(EVENT), True))
        for payload in ("{", "[]", json.dumps(EVENT | {"distance_km": "NaN"})):
            self.assertIsNone(parse_cyd_passage(payload, False))

    def test_accepts_only_concrete_mqtt_topics(self):
        self.assertTrue(valid_topic("cyd_air_radar/event/pass"))
        self.assertFalse(valid_topic("cyd_air_radar/#"))
        self.assertFalse(valid_topic(""))
