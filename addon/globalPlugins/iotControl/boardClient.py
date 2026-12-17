# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2026 NV Access Limited
# This file is covered by the GNU General Public License.
# See the file COPYING for more details.

"""Direct IoT board control (HTTP/Wi-Fi and USB Serial) for NVDA IoT Control."""

import json
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

import requests


class BoardError(Exception):
	"""Raised when a direct IoT board command fails or configuration is invalid."""


@dataclass(frozen=True)
class BoardPreset:
	"""Represents a directly controlled IoT board (HTTP or USB Serial)."""

	name: str
	transport: str  # "http" or "serial"
	target: str  # Base URL (e.g. "http://192.168.1.50") or "COM3@9600"
	method: str = "GET"  # "GET" or "POST" for HTTP
	on_command: str = "/on"
	off_command: str = "/off"
	toggle_command: str = "/toggle"

	@property
	def display_label(self) -> str:
		"""Human-readable label suitable for screen readers."""
		return f"{self.name} [{self.transport.upper()}: {self.target}]"

	def command_for_action(self, action: str) -> str:
		"""Return the configured command/path for `on`, `off`, or `toggle`."""
		normalized = action.lower().strip()
		if normalized == "on":
			return self.on_command
		if normalized == "off":
			return self.off_command
		if normalized == "toggle":
			return self.toggle_command
		raise ValueError(f"Unsupported action: {action}")


def parse_presets_json(raw_json: str) -> list[BoardPreset]:
	"""Deserialize a JSON array string into a list of `BoardPreset` objects."""
	if not raw_json or not raw_json.strip():
		return []
	try:
		items = json.loads(raw_json)
	except ValueError:
		return []
	if not isinstance(items, list):
		return []

	presets: list[BoardPreset] = []
	for item in items:
		if not isinstance(item, dict):
			continue
		name = str(item.get("name", "")).strip()
		transport = str(item.get("transport", "http")).strip().lower()
		target = str(item.get("target", "")).strip()
		if not name or not target or transport not in {"http", "serial"}:
			continue
		presets.append(
			BoardPreset(
				name=name,
				transport=transport,
				target=target,
				method=str(item.get("method", "GET")).strip().upper() or "GET",
				on_command=str(item.get("on_command", "/on")).strip(),
				off_command=str(item.get("off_command", "/off")).strip(),
				toggle_command=str(item.get("toggle_command", "/toggle")).strip(),
			),
		)
	return presets


def serialize_presets_json(presets: list[BoardPreset]) -> str:
	"""Serialize `BoardPreset` objects to a compact JSON string."""
	return json.dumps([asdict(p) for p in presets], ensure_ascii=False)


def _build_http_url(base_url: str, command: str) -> str:
	cleaned_cmd = command.strip()
	if cleaned_cmd.startswith(("http://", "https://")):
		target_url = cleaned_cmd
	else:
		base = base_url.strip().rstrip("/")
		if not cleaned_cmd:
			target_url = base
		elif cleaned_cmd.startswith("/"):
			target_url = f"{base}{cleaned_cmd}"
		else:
			target_url = f"{base}/{cleaned_cmd}"

	parsed = urlparse(target_url)
	if parsed.scheme not in {"http", "https"} or not parsed.netloc:
		raise BoardError(f"Invalid HTTP board URL: {target_url!r}")
	return target_url


def send_http_board_command(
	base_url: str,
	command: str,
	method: str = "GET",
	timeout: float = 5.0,
	session: requests.Session | None = None,
) -> str:
	"""Send a direct HTTP GET/POST command to a Wi-Fi IoT board (ESP32/ESP8266/Pico W)."""
	url = _build_http_url(base_url, command)
	http_method = method.upper().strip() or "GET"
	if http_method not in {"GET", "POST"}:
		raise BoardError(f"Unsupported HTTP method: {http_method}")

	client_session = session or requests.Session()
	try:
		response = client_session.request(
			method=http_method,
			url=url,
			timeout=max(1.0, float(timeout)),
		)
	except requests.RequestException as exc:
		raise BoardError(f"HTTP board connection failed: {exc}") from exc

	if response.status_code >= 400:
		detail = response.text.strip() or response.reason
		raise BoardError(f"Board returned HTTP {response.status_code}: {detail}")

	reply = response.text.strip()
	return reply if reply else f"HTTP {response.status_code} OK"


def parse_serial_target(target: str) -> tuple[str, int]:
	"""Parse `COM3@9600` or `COM3` into `(port, baudrate)`."""
	cleaned = target.strip()
	if not cleaned:
		raise BoardError("Serial port is empty.")
	if "@" in cleaned:
		port, baud_str = cleaned.split("@", 1)
		port = port.strip()
		try:
			baudrate = int(baud_str.strip())
		except ValueError as exc:
			raise BoardError(f"Invalid baudrate in {target!r}") from exc
		if baudrate <= 0:
			raise BoardError(f"Baudrate must be positive: {baudrate}")
		return port, baudrate
	return cleaned, 9600


def list_serial_ports() -> list[str]:
	"""Return a list of available serial/COM ports with descriptions."""
	try:
		from serial.tools import list_ports
	except ImportError as exc:
		raise BoardError("pyserial is not available in this environment.") from exc

	ports = list(list_ports.comports())
	return [f"{p.device} - {p.description}" if p.description else p.device for p in ports]


def send_serial_board_command(
	target: str,
	command: str,
	timeout: float = 2.0,
	serial_factory: Any = None,
) -> str:
	"""Send a line-terminated command to an Arduino/ESP32 board over USB Serial."""
	port, baudrate = parse_serial_target(target)
	cmd_text = command.strip()
	if not cmd_text:
		raise BoardError("Serial command cannot be empty.")

	if serial_factory is None:
		try:
			import serial
		except ImportError as exc:
			raise BoardError("pyserial is not available in this environment.") from exc
		serial_factory = serial.Serial

	try:
		with serial_factory(port, baudrate=baudrate, timeout=max(0.5, float(timeout))) as ser:
			ser.write((cmd_text + "\n").encode("utf-8"))
			ser.flush()
			raw_reply = ser.readline()
	except Exception as exc:  # noqa: BLE001
		raise BoardError(f"Serial communication failed on {port}: {exc}") from exc

	reply = raw_reply.decode("utf-8", errors="replace").strip() if raw_reply else ""
	return reply if reply else f"Sent '{cmd_text}' to {port}"


def execute_board_action(
	preset: BoardPreset,
	action: str,
	timeout: float = 5.0,
	session: requests.Session | None = None,
	serial_factory: Any = None,
) -> str:
	"""Execute `on`, `off`, or `toggle` on a `BoardPreset` and return status text."""
	command = preset.command_for_action(action)
	if preset.transport == "http":
		return send_http_board_command(
			base_url=preset.target,
			command=command,
			method=preset.method,
			timeout=timeout,
			session=session,
		)
	if preset.transport == "serial":
		return send_serial_board_command(
			target=preset.target,
			command=command,
			timeout=min(timeout, 3.0),
			serial_factory=serial_factory,
		)
	raise BoardError(f"Unsupported transport: {preset.transport}")
