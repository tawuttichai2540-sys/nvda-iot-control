# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2026 NV Access Limited
# This file is covered by the GNU General Public License.
# See the file COPYING for more details.

"""ELM327 OBD-II client over USB/Bluetooth Serial (COM Port) for NVDA IoT Control."""

import re
from typing import Any

from .boardClient import parse_serial_target


class OBDError(Exception):
	"""Raised when an ELM327 / OBD-II communication or parsing step fails."""


_DTC_PREFIXES = ("P", "C", "B", "U")
_ERROR_MARKERS = ("NO DATA", "UNABLE TO CONNECT", "BUS INIT", "CAN ERROR", "ERROR", "?")


def _clean_elm_lines(raw_response: str) -> list[str]:
	lines = []
	for line in raw_response.replace("\r", "\n").split("\n"):
		cleaned = line.replace(">", "").strip()
		if cleaned:
			lines.append(cleaned)
	return lines


def parse_elm_hex_bytes(raw_response: str, expected_prefix: str) -> list[int]:
	"""Extract hex data bytes following `expected_prefix` (e.g. `'410C'`) from an ELM327 response."""
	lines = _clean_elm_lines(raw_response)
	upper_prefix = expected_prefix.replace(" ", "").upper()

	for line in lines:
		upper_line = line.upper()
		if any(marker in upper_line for marker in _ERROR_MARKERS):
			raise OBDError(f"OBD2 returned: {line}")

	for line in lines:
		compact = re.sub(r"\s+", "", line).upper()
		if compact.startswith(upper_prefix):
			payload = compact[len(upper_prefix):]
			if len(payload) % 2 != 0 or not re.fullmatch(r"[0-9A-F]*", payload):
				raise OBDError(f"Invalid OBD2 hex payload: {line!r}")
			return [int(payload[i:i + 2], 16) for i in range(0, len(payload), 2)]

	raise OBDError(f"Expected response {expected_prefix} not found in: {raw_response!r}")


def decode_rpm(data: list[int]) -> int:
	"""Decode OBD-II PID `010C` (Engine RPM)."""
	if len(data) < 2:
		raise OBDError("Insufficient data bytes for RPM")
	return ((data[0] * 256) + data[1]) // 4


def decode_speed(data: list[int]) -> int:
	"""Decode OBD-II PID `010D` (Vehicle speed in km/h)."""
	if len(data) < 1:
		raise OBDError("Insufficient data bytes for speed")
	return data[0]


def decode_coolant_temp(data: list[int]) -> int:
	"""Decode OBD-II PID `0105` (Engine coolant temperature in °C)."""
	if len(data) < 1:
		raise OBDError("Insufficient data bytes for coolant temperature")
	return data[0] - 40


def decode_voltage(raw_response: str) -> str:
	"""Extract voltage string from ELM327 `ATRV` response (e.g. `'12.6V'`)."""
	for line in _clean_elm_lines(raw_response):
		match = re.search(r"(\d+(?:\.\d+)?)\s*V?", line, re.IGNORECASE)
		if match:
			return f"{match.group(1)} V"
	raise OBDError(f"Unable to parse battery voltage from: {raw_response!r}")


def decode_dtc_codes(raw_response: str) -> list[str]:
	"""Decode Mode `03` (`43 ...`) Diagnostic Trouble Codes (DTCs)."""
	lines = _clean_elm_lines(raw_response)
	for line in lines:
		if "NO DATA" in line.upper():
			return []
		if any(marker in line.upper() for marker in _ERROR_MARKERS):
			raise OBDError(f"OBD2 returned: {line}")

	codes: list[str] = []
	for line in lines:
		compact = re.sub(r"\s+", "", line).upper()
		if not compact.startswith("43"):
			continue
		payload = compact[2:]
		# Some adapters include a byte-count byte before pairs if odd-length, normalize to 4-char chunks
		for idx in range(0, len(payload) - 3, 4):
			chunk = payload[idx:idx + 4]
			if chunk == "0000" or not re.fullmatch(r"[0-9A-F]{4}", chunk):
				continue
			first_nibble = int(chunk[0], 16)
			prefix = _DTC_PREFIXES[(first_nibble >> 2) & 0x03]
			second_digit = first_nibble & 0x03
			code = f"{prefix}{second_digit}{chunk[1:]}"
			if code not in codes:
				codes.append(code)
	return codes


class ELM327Client:
	"""Synchronous ELM327 OBD-II client over Serial COM port."""

	def __init__(self, target: str, timeout: float = 2.0, serial_factory: Any = None):
		self.port, self.baudrate = parse_serial_target(target)
		self.timeout = max(0.5, float(timeout))
		self._serial_factory = serial_factory

	def _open_serial(self):
		factory = self._serial_factory
		if factory is None:
			try:
				import serial
			except ImportError as exc:
				raise OBDError("pyserial is not available in this environment.") from exc
			factory = serial.Serial
		try:
			return factory(self.port, baudrate=self.baudrate, timeout=self.timeout)
		except Exception as exc:  # noqa: BLE001
			raise OBDError(f"Cannot open OBD2 port {self.port}: {exc}") from exc

	@staticmethod
	def _send_command(ser: Any, cmd: str) -> str:
		ser.write((cmd.strip() + "\r").encode("ascii"))
		ser.flush()
		if hasattr(ser, "read_until"):
			raw = ser.read_until(b">")
		else:
			raw = ser.readline()
		return raw.decode("ascii", errors="replace") if raw else ""

	def _init_adapter(self, ser: Any) -> None:
		for at_cmd in ("ATZ", "ATE0", "ATL0", "ATS0", "ATSP0"):
			self._send_command(ser, at_cmd)

	def read_summary(self) -> list[str]:
		"""Read battery voltage, RPM, speed, and coolant temperature."""
		readings: list[str] = []
		with self._open_serial() as ser:
			self._init_adapter(ser)

			try:
				voltage = decode_voltage(self._send_command(ser, "ATRV"))
				readings.append(f"Battery: {voltage}")
			except OBDError as exc:
				readings.append(f"Battery: {exc}")

			pid_specs = (
				("010C", "410C", lambda d: f"RPM: {decode_rpm(d)}"),
				("010D", "410D", lambda d: f"Speed: {decode_speed(d)} km/h"),
				("0105", "4105", lambda d: f"Coolant Temp: {decode_coolant_temp(d)} °C"),
			)
			for pid, reply_prefix, formatter in pid_specs:
				try:
					data = parse_elm_hex_bytes(self._send_command(ser, pid), reply_prefix)
					readings.append(formatter(data))
				except OBDError as exc:
					readings.append(f"{pid}: {exc}")

		return readings

	def read_dtcs(self) -> list[str]:
		"""Read Diagnostic Trouble Codes (Mode 03)."""
		with self._open_serial() as ser:
			self._init_adapter(ser)
			raw = self._send_command(ser, "03")
		return decode_dtc_codes(raw)

	def clear_dtcs(self) -> str:
		"""Clear Diagnostic Trouble Codes (Mode 04)."""
		with self._open_serial() as ser:
			self._init_adapter(ser)
			raw = self._send_command(ser, "04")
		lines = _clean_elm_lines(raw)
		for line in lines:
			if any(marker in line.upper() for marker in _ERROR_MARKERS):
				raise OBDError(f"Failed to clear DTCs: {line}")
		return "Diagnostic trouble codes cleared"
