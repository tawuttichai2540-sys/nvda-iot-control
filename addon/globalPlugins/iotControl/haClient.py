# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2026 NV Access Limited
# This file is covered by the GNU General Public License.
# See the file COPYING for more details.

"""Home Assistant REST API client for the NVDA IoT Control plugin."""

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import requests


CONTROLLABLE_DOMAINS = frozenset({
	"automation",
	"button",
	"climate",
	"cover",
	"fan",
	"input_boolean",
	"light",
	"lock",
	"media_player",
	"scene",
	"script",
	"switch",
})

_DOMAIN_ACTIONS: dict[str, dict[str, str]] = {
	"cover": {"on": "open_cover", "off": "close_cover", "toggle": "toggle"},
	"lock": {"on": "lock", "off": "unlock", "toggle": "lock"},
	"button": {"on": "press", "off": "press", "toggle": "press"},
	"scene": {"on": "turn_on", "off": "turn_on", "toggle": "turn_on"},
	"script": {"on": "turn_on", "off": "turn_off", "toggle": "turn_on"},
}


class HomeAssistantError(Exception):
	"""Raised when a Home Assistant API request fails or configuration is invalid."""


@dataclass(frozen=True)
class IoTDevice:
	"""Represents a Home Assistant entity."""

	entity_id: str
	state: str
	friendly_name: str
	domain: str
	unit_of_measurement: str = ""

	@classmethod
	def from_state_dict(cls, data: dict[str, Any]) -> "IoTDevice":
		"""Create an IoTDevice from a Home Assistant `/api/states` item."""
		entity_id = str(data.get("entity_id", "")).strip()
		domain = entity_id.split(".", 1)[0] if "." in entity_id else ""
		attributes = data.get("attributes") or {}
		friendly_name = str(attributes.get("friendly_name") or entity_id)
		state = str(data.get("state", "unknown"))
		unit = str(attributes.get("unit_of_measurement") or "").strip()
		return cls(
			entity_id=entity_id,
			state=state,
			friendly_name=friendly_name,
			domain=domain,
			unit_of_measurement=unit,
		)

	@property
	def is_controllable(self) -> bool:
		"""Return True if this entity's domain supports control actions."""
		return self.domain in CONTROLLABLE_DOMAINS

	@property
	def formatted_state(self) -> str:
		"""State combined with unit of measurement when available."""
		return f"{self.state} {self.unit_of_measurement}" if self.unit_of_measurement else self.state

	@property
	def display_label(self) -> str:
		"""Human-readable label suitable for screen readers."""
		return f"{self.friendly_name} ({self.formatted_state}) [{self.entity_id}]"


def resolve_service_for_action(domain: str, action: str, current_state: str = "") -> tuple[str, str]:
	"""Return `(service_domain, service_name)` for a high-level action (`on`, `off`, `toggle`)."""
	normalized_action = action.lower().strip()
	if normalized_action not in {"on", "off", "toggle"}:
		raise ValueError(f"Unsupported action: {action}")

	if domain == "lock" and normalized_action == "toggle":
		service_name = "unlock" if current_state == "locked" else "lock"
		return domain, service_name

	if domain in _DOMAIN_ACTIONS:
		return domain, _DOMAIN_ACTIONS[domain][normalized_action]

	default_map = {"on": "turn_on", "off": "turn_off", "toggle": "toggle"}
	return domain, default_map[normalized_action]


class HomeAssistantClient:
	"""Minimal synchronous REST API client for Home Assistant."""

	def __init__(
		self,
		base_url: str,
		token: str,
		timeout: float = 5.0,
		verify_ssl: bool = True,
		session: requests.Session | None = None,
	):
		self.base_url = self._normalize_base_url(base_url)
		self.token = token.strip()
		self.timeout = max(1.0, float(timeout))
		self.verify_ssl = bool(verify_ssl)
		self._session = session or requests.Session()

	@staticmethod
	def _normalize_base_url(base_url: str) -> str:
		cleaned = base_url.strip().rstrip("/")
		if not cleaned:
			return ""
		parsed = urlparse(cleaned)
		if parsed.scheme not in {"http", "https"} or not parsed.netloc:
			raise HomeAssistantError("Invalid Home Assistant URL. Must start with http:// or https://")
		return cleaned

	def _validate_configured(self) -> None:
		if not self.base_url:
			raise HomeAssistantError("Home Assistant URL is not configured.")
		if not self.token:
			raise HomeAssistantError("Home Assistant access token is not configured.")

	def _headers(self) -> dict[str, str]:
		return {
			"Authorization": f"Bearer {self.token}",
			"Content-Type": "application/json",
		}

	def _request(self, method: str, path: str, json_body: dict[str, Any] | None = None) -> Any:
		self._validate_configured()
		url = f"{self.base_url}{path}"
		try:
			response = self._session.request(
				method=method,
				url=url,
				headers=self._headers(),
				json=json_body,
				timeout=self.timeout,
				verify=self.verify_ssl,
			)
		except requests.RequestException as exc:
			raise HomeAssistantError(f"Connection failed: {exc}") from exc

		if response.status_code == 401:
			raise HomeAssistantError("Authentication failed (401). Check your access token.")
		if response.status_code >= 400:
			detail = response.text.strip() or response.reason
			raise HomeAssistantError(f"Home Assistant error ({response.status_code}): {detail}")

		if not response.content:
			return None
		try:
			return response.json()
		except ValueError as exc:
			raise HomeAssistantError("Invalid JSON response from Home Assistant.") from exc

	def get_states(self, controllable_only: bool = True) -> list[IoTDevice]:
		"""Fetch entity states from Home Assistant, sorted by friendly name."""
		raw_states = self._request("GET", "/api/states")
		if not isinstance(raw_states, list):
			raise HomeAssistantError("Unexpected response format from /api/states.")

		devices = [IoTDevice.from_state_dict(item) for item in raw_states if isinstance(item, dict)]
		if controllable_only:
			devices = [d for d in devices if d.domain in CONTROLLABLE_DOMAINS]
		devices.sort(key=lambda d: (d.friendly_name.lower(), d.entity_id.lower()))
		return devices

	def get_entity_state(self, entity_id: str) -> IoTDevice:
		"""Fetch the current state of a single entity."""
		cleaned_id = entity_id.strip()
		if "." not in cleaned_id:
			raise HomeAssistantError(f"Invalid entity ID: {entity_id!r}")
		data = self._request("GET", f"/api/states/{cleaned_id}")
		if not isinstance(data, dict):
			raise HomeAssistantError(f"Unexpected state payload for {cleaned_id}")
		return IoTDevice.from_state_dict(data)

	def control_device(self, entity_id: str, action: str) -> IoTDevice:
		"""Execute `on`, `off`, or `toggle` on `entity_id` and return the updated state."""
		cleaned_id = entity_id.strip()
		if "." not in cleaned_id:
			raise HomeAssistantError(f"Invalid entity ID: {entity_id!r}")
		domain = cleaned_id.split(".", 1)[0]
		if domain not in CONTROLLABLE_DOMAINS:
			raise HomeAssistantError(f"{cleaned_id} is a read-only entity ({domain}) and cannot be controlled.")

		current_state = ""
		if domain == "lock" and action == "toggle":
			current_state = self.get_entity_state(cleaned_id).state

		service_domain, service_name = resolve_service_for_action(domain, action, current_state)
		self._request(
			"POST",
			f"/api/services/{service_domain}/{service_name}",
			json_body={"entity_id": cleaned_id},
		)
		return self.get_entity_state(cleaned_id)
