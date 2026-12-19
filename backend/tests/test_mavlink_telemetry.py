from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from fastapi import WebSocketDisconnect

import mavlink_api


class MAVLinkTelemetryTests(IsolatedAsyncioTestCase):
    async def test_receive_burst_delivers_latest_snapshot_to_each_client(self):
        connection = mavlink_api.MAVLinkConnection()
        connection.connected = connection.running = True
        connection.vehicle_source = (2, 1)
        messages = iter([
            SimpleNamespace(
                get_srcSystem=lambda: 2, get_srcComponent=lambda: 1,
                get_type=lambda: 'GLOBAL_POSITION_INT',
                lat=512000000 + sequence, lon=-1223000000, alt=55000,
                relative_alt=20000, vx=0, vy=0, hdg=0,
            )
            for sequence in range(110)
        ])

        def recv_match(**kwargs):
            message = next(messages, None)
            if message is None:
                connection.running = False
            return message

        connection.master = SimpleNamespace(recv_match=recv_match)
        connection._telemetry_loop()

        class Client:
            async def accept(self):
                pass

            async def send_json(self, value):
                self.value = value
                raise WebSocketDisconnect()

        with patch.object(mavlink_api, 'mavlink_conn', connection):
            first, second = Client(), Client()
            await mavlink_api.telemetry_websocket(first)
            await mavlink_api.telemetry_websocket(second)
        self.assertEqual(first.value['latitude'], (512000000 + 109) / 1e7)
        self.assertEqual(first.value, second.value)
        first.value['latitude'] = 0
        self.assertGreater(connection.get_telemetry()['latitude'], 51)

    async def test_fresh_packets_do_not_hide_missing_or_stale_heartbeat(self):
        connection = mavlink_api.MAVLinkConnection()
        connection.connected = True
        connection.master = SimpleNamespace(target_system=2)
        connection._last_telemetry_receipt = 100
        with (
            patch.object(mavlink_api, 'mavlink_conn', connection),
            patch('mavlink_api.time.monotonic', return_value=101),
        ):
            status = await mavlink_api.connection_status()
            self.assertEqual(status['telemetry_age_sec'], 1)
            self.assertIsNone(status['heartbeat_age_sec'])
            self.assertFalse(status['telemetry_fresh'])

            connection._last_heartbeat_receipt = 96
            status = await mavlink_api.connection_status()
            self.assertEqual(status['heartbeat_age_sec'], 5)
            self.assertFalse(status['telemetry_fresh'])

            connection._last_heartbeat_receipt = 100
            status = await mavlink_api.connection_status()
            self.assertEqual(status['heartbeat_age_sec'], 1)
            self.assertTrue(status['telemetry_fresh'])

    async def test_stale_battery_and_position_cannot_appear_current_after_heartbeat(self):
        connection = mavlink_api.MAVLinkConnection()
        connection.connected = True
        connection.telemetry.update(latitude=45, longitude=-75, battery_percentage=0)
        connection._last_heartbeat_receipt = connection._last_telemetry_receipt = 100
        connection.position_received_at = connection.battery_received_at = 93
        with (patch.object(mavlink_api, 'mavlink_conn', connection),
              patch('mavlink_api.time.monotonic', return_value=101)):
            old = await mavlink_api.get_telemetry()
            self.assertTrue(old['telemetry_fresh'])
            self.assertFalse(old['position_fresh'])
            self.assertIsNone(old['battery_percentage'])
            connection.position_received_at = connection.battery_received_at = 100
            current = await mavlink_api.get_telemetry()
            self.assertEqual(current['battery_percentage'], 0)
            self.assertEqual(current['battery_position_age_seconds'], 1)
            connection._last_heartbeat_receipt = 90
            lost = await mavlink_api.get_telemetry()
            self.assertFalse(lost['telemetry_fresh'])
            self.assertIsNone(lost['battery_percentage'])
            self.assertGreater(lost['battery_position_age_seconds'], 3)
