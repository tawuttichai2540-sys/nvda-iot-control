# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2026 NV Access Limited
# This file is covered by the GNU General Public License.
# See the file COPYING for more details.

"""Unit tests for the NVDA IoT Control Home Assistant client."""

import importlib.util
import pathlib
import sys
import types
import unittest
from unittest.mock import MagicMock


def _load_module(module_name: str, filename: str):
	"""Load a module from `iotControl` directly without importing NVDA GUI/COM internals."""
	if "requests" not in sys.modules:
		fake_requests = types.ModuleType("requests")

		class _FakeRequestException(Exception):
			pass

		class _FakeSession:
			pass

		fake_requests.RequestException = _FakeRequestException
		fake_requests.Session = _FakeSession
		sys.modules["requests"] = fake_requests

	pkg_dir = (
		pathlib.Path(__file__).resolve().parents[1]
		/ "addon"
		/ "globalPlugins"
		/ "iotControl"
	)
	if "iotControl" not in sys.modules:
		pkg = types.ModuleType("iotControl")
		pkg.__path__ = [str(pkg_dir)]
		sys.modules["iotControl"] = pkg

	module_path = pkg_dir / filename
	full_name = f"iotControl.{module_name}"
	spec = importlib.util.spec_from_file_location(full_name, module_path)
	assert spec is not None and spec.loader is not None
	module = importlib.util.module_from_spec(spec)
	sys.modules[full_name] = module
	spec.loader.exec_module(module)
	return module


haClient = _load_module("haClient", "haClient.py")
boardClient = _load_module("boardClient", "boardClient.py")
obdClient = _load_module("obdClient", "obdClient.py")
monitorMod = _load_module("monitor", "monitor.py")
loggerMod = _load_module("logger", "logger.py")


class TestHomeAssistantClient(unittest.TestCase):
	def _make_response(self, status_code=200, json_data=None, text="", reason="OK"):
		resp = MagicMock()
		resp.status_code = status_code
		resp.text = text
		resp.reason = reason
		resp.content = b"{}" if json_data is not None else b""
		resp.json.return_value = json_data
		return resp

	def test_invalid_url_raises(self):
		with self.assertRaises(haClient.HomeAssistantError):
			haClient.HomeAssistantClient("ftp://homeassistant.local", "token")

	def test_missing_config_raises_on_request(self):
		client = haClient.HomeAssistantClient("", "token", session=MagicMock())
		with self.assertRaises(haClient.HomeAssistantError):
			client.get_states()

		client_no_token = haClient.HomeAssistantClient("http://ha.local:8123", "", session=MagicMock())
		with self.assertRaises(haClient.HomeAssistantError):
			client_no_token.get_states()

	def test_get_states_filters_and_sorts(self):
		session = MagicMock()
		session.request.return_value = self._make_response(
			200,
			json_data=[
				{
					"entity_id": "sensor.temp",
					"state": "24",
					"attributes": {"friendly_name": "Room Temp"},
				},
				{
					"entity_id": "light.bedroom",
					"state": "off",
					"attributes": {"friendly_name": "Bedroom Light"},
				},
				{
					"entity_id": "switch.ac",
					"state": "on",
					"attributes": {"friendly_name": "Air Conditioner"},
				},
			],
		)
		client = haClient.HomeAssistantClient("http://ha.local:8123/", "secret", session=session)
		devices = client.get_states(controllable_only=True)

		self.assertEqual([d.entity_id for d in devices], ["switch.ac", "light.bedroom"])
		self.assertEqual(devices[0].display_label, "Air Conditioner (on) [switch.ac]")
		session.request.assert_called_once()

	def test_control_device_light_toggle(self):
		session = MagicMock()
		session.request.side_effect = [
			self._make_response(200, json_data=[]),
			self._make_response(
				200,
				json_data={
					"entity_id": "light.kitchen",
					"state": "on",
					"attributes": {"friendly_name": "Kitchen Light"},
				},
			),
		]
		client = haClient.HomeAssistantClient("http://ha.local:8123", "secret", session=session)
		updated = client.control_device("light.kitchen", "toggle")

		self.assertEqual(updated.state, "on")
		self.assertEqual(session.request.call_args_list[0].kwargs["url"], "http://ha.local:8123/api/services/light/toggle")
		self.assertEqual(session.request.call_args_list[1].kwargs["url"], "http://ha.local:8123/api/states/light.kitchen")

	def test_control_device_lock_toggle_checks_state_first(self):
		session = MagicMock()
		session.request.side_effect = [
			self._make_response(
				200,
				json_data={
					"entity_id": "lock.front_door",
					"state": "locked",
					"attributes": {"friendly_name": "Front Door"},
				},
			),
			self._make_response(200, json_data=[]),
			self._make_response(
				200,
				json_data={
					"entity_id": "lock.front_door",
					"state": "unlocked",
					"attributes": {"friendly_name": "Front Door"},
				},
			),
		]
		client = haClient.HomeAssistantClient("http://ha.local:8123", "secret", session=session)
		updated = client.control_device("lock.front_door", "toggle")

		self.assertEqual(updated.state, "unlocked")
		self.assertEqual(
			session.request.call_args_list[1].kwargs["url"],
			"http://ha.local:8123/api/services/lock/unlock",
		)

	def test_auth_error_401(self):
		session = MagicMock()
		session.request.return_value = self._make_response(401, text="Unauthorized", reason="Unauthorized")
		client = haClient.HomeAssistantClient("http://ha.local:8123", "bad-token", session=session)
		with self.assertRaises(haClient.HomeAssistantError) as ctx:
			client.get_states()
		self.assertIn("401", str(ctx.exception))

	def test_sensor_with_unit_and_readonly_guard(self):
		session = MagicMock()
		session.request.return_value = self._make_response(
			200,
			json_data=[
				{
					"entity_id": "sensor.solar_pv_power",
					"state": "1250",
					"attributes": {
						"friendly_name": "Solar PV Power",
						"unit_of_measurement": "W",
					},
				},
			],
		)
		client = haClient.HomeAssistantClient("http://ha.local:8123", "secret", session=session)
		devices = client.get_states(controllable_only=False)
		self.assertEqual(len(devices), 1)
		self.assertFalse(devices[0].is_controllable)
		self.assertEqual(devices[0].display_label, "Solar PV Power (1250 W) [sensor.solar_pv_power]")

		with self.assertRaises(haClient.HomeAssistantError):
			client.control_device("sensor.solar_pv_power", "toggle")


class TestBoardClient(unittest.TestCase):
	def test_preset_json_roundtrip(self):
		presets = [
			boardClient.BoardPreset(
				name="ESP32 Relay",
				transport="http",
				target="http://192.168.1.50",
				method="POST",
				on_command="/relay/on",
				off_command="/relay/off",
				toggle_command="/relay/toggle",
			),
			boardClient.BoardPreset(
				name="Arduino Uno",
				transport="serial",
				target="COM4@115200",
				on_command="ON",
				off_command="OFF",
				toggle_command="TOGGLE",
			),
		]
		raw = boardClient.serialize_presets_json(presets)
		restored = boardClient.parse_presets_json(raw)
		self.assertEqual(restored, presets)

	def test_http_board_command(self):
		session = MagicMock()
		resp = MagicMock()
		resp.status_code = 200
		resp.text = "LED ON"
		resp.reason = "OK"
		session.request.return_value = resp

		preset = boardClient.BoardPreset(
			name="ESP8266 Lamp",
			transport="http",
			target="http://192.168.1.60/",
			method="GET",
			on_command="/on",
		)
		reply = boardClient.execute_board_action(preset, "on", session=session)
		self.assertEqual(reply, "LED ON")
		session.request.assert_called_once_with(
			method="GET",
			url="http://192.168.1.60/on",
			timeout=5.0,
		)

	def test_serial_board_command(self):
		fake_ser = MagicMock()
		fake_ser.__enter__.return_value = fake_ser
		fake_ser.readline.return_value = b"OK:TOGGLED\r\n"
		factory = MagicMock(return_value=fake_ser)

		preset = boardClient.BoardPreset(
			name="Arduino Relay",
			transport="serial",
			target="COM3@9600",
			toggle_command="TOGGLE",
		)
		reply = boardClient.execute_board_action(preset, "toggle", serial_factory=factory)
		self.assertEqual(reply, "OK:TOGGLED")
		factory.assert_called_once_with("COM3", baudrate=9600, timeout=3.0)
		fake_ser.write.assert_called_once_with(b"TOGGLE\n")

	def test_invalid_serial_baudrate_raises(self):
		with self.assertRaises(boardClient.BoardError):
			boardClient.parse_serial_target("COM3@notanumber")


class TestOBDClient(unittest.TestCase):
	def test_pid_decoders(self):
		self.assertEqual(obdClient.decode_rpm(obdClient.parse_elm_hex_bytes("41 0C 1A F8\r\n>", "410C")), 1726)
		self.assertEqual(obdClient.decode_speed(obdClient.parse_elm_hex_bytes("41 0D 3C\r\n>", "410D")), 60)
		self.assertEqual(obdClient.decode_coolant_temp(obdClient.parse_elm_hex_bytes("41 05 82\r\n>", "4105")), 90)
		self.assertEqual(obdClient.decode_voltage("12.6V\r\n>"), "12.6 V")

	def test_dtc_decoder(self):
		codes = obdClient.decode_dtc_codes("43 03 00 C1 23 00 00\r\n>")
		self.assertEqual(codes, ["P0300", "U0123"])
		self.assertEqual(obdClient.decode_dtc_codes("NO DATA\r\n>"), [])

	def test_elm327_read_summary_and_dtcs(self):
		fake_ser = MagicMock()
		fake_ser.__enter__.return_value = fake_ser
		fake_ser.read_until.side_effect = [
			b"ELM327 v1.5\r\n>",
			b"OK\r\n>",
			b"OK\r\n>",
			b"OK\r\n>",
			b"OK\r\n>",
			b"13.8V\r\n>",
			b"410C0FA0\r\n>",
			b"410D32\r\n>",
			b"410578\r\n>",
		]
		factory = MagicMock(return_value=fake_ser)
		client = obdClient.ELM327Client("COM5@38400", serial_factory=factory)
		summary = client.read_summary()
		self.assertEqual(
			summary,
			["Battery: 13.8 V", "RPM: 1000", "Speed: 50 km/h", "Coolant Temp: 80 °C"],
		)


class TestIoTMonitor(unittest.TestCase):
	def test_com_port_connect_and_disconnect_detection(self):
		port_snapshots = [
			["COM3 - Arduino"],
			["COM3 - Arduino", "COM5 - ELM327"],
			["COM5 - ELM327"],
		]
		idx = 0

		def _ports():
			nonlocal idx
			val = port_snapshots[idx]
			idx = min(idx + 1, len(port_snapshots) - 1)
			return val

		mon = monitorMod.IoTMonitor(on_alert=lambda _m: None, ports_provider=_ports)
		self.assertEqual(mon.check_once(), [])
		self.assertEqual(mon.check_once(), ["USB/Serial connected: COM5 - ELM327"])
		self.assertEqual(mon.check_once(), ["USB/Serial disconnected: COM3 - Arduino"])

	def test_ha_favorite_state_change_detection(self):
		fake_client = MagicMock()
		fake_client.get_entity_state.side_effect = [
			haClient.IoTDevice("light.desk", "off", "Desk Light", "light"),
			haClient.IoTDevice("light.desk", "on", "Desk Light", "light"),
		]
		mon = monitorMod.IoTMonitor(
			on_alert=lambda _m: None,
			watch_com_ports=False,
			ha_client_factory=lambda: fake_client,
			favorite_entities_getter=lambda: ["light.desk"],
		)
		self.assertEqual(mon.check_once(), [])
		self.assertEqual(mon.check_once(), ["Desk Light changed to on"])


class TestCsvLoggerAndLocale(unittest.TestCase):
	def test_csv_logger_writes_header_and_rows(self):
		import tempfile

		with tempfile.TemporaryDirectory() as tmpdir:
			logger = loggerMod.CsvDataLogger(pathlib.Path(tmpdir))
			log_path = logger.log_entry("monitor", "Battery: 12.6 V")
			content = log_path.read_text(encoding="utf-8-sig")
			self.assertIn("timestamp,source,message", content)
			self.assertIn("monitor,Battery: 12.6 V", content)

	def test_compile_po_to_mo(self):
		import gettext
		import tempfile

		sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
		import build_addon

		po_path = (
			pathlib.Path(__file__).resolve().parents[1]
			/ "addon"
			/ "locale"
			/ "th"
			/ "LC_MESSAGES"
			/ "nvda.po"
		)
		with tempfile.TemporaryDirectory() as tmpdir:
			mo_path = pathlib.Path(tmpdir) / "nvda.mo"
			build_addon.compile_po_to_mo(po_path, mo_path)
			with mo_path.open("rb") as fh:
				trans = gettext.GNUTranslations(fh)
			self.assertEqual(trans.gettext("IoT Control"), "ควบคุม IoT")


if __name__ == "__main__":
	unittest.main()
