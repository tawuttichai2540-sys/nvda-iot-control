# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2026 NV Access Limited
# This file is covered by the GNU General Public License.
# See the file COPYING for more details.

"""Background auto-monitoring for USB/COM ports, Home Assistant, and OBD2 alerts."""

import re
import threading
from collections.abc import Callable

from .boardClient import BoardError, list_serial_ports
from .haClient import HomeAssistantClient, HomeAssistantError
from .logger import CsvDataLogger
from .obdClient import ELM327Client, OBDError


class IoTMonitor:
	"""Periodically checks configured IoT sources and emits alerts on changes or thresholds."""

	def __init__(
		self,
		on_alert: Callable[[str], None],
		interval_seconds: float = 15.0,
		watch_com_ports: bool = True,
		ha_client_factory: Callable[[], HomeAssistantClient] | None = None,
		favorite_entities_getter: Callable[[], list[str]] | None = None,
		watch_obd: bool = False,
		obd_target_getter: Callable[[], str] | None = None,
		min_battery_volts: float = 11.8,
		max_coolant_temp_c: int = 100,
		ports_provider: Callable[[], list[str]] = list_serial_ports,
		csv_logger: CsvDataLogger | None = None,
	):
		self._on_alert = on_alert
		self.interval_seconds = max(5.0, float(interval_seconds))
		self.watch_com_ports = watch_com_ports
		self._ha_client_factory = ha_client_factory
		self._favorite_entities_getter = favorite_entities_getter
		self.watch_obd = watch_obd
		self._obd_target_getter = obd_target_getter
		self.min_battery_volts = min_battery_volts
		self.max_coolant_temp_c = max_coolant_temp_c
		self._ports_provider = ports_provider
		self._csv_logger = csv_logger

		self._stop_event = threading.Event()
		self._thread: threading.Thread | None = None
		self._known_ports: set[str] | None = None
		self._known_states: dict[str, str] = {}

	@property
	def is_running(self) -> bool:
		return self._thread is not None and self._thread.is_alive()

	def start(self) -> None:
		"""Start background monitoring if not already running."""
		if self.is_running:
			return
		self._stop_event.clear()
		self._thread = threading.Thread(target=self._run_loop, daemon=True)
		self._thread.start()

	def stop(self) -> None:
		"""Signal the background monitor thread to stop."""
		self._stop_event.set()
		if self._thread is not None and self._thread.is_alive():
			self._thread.join(timeout=1.5)
		self._thread = None

	def _run_loop(self) -> None:
		while not self._stop_event.is_set():
			for alert in self.check_once():
				if self._stop_event.is_set():
					break
				if self._csv_logger is not None:
					try:
						self._csv_logger.log_entry("monitor", alert)
					except OSError:
						pass
				self._on_alert(alert)
			if self._stop_event.wait(self.interval_seconds):
				break

	def check_once(self) -> list[str]:
		"""Run one monitoring pass and return any alert messages."""
		alerts: list[str] = []
		if self.watch_com_ports:
			alerts.extend(self._check_com_ports())
		if self._ha_client_factory and self._favorite_entities_getter:
			alerts.extend(self._check_ha_favorites())
		if self.watch_obd and self._obd_target_getter:
			alerts.extend(self._check_obd())
		return alerts

	def _check_com_ports(self) -> list[str]:
		try:
			current = set(self._ports_provider())
		except BoardError:
			return []

		if self._known_ports is None:
			self._known_ports = current
			return []

		alerts: list[str] = []
		for added in sorted(current - self._known_ports):
			alerts.append(f"USB/Serial connected: {added}")
		for removed in sorted(self._known_ports - current):
			alerts.append(f"USB/Serial disconnected: {removed}")
		self._known_ports = current
		return alerts

	def _check_ha_favorites(self) -> list[str]:
		assert self._ha_client_factory is not None
		assert self._favorite_entities_getter is not None
		entities = [e.strip() for e in self._favorite_entities_getter() if e and e.strip()]
		if not entities:
			return []

		try:
			client = self._ha_client_factory()
		except HomeAssistantError:
			return []

		alerts: list[str] = []
		for entity_id in entities:
			try:
				dev = client.get_entity_state(entity_id)
			except HomeAssistantError:
				continue
			prev = self._known_states.get(entity_id)
			if prev is not None and prev != dev.formatted_state:
				alerts.append(f"{dev.friendly_name} changed to {dev.formatted_state}")
			self._known_states[entity_id] = dev.formatted_state
		return alerts

	def _check_obd(self) -> list[str]:
		assert self._obd_target_getter is not None
		target = self._obd_target_getter().strip()
		if not target:
			return []

		try:
			readings = ELM327Client(target=target, timeout=2.0).read_summary()
		except (BoardError, OBDError):
			return []

		alerts: list[str] = []
		for item in readings:
			if item.startswith("Battery:"):
				match = re.search(r"(\d+(?:\.\d+)?)\s*V", item)
				if match and float(match.group(1)) < self.min_battery_volts:
					alerts.append(f"Warning: Car battery low ({match.group(1)} V)")
			elif item.startswith("Coolant Temp:"):
				match = re.search(r"(-?\d+)\s*°C", item)
				if match and int(match.group(1)) >= self.max_coolant_temp_c:
					alerts.append(f"Warning: Coolant temperature high ({match.group(1)} °C)")
		return alerts
