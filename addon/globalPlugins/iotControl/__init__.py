# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2026 NV Access Limited
# This file is covered by the GNU General Public License.
# See the file COPYING for more details.

"""NVDA Global Plugin for controlling Home Assistant IoT devices."""

import threading

import wx

import config
import globalPluginHandler
import gui
from gui.settingsDialogs import NVDASettingsDialog
from logHandler import log
from scriptHandler import script
import ui

from .boardClient import BoardError, execute_board_action
from .dialogs import IoTControlDialog, IoTSettingsPanel, build_client_from_config, load_board_presets
from .haClient import HomeAssistantError
from .monitor import IoTMonitor
from .obdClient import ELM327Client, OBDError


# Translators: Input gestures category for IoT Control commands.
SCRCAT_IOT = _("IoT Control")


def _ensure_config_spec() -> None:
	"""Register `iotControl` configuration schema if not already present."""
	if "iotControl" not in config.conf.spec:
		config.conf.spec["iotControl"] = {
			"baseUrl": "string(default='')",
			"token": "string(default='')",
			"timeout": "integer(default=5, min=1, max=60)",
			"verifySsl": "boolean(default=True)",
			"favoriteDevice1": "string(default='')",
			"favoriteDevice2": "string(default='')",
			"boardPresets": "string(default='[]')",
			"obdPort": "string(default='COM3@38400')",
			"autoMonitor": "boolean(default=False)",
			"monitorInterval": "integer(default=15, min=5, max=300)",
			"watchComPorts": "boolean(default=True)",
			"watchObd": "boolean(default=False)",
		}


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	"""Global plugin providing Home Assistant IoT device control via GUI and shortcuts."""

	def __init__(self):
		super().__init__()
		_ensure_config_spec()
		self._dialog: IoTControlDialog | None = None
		self._tools_menu_item: wx.MenuItem | None = None
		self._monitor: IoTMonitor | None = None

		if IoTSettingsPanel not in NVDASettingsDialog.categoryClasses:
			NVDASettingsDialog.categoryClasses.append(IoTSettingsPanel)

		self._add_tools_menu_item()
		if bool(config.conf["iotControl"]["autoMonitor"]):
			self._start_monitor()

	def _add_tools_menu_item(self) -> None:
		try:
			tools_menu = gui.mainFrame.sysTrayIcon.toolsMenu
			self._tools_menu_item = tools_menu.Append(
				wx.ID_ANY,
				# Translators: Menu item in NVDA Tools menu to open IoT Device Control.
				_("&IoT Device Control..."),
				# Translators: Tooltip/help text for IoT Device Control menu item.
				_("Open the Home Assistant IoT device control dialog"),
			)
			gui.mainFrame.sysTrayIcon.Bind(
				wx.EVT_MENU,
				self._on_open_dialog_menu,
				self._tools_menu_item,
			)
		except Exception:  # noqa: BLE001
			log.debugWarning("Unable to add IoT Control item to NVDA Tools menu", exc_info=True)

	def terminate(self) -> None:
		self._stop_monitor()

		if IoTSettingsPanel in NVDASettingsDialog.categoryClasses:
			NVDASettingsDialog.categoryClasses.remove(IoTSettingsPanel)

		if self._tools_menu_item is not None:
			try:
				gui.mainFrame.sysTrayIcon.toolsMenu.Remove(self._tools_menu_item)
			except Exception:  # noqa: BLE001
				log.debugWarning("Failed to remove IoT Control menu item", exc_info=True)
			self._tools_menu_item = None

		if self._dialog is not None:
			try:
				self._dialog.Destroy()
			except Exception:  # noqa: BLE001
				pass
			self._dialog = None

		super().terminate()

	def _on_open_dialog_menu(self, evt: wx.CommandEvent) -> None:
		self._show_control_dialog()

	def _show_control_dialog(self) -> None:
		def _open() -> None:
			if self._dialog and self._dialog.IsShown():
				self._dialog.Raise()
				return
			gui.mainFrame.prePopup()
			try:
				self._dialog = IoTControlDialog(gui.mainFrame)
				self._dialog.Show()
				self._dialog.Raise()
			finally:
				gui.mainFrame.postPopup()

		wx.CallAfter(_open)

	def _run_favorite_command(self, conf_key: str, toggle: bool) -> None:
		entity_id = str(config.conf["iotControl"][conf_key]).strip()
		if not entity_id:
			# Translators: Spoken when a favorite IoT device shortcut is pressed before configuration.
			ui.message(_("No favorite device configured. Set it in NVDA Settings under IoT Control."))
			return

		def _worker() -> None:
			try:
				client = build_client_from_config()
				if toggle:
					device = client.control_device(entity_id, "toggle")
				else:
					device = client.get_entity_state(entity_id)
				# Translators: Spoken after toggling or querying a favorite IoT device.
				msg = _("{name} is {state}").format(name=device.friendly_name, state=device.state)
				wx.CallAfter(ui.message, msg)
			except HomeAssistantError as exc:
				wx.CallAfter(ui.message, str(exc))
			except Exception as exc:  # noqa: BLE001
				log.error("Unexpected error running IoT shortcut", exc_info=True)
				wx.CallAfter(ui.message, str(exc))

		threading.Thread(target=_worker, daemon=True).start()

	def _start_monitor(self) -> None:
		if self._monitor is not None and self._monitor.is_running:
			return
		conf = config.conf["iotControl"]
		self._monitor = IoTMonitor(
			on_alert=lambda msg: wx.CallAfter(ui.message, msg),
			interval_seconds=float(conf["monitorInterval"]),
			watch_com_ports=bool(conf["watchComPorts"]),
			ha_client_factory=build_client_from_config,
			favorite_entities_getter=lambda: [
				str(config.conf["iotControl"]["favoriteDevice1"]),
				str(config.conf["iotControl"]["favoriteDevice2"]),
			],
			watch_obd=bool(conf["watchObd"]),
			obd_target_getter=lambda: str(config.conf["iotControl"]["obdPort"]),
		)
		self._monitor.start()

	def _stop_monitor(self) -> None:
		if self._monitor is not None:
			self._monitor.stop()
			self._monitor = None

	@script(
		# Translators: Input help description for toggling Auto-Monitor.
		description=_("Toggles background Auto-Monitor for USB/COM, Home Assistant, and OBD2 alerts"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+alt+m",
	)
	def script_toggleAutoMonitor(self, gesture) -> None:
		if self._monitor is not None and self._monitor.is_running:
			self._stop_monitor()
			config.conf["iotControl"]["autoMonitor"] = False
			# Translators: Spoken when Auto-Monitor is turned off.
			ui.message(_("Auto-monitor disabled"))
		else:
			config.conf["iotControl"]["autoMonitor"] = True
			self._start_monitor()
			# Translators: Spoken when Auto-Monitor is turned on.
			ui.message(_("Auto-monitor enabled"))

	@script(
		# Translators: Input help description for reading OBD2 car summary.
		description=_("Reads OBD2 car summary (Battery, RPM, Speed, Coolant Temp)"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+alt+o",
	)
	def script_readObdSummary(self, gesture) -> None:
		target = str(config.conf["iotControl"]["obdPort"]).strip()
		if not target:
			# Translators: Spoken when OBD2 port is not configured.
			ui.message(_("OBD2 port not configured. Set it in NVDA Settings under IoT Control."))
			return

		timeout = min(float(config.conf["iotControl"]["timeout"]), 3.0)

		def _worker() -> None:
			try:
				readings = ELM327Client(target=target, timeout=timeout).read_summary()
				wx.CallAfter(ui.message, ", ".join(readings))
			except (BoardError, OBDError) as exc:
				wx.CallAfter(ui.message, str(exc))
			except Exception as exc:  # noqa: BLE001
				log.error("Unexpected error reading OBD2 summary", exc_info=True)
				wx.CallAfter(ui.message, str(exc))

		threading.Thread(target=_worker, daemon=True).start()

	def _start_monitor(self) -> None:
		if self._monitor is not None and self._monitor.is_running:
			return
		conf = config.conf["iotControl"]
		self._monitor = IoTMonitor(
			on_alert=lambda msg: wx.CallAfter(ui.message, msg),
			interval_seconds=float(conf["monitorInterval"]),
			watch_com_ports=bool(conf["watchComPorts"]),
			ha_client_factory=build_client_from_config,
			favorite_entities_getter=lambda: [
				str(config.conf["iotControl"]["favoriteDevice1"]),
				str(config.conf["iotControl"]["favoriteDevice2"]),
			],
			watch_obd=bool(conf["watchObd"]),
			obd_target_getter=lambda: str(config.conf["iotControl"]["obdPort"]),
		)
		self._monitor.start()

	def _stop_monitor(self) -> None:
		if self._monitor is not None:
			self._monitor.stop()
			self._monitor = None

	@script(
		# Translators: Input help description for toggling Auto-Monitor.
		description=_("Toggles background Auto-Monitor for USB/COM, Home Assistant, and OBD2 alerts"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+alt+m",
	)
	def script_toggleAutoMonitor(self, gesture) -> None:
		if self._monitor is not None and self._monitor.is_running:
			self._stop_monitor()
			config.conf["iotControl"]["autoMonitor"] = False
			# Translators: Spoken when Auto-Monitor is turned off.
			ui.message(_("Auto-monitor disabled"))
		else:
			config.conf["iotControl"]["autoMonitor"] = True
			self._start_monitor()
			# Translators: Spoken when Auto-Monitor is turned on.
			ui.message(_("Auto-monitor enabled"))

	@script(
		# Translators: Input help description for opening the IoT Device Control dialog.
		description=_("Opens the IoT Device Control dialog"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+alt+i",
	)
	def script_openIoTDialog(self, gesture) -> None:
		self._show_control_dialog()

	@script(
		# Translators: Input help description for toggling Favorite IoT Device 1.
		description=_("Toggles Favorite IoT Device 1"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+alt+1",
	)
	def script_toggleFavorite1(self, gesture) -> None:
		self._run_favorite_command("favoriteDevice1", toggle=True)

	@script(
		# Translators: Input help description for toggling Favorite IoT Device 2.
		description=_("Toggles Favorite IoT Device 2"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+alt+2",
	)
	def script_toggleFavorite2(self, gesture) -> None:
		self._run_favorite_command("favoriteDevice2", toggle=True)

	@script(
		# Translators: Input help description for announcing Favorite IoT Device 1 state.
		description=_("Reports the current state of Favorite IoT Device 1"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+shift+alt+1",
	)
	def script_reportFavorite1State(self, gesture) -> None:
		self._run_favorite_command("favoriteDevice1", toggle=False)

	@script(
		# Translators: Input help description for announcing Favorite IoT Device 2 state.
		description=_("Reports the current state of Favorite IoT Device 2"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+shift+alt+2",
	)
	def script_reportFavorite2State(self, gesture) -> None:
		self._run_favorite_command("favoriteDevice2", toggle=False)

	@script(
		# Translators: Input help description for toggling the first Direct IoT Board.
		description=_("Toggles the first Direct IoT Board (HTTP or USB Serial)"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+alt+b",
	)
	def script_toggleFirstBoard(self, gesture) -> None:
		presets = load_board_presets()
		if not presets:
			# Translators: Spoken when no direct IoT board has been added yet.
			ui.message(_("No direct IoT boards configured. Press NVDA+Alt+I to add one."))
			return

		board = presets[0]
		timeout = float(config.conf["iotControl"]["timeout"])

		def _worker() -> None:
			try:
				reply = execute_board_action(board, "toggle", timeout=timeout)
				wx.CallAfter(ui.message, f"{board.name}: {reply}")
			except BoardError as exc:
				wx.CallAfter(ui.message, str(exc))
			except Exception as exc:  # noqa: BLE001
				log.error("Unexpected error running Direct Board shortcut", exc_info=True)
				wx.CallAfter(ui.message, str(exc))

		threading.Thread(target=_worker, daemon=True).start()

	def _start_monitor(self) -> None:
		if self._monitor is not None and self._monitor.is_running:
			return
		conf = config.conf["iotControl"]
		self._monitor = IoTMonitor(
			on_alert=lambda msg: wx.CallAfter(ui.message, msg),
			interval_seconds=float(conf["monitorInterval"]),
			watch_com_ports=bool(conf["watchComPorts"]),
			ha_client_factory=build_client_from_config,
			favorite_entities_getter=lambda: [
				str(config.conf["iotControl"]["favoriteDevice1"]),
				str(config.conf["iotControl"]["favoriteDevice2"]),
			],
			watch_obd=bool(conf["watchObd"]),
			obd_target_getter=lambda: str(config.conf["iotControl"]["obdPort"]),
		)
		self._monitor.start()

	def _stop_monitor(self) -> None:
		if self._monitor is not None:
			self._monitor.stop()
			self._monitor = None

	@script(
		# Translators: Input help description for toggling Auto-Monitor.
		description=_("Toggles background Auto-Monitor for USB/COM, Home Assistant, and OBD2 alerts"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+alt+m",
	)
	def script_toggleAutoMonitor(self, gesture) -> None:
		if self._monitor is not None and self._monitor.is_running:
			self._stop_monitor()
			config.conf["iotControl"]["autoMonitor"] = False
			# Translators: Spoken when Auto-Monitor is turned off.
			ui.message(_("Auto-monitor disabled"))
		else:
			config.conf["iotControl"]["autoMonitor"] = True
			self._start_monitor()
			# Translators: Spoken when Auto-Monitor is turned on.
			ui.message(_("Auto-monitor enabled"))

	@script(
		# Translators: Input help description for reading OBD2 car summary.
		description=_("Reads OBD2 car summary (Battery, RPM, Speed, Coolant Temp)"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+alt+o",
	)
	def script_readObdSummary(self, gesture) -> None:
		target = str(config.conf["iotControl"]["obdPort"]).strip()
		if not target:
			# Translators: Spoken when OBD2 port is not configured.
			ui.message(_("OBD2 port not configured. Set it in NVDA Settings under IoT Control."))
			return

		timeout = min(float(config.conf["iotControl"]["timeout"]), 3.0)

		def _worker() -> None:
			try:
				readings = ELM327Client(target=target, timeout=timeout).read_summary()
				wx.CallAfter(ui.message, ", ".join(readings))
			except (BoardError, OBDError) as exc:
				wx.CallAfter(ui.message, str(exc))
			except Exception as exc:  # noqa: BLE001
				log.error("Unexpected error reading OBD2 summary", exc_info=True)
				wx.CallAfter(ui.message, str(exc))

		threading.Thread(target=_worker, daemon=True).start()

	def _start_monitor(self) -> None:
		if self._monitor is not None and self._monitor.is_running:
			return
		conf = config.conf["iotControl"]
		self._monitor = IoTMonitor(
			on_alert=lambda msg: wx.CallAfter(ui.message, msg),
			interval_seconds=float(conf["monitorInterval"]),
			watch_com_ports=bool(conf["watchComPorts"]),
			ha_client_factory=build_client_from_config,
			favorite_entities_getter=lambda: [
				str(config.conf["iotControl"]["favoriteDevice1"]),
				str(config.conf["iotControl"]["favoriteDevice2"]),
			],
			watch_obd=bool(conf["watchObd"]),
			obd_target_getter=lambda: str(config.conf["iotControl"]["obdPort"]),
		)
		self._monitor.start()

	def _stop_monitor(self) -> None:
		if self._monitor is not None:
			self._monitor.stop()
			self._monitor = None

	@script(
		# Translators: Input help description for toggling Auto-Monitor.
		description=_("Toggles background Auto-Monitor for USB/COM, Home Assistant, and OBD2 alerts"),
		category=SCRCAT_IOT,
		gesture="kb:NVDA+alt+m",
	)
	def script_toggleAutoMonitor(self, gesture) -> None:
		if self._monitor is not None and self._monitor.is_running:
			self._stop_monitor()
			config.conf["iotControl"]["autoMonitor"] = False
			# Translators: Spoken when Auto-Monitor is turned off.
			ui.message(_("Auto-monitor disabled"))
		else:
			config.conf["iotControl"]["autoMonitor"] = True
			self._start_monitor()
			# Translators: Spoken when Auto-Monitor is turned on.
			ui.message(_("Auto-monitor enabled"))
