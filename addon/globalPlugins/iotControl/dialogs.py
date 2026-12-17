# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2026 NV Access Limited
# This file is covered by the GNU General Public License.
# See the file COPYING for more details.

"""GUI dialogs and settings panel for the NVDA IoT Control plugin."""

import threading
from collections.abc import Callable

import wx

import config
import gui
from gui import guiHelper
from gui.settingsDialogs import SettingsPanel
from logHandler import log
import ui

from .boardClient import (
	BoardError,
	BoardPreset,
	execute_board_action,
	list_serial_ports,
	parse_presets_json,
	serialize_presets_json,
)
from .haClient import HomeAssistantClient, HomeAssistantError, IoTDevice
from .obdClient import ELM327Client, OBDError


def load_board_presets() -> list[BoardPreset]:
	"""Load saved direct IoT board presets from NVDA configuration."""
	return parse_presets_json(str(config.conf["iotControl"]["boardPresets"]))


def save_board_presets(presets: list[BoardPreset]) -> None:
	"""Persist direct IoT board presets into NVDA configuration."""
	config.conf["iotControl"]["boardPresets"] = serialize_presets_json(presets)


def build_client_from_config() -> HomeAssistantClient:
	"""Create a HomeAssistantClient from the current NVDA `iotControl` configuration."""
	conf = config.conf["iotControl"]
	return HomeAssistantClient(
		base_url=conf["baseUrl"],
		token=conf["token"],
		timeout=conf["timeout"],
		verify_ssl=conf["verifySsl"],
	)


class IoTSettingsPanel(SettingsPanel):
	"""NVDA Settings panel for configuring Home Assistant IoT integration."""

	# Translators: Title of the IoT Control settings category in NVDA Settings.
	title = _("IoT Control")

	def makeSettings(self, settingsSizer: wx.BoxSizer) -> None:
		sHelper = guiHelper.BoxSizerHelper(self, sizer=settingsSizer)
		conf = config.conf["iotControl"]

		# Translators: Label for Home Assistant server URL text box.
		self.urlEdit = sHelper.addLabeledControl(_("Home Assistant &URL:"), wx.TextCtrl)
		self.urlEdit.SetValue(conf["baseUrl"])

		# Translators: Label for Home Assistant Long-Lived Access Token text box.
		self.tokenEdit = sHelper.addLabeledControl(
			_("Long-Lived Access &Token:"),
			wx.TextCtrl,
			style=wx.TE_PASSWORD,
		)
		self.tokenEdit.SetValue(conf["token"])

		# Translators: Label for HTTP request timeout in seconds.
		self.timeoutSpin = sHelper.addLabeledControl(
			_("Request time&out (seconds):"),
			wx.SpinCtrl,
			min=1,
			max=60,
			initial=int(conf["timeout"]),
		)

		# Translators: Checkbox to enable or disable SSL certificate verification.
		self.verifySslCheck = sHelper.addItem(wx.CheckBox(self, label=_("&Verify SSL certificate")))
		self.verifySslCheck.SetValue(bool(conf["verifySsl"]))

		# Translators: Label for first favorite entity ID bound to quick toggle shortcut.
		self.fav1Edit = sHelper.addLabeledControl(_("Favorite Device &1 (entity_id):"), wx.TextCtrl)
		self.fav1Edit.SetValue(conf["favoriteDevice1"])

		# Translators: Label for second favorite entity ID bound to quick toggle shortcut.
		self.fav2Edit = sHelper.addLabeledControl(_("Favorite Device &2 (entity_id):"), wx.TextCtrl)
		self.fav2Edit.SetValue(conf["favoriteDevice2"])

		# Translators: Label for default OBD2 COM port and baudrate.
		self.obdPortEdit = sHelper.addLabeledControl(_("OBD2 Adapter &Port (e.g. COM3@38400):"), wx.TextCtrl)
		self.obdPortEdit.SetValue(conf["obdPort"])

		# Translators: Checkbox to enable background auto-monitoring.
		self.autoMonitorCheck = sHelper.addItem(
			wx.CheckBox(self, label=_("Enable &Auto-Monitor (USB/COM, Favorite Devices, OBD2)")),
		)
		self.autoMonitorCheck.SetValue(bool(conf["autoMonitor"]))

		# Translators: Spin control for auto-monitor check interval in seconds.
		self.monitorIntervalSpin = sHelper.addLabeledControl(
			_("Auto-Monitor &interval (seconds):"),
			wx.SpinCtrl,
			min=5,
			max=300,
			initial=int(conf["monitorInterval"]),
		)

		# Translators: Checkbox to watch USB/COM port plug and unplug events.
		self.watchComCheck = sHelper.addItem(wx.CheckBox(self, label=_("&Watch USB/COM port changes")))
		self.watchComCheck.SetValue(bool(conf["watchComPorts"]))

		# Translators: Checkbox to watch OBD2 vehicle battery and temperature alerts.
		self.watchObdCheck = sHelper.addItem(wx.CheckBox(self, label=_("Watch &OBD2 vehicle alerts")))
		self.watchObdCheck.SetValue(bool(conf["watchObd"]))

	def onSave(self) -> None:
		conf = config.conf["iotControl"]
		conf["baseUrl"] = self.urlEdit.GetValue().strip()
		conf["token"] = self.tokenEdit.GetValue().strip()
		conf["timeout"] = self.timeoutSpin.GetValue()
		conf["verifySsl"] = self.verifySslCheck.IsChecked()
		conf["favoriteDevice1"] = self.fav1Edit.GetValue().strip()
		conf["favoriteDevice2"] = self.fav2Edit.GetValue().strip()
		conf["obdPort"] = self.obdPortEdit.GetValue().strip()
		conf["autoMonitor"] = self.autoMonitorCheck.IsChecked()
		conf["monitorInterval"] = self.monitorIntervalSpin.GetValue()
		conf["watchComPorts"] = self.watchComCheck.IsChecked()
		conf["watchObd"] = self.watchObdCheck.IsChecked()


class AddBoardDialog(wx.Dialog):
	"""Dialog for adding a direct HTTP or USB Serial IoT board preset."""

	def __init__(self, parent: wx.Window):
		super().__init__(
			parent,
			# Translators: Title of the Add Direct IoT Board dialog.
			title=_("Add IoT Board"),
			style=wx.DEFAULT_DIALOG_STYLE,
		)
		self.created_preset: BoardPreset | None = None
		self._build_ui()
		self.CentreOnParent()

	def _build_ui(self) -> None:
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)

		# Translators: Board name input label.
		self.nameEdit = sHelper.addLabeledControl(_("Board &Name:"), wx.TextCtrl)

		# Translators: Transport type choice (HTTP or Serial).
		self.transportChoice = sHelper.addLabeledControl(
			_("&Connection Type:"),
			wx.Choice,
			choices=["HTTP (Wi-Fi / ESP32 / ESP8266)", "USB Serial (COM Port / Arduino)"],
		)
		self.transportChoice.SetSelection(0)
		self.transportChoice.Bind(wx.EVT_CHOICE, self._on_transport_changed)

		# Translators: Target URL or COM port label.
		self.targetEdit = sHelper.addLabeledControl(_("&URL or COM Port (e.g. http://192.168.1.50 or COM3@9600):"), wx.TextCtrl)
		self.targetEdit.SetValue("http://192.168.1.50")

		# Translators: HTTP method choice.
		self.methodChoice = sHelper.addLabeledControl(_("HTTP &Method:"), wx.Choice, choices=["GET", "POST"])
		self.methodChoice.SetSelection(0)

		# Translators: Command/path for Turn On.
		self.onCmdEdit = sHelper.addLabeledControl(_("Turn &On command/path:"), wx.TextCtrl)
		self.onCmdEdit.SetValue("/on")

		# Translators: Command/path for Turn Off.
		self.offCmdEdit = sHelper.addLabeledControl(_("Turn O&ff command/path:"), wx.TextCtrl)
		self.offCmdEdit.SetValue("/off")

		# Translators: Command/path for Toggle.
		self.toggleCmdEdit = sHelper.addLabeledControl(_("&Toggle command/path:"), wx.TextCtrl)
		self.toggleCmdEdit.SetValue("/toggle")

		sHelper.addDialogDismissButtons(wx.OK | wx.CANCEL)
		self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)

		mainSizer.Add(sHelper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL | wx.EXPAND, proportion=1)
		self.SetSizerAndFit(mainSizer)
		self.nameEdit.SetFocus()

	def _on_transport_changed(self, evt: wx.CommandEvent) -> None:
		is_serial = self.transportChoice.GetSelection() == 1
		self.methodChoice.Enable(not is_serial)
		if is_serial:
			if self.targetEdit.GetValue().startswith("http"):
				self.targetEdit.SetValue("COM3@9600")
			if self.onCmdEdit.GetValue() == "/on":
				self.onCmdEdit.SetValue("ON")
				self.offCmdEdit.SetValue("OFF")
				self.toggleCmdEdit.SetValue("TOGGLE")
		else:
			if not self.targetEdit.GetValue().startswith("http"):
				self.targetEdit.SetValue("http://192.168.1.50")
			if self.onCmdEdit.GetValue() == "ON":
				self.onCmdEdit.SetValue("/on")
				self.offCmdEdit.SetValue("/off")
				self.toggleCmdEdit.SetValue("/toggle")

	def _on_ok(self, evt: wx.CommandEvent) -> None:
		name = self.nameEdit.GetValue().strip()
		target = self.targetEdit.GetValue().strip()
		if not name or not target:
			# Translators: Error shown when board name or target is missing.
			ui.message(_("Please enter both Board Name and URL/COM Port."))
			return

		is_serial = self.transportChoice.GetSelection() == 1
		self.created_preset = BoardPreset(
			name=name,
			transport="serial" if is_serial else "http",
			target=target,
			method=self.methodChoice.GetStringSelection() or "GET",
			on_command=self.onCmdEdit.GetValue().strip(),
			off_command=self.offCmdEdit.GetValue().strip(),
			toggle_command=self.toggleCmdEdit.GetValue().strip(),
		)
		self.EndModal(wx.ID_OK)


class IoTControlDialog(wx.Dialog):
	"""Accessible dialog for browsing and controlling Home Assistant and direct IoT boards."""

	def __init__(self, parent: wx.Window):
		super().__init__(
			parent,
			# Translators: Title of the IoT Control dialog.
			title=_("IoT Device Control"),
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
		)
		self._all_devices: list[IoTDevice] = []
		self._filtered_devices: list[IoTDevice] = []
		self._board_presets: list[BoardPreset] = load_board_presets()
		self._is_busy = False

		self._build_ui()
		self.SetMinSize((560, 460))
		self.CentreOnScreen()
		self._refresh_board_list()
		self._refresh_devices()

	def _build_ui(self) -> None:
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)

		self.notebook = wx.Notebook(self)
		self._haPanel = self._build_ha_tab(self.notebook)
		self._boardPanel = self._build_boards_tab(self.notebook)
		self._obdPanel = self._build_obd_tab(self.notebook)
		# Translators: Tab label for Home Assistant devices.
		self.notebook.AddPage(self._haPanel, _("Home Assistant"))
		# Translators: Tab label for direct HTTP/Serial IoT boards.
		self.notebook.AddPage(self._boardPanel, _("Direct Boards (HTTP / Serial)"))
		# Translators: Tab label for OBD2 car diagnostic adapter.
		self.notebook.AddPage(self._obdPanel, _("OBD2 (Car / ELM327)"))
		sHelper.addItem(self.notebook, flag=wx.EXPAND, proportion=1)

		# Translators: Status text shown at the bottom of the IoT Control dialog.
		self.statusLabel = sHelper.addItem(wx.StaticText(self, label=_("Ready")))
		sHelper.addDialogDismissButtons(wx.CLOSE)

		mainSizer.Add(sHelper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL | wx.EXPAND, proportion=1)
		self.SetSizerAndFit(mainSizer)
		self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
		self.deviceList.SetFocus()

	def _build_ha_tab(self, parent: wx.Window) -> wx.Panel:
		panel = wx.Panel(parent)
		sHelper = guiHelper.BoxSizerHelper(panel, orientation=wx.VERTICAL)

		# Translators: Label for search/filter input in the IoT Control dialog.
		self.filterEdit = sHelper.addLabeledControl(_("&Filter devices:"), wx.TextCtrl)
		self.filterEdit.Bind(wx.EVT_TEXT, self._on_filter_changed)

		# Translators: Checkbox to include read-only sensors (e.g. solar power, battery, temperature).
		self.showSensorsCheck = sHelper.addItem(
			wx.CheckBox(panel, label=_("&Show Sensors (Solar, Battery, Temperature)")),
		)
		self.showSensorsCheck.Bind(wx.EVT_CHECKBOX, lambda evt: self._refresh_devices())

		# Translators: Label for the list of IoT devices.
		self.deviceList = sHelper.addLabeledControl(_("&Devices:"), wx.ListBox, style=wx.LB_SINGLE)
		self.deviceList.Bind(wx.EVT_LISTBOX_DCLICK, lambda evt: self._on_device_activate())

		btnHelper = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: Button to toggle the selected IoT device.
		self.toggleBtn = btnHelper.addButton(panel, label=_("&Toggle"))
		self.toggleBtn.Bind(wx.EVT_BUTTON, lambda evt: self._run_device_action("toggle"))

		# Translators: Button to turn on the selected IoT device.
		self.onBtn = btnHelper.addButton(panel, label=_("Turn &On"))
		self.onBtn.Bind(wx.EVT_BUTTON, lambda evt: self._run_device_action("on"))

		# Translators: Button to turn off the selected IoT device.
		self.offBtn = btnHelper.addButton(panel, label=_("Turn O&ff"))
		self.offBtn.Bind(wx.EVT_BUTTON, lambda evt: self._run_device_action("off"))

		# Translators: Button to read the latest state of the selected device or sensor.
		self.readBtn = btnHelper.addButton(panel, label=_("Read S&tate"))
		self.readBtn.Bind(wx.EVT_BUTTON, lambda evt: self._read_selected_device_state())

		# Translators: Button to refresh the list of IoT devices.
		self.refreshBtn = btnHelper.addButton(panel, label=_("&Refresh"))
		self.refreshBtn.Bind(wx.EVT_BUTTON, lambda evt: self._refresh_devices())

		sHelper.addItem(btnHelper)
		panel.SetSizer(sHelper.sizer)
		return panel

	def _build_boards_tab(self, parent: wx.Window) -> wx.Panel:
		panel = wx.Panel(parent)
		sHelper = guiHelper.BoxSizerHelper(panel, orientation=wx.VERTICAL)

		# Translators: Label for the list of direct IoT boards.
		self.boardList = sHelper.addLabeledControl(_("Direct &Boards:"), wx.ListBox, style=wx.LB_SINGLE)
		self.boardList.Bind(wx.EVT_LISTBOX_DCLICK, lambda evt: self._run_board_action("toggle"))

		actionBtns = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: Button to toggle the selected direct IoT board.
		self.boardToggleBtn = actionBtns.addButton(panel, label=_("&Toggle"))
		self.boardToggleBtn.Bind(wx.EVT_BUTTON, lambda evt: self._run_board_action("toggle"))

		# Translators: Button to turn on the selected direct IoT board.
		self.boardOnBtn = actionBtns.addButton(panel, label=_("Turn &On"))
		self.boardOnBtn.Bind(wx.EVT_BUTTON, lambda evt: self._run_board_action("on"))

		# Translators: Button to turn off the selected direct IoT board.
		self.boardOffBtn = actionBtns.addButton(panel, label=_("Turn O&ff"))
		self.boardOffBtn.Bind(wx.EVT_BUTTON, lambda evt: self._run_board_action("off"))

		sHelper.addItem(actionBtns)

		manageBtns = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: Button to add a new direct IoT board.
		self.addBoardBtn = manageBtns.addButton(panel, label=_("&Add Board..."))
		self.addBoardBtn.Bind(wx.EVT_BUTTON, self._on_add_board)

		# Translators: Button to delete the selected direct IoT board.
		self.delBoardBtn = manageBtns.addButton(panel, label=_("&Delete Board"))
		self.delBoardBtn.Bind(wx.EVT_BUTTON, self._on_delete_board)

		# Translators: Button to list available COM/Serial ports.
		self.portsBtn = manageBtns.addButton(panel, label=_("List &COM Ports"))
		self.portsBtn.Bind(wx.EVT_BUTTON, self._on_list_ports)

		sHelper.addItem(manageBtns)
		panel.SetSizer(sHelper.sizer)
		return panel

	def _build_obd_tab(self, parent: wx.Window) -> wx.Panel:
		panel = wx.Panel(parent)
		sHelper = guiHelper.BoxSizerHelper(panel, orientation=wx.VERTICAL)

		# Translators: Label for OBD2 adapter COM port input.
		self.obdTargetEdit = sHelper.addLabeledControl(_("OBD2 &Port (e.g. COM3@38400):"), wx.TextCtrl)
		self.obdTargetEdit.SetValue(str(config.conf["iotControl"]["obdPort"]))

		# Translators: Label for OBD2 readings/codes list.
		self.obdResultList = sHelper.addLabeledControl(_("OBD2 &Readings / Codes:"), wx.ListBox, style=wx.LB_SINGLE)

		obdBtns = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: Button to read live OBD2 summary (Battery, RPM, Speed, Coolant).
		self.obdReadBtn = obdBtns.addButton(panel, label=_("&Read Car Summary"))
		self.obdReadBtn.Bind(wx.EVT_BUTTON, lambda evt: self._on_obd_read_summary())

		# Translators: Button to read OBD2 Diagnostic Trouble Codes.
		self.obdDtcBtn = obdBtns.addButton(panel, label=_("Read &Trouble Codes"))
		self.obdDtcBtn.Bind(wx.EVT_BUTTON, lambda evt: self._on_obd_read_dtcs())

		# Translators: Button to clear OBD2 Diagnostic Trouble Codes.
		self.obdClearBtn = obdBtns.addButton(panel, label=_("C&lear Codes"))
		self.obdClearBtn.Bind(wx.EVT_BUTTON, lambda evt: self._on_obd_clear_dtcs())

		# Translators: Button to list available COM ports.
		self.obdPortsBtn = obdBtns.addButton(panel, label=_("List &COM Ports"))
		self.obdPortsBtn.Bind(wx.EVT_BUTTON, self._on_list_ports)

		sHelper.addItem(obdBtns)
		panel.SetSizer(sHelper.sizer)
		return panel

	def _on_char_hook(self, evt: wx.KeyEvent) -> None:
		if evt.GetKeyCode() == wx.WXK_ESCAPE:
			self.Close()
			return
		evt.Skip()

	def _set_busy(self, busy: bool, status_text: str) -> None:
		self._is_busy = busy
		self.statusLabel.SetLabel(status_text)
		for btn in (
			self.toggleBtn,
			self.onBtn,
			self.offBtn,
			self.readBtn,
			self.refreshBtn,
			self.boardToggleBtn,
			self.boardOnBtn,
			self.boardOffBtn,
			self.obdReadBtn,
			self.obdDtcBtn,
			self.obdClearBtn,
		):
			btn.Enable(not busy)

	def _run_in_background(
		self,
		status_text: str,
		worker: Callable[[], object],
		on_success: Callable[[object], None],
	) -> None:
		if self._is_busy:
			return
		self._set_busy(True, status_text)

		def _task() -> None:
			try:
				result = worker()
			except (HomeAssistantError, BoardError, OBDError) as exc:
				wx.CallAfter(self._handle_error, str(exc))
			except Exception as exc:  # noqa: BLE001
				log.error("Unexpected error in IoT Control dialog", exc_info=True)
				wx.CallAfter(self._handle_error, str(exc))
			else:
				wx.CallAfter(on_success, result)

		threading.Thread(target=_task, daemon=True).start()

	def _handle_error(self, message: str) -> None:
		if not self:
			return
		self._set_busy(False, message)
		ui.message(message)

	def _refresh_devices(self) -> None:
		controllable_only = not self.showSensorsCheck.IsChecked()

		def _worker() -> list[IoTDevice]:
			return build_client_from_config().get_states(controllable_only=controllable_only)

		def _done(devices: object) -> None:
			if not self:
				return
			assert isinstance(devices, list)
			self._all_devices = devices
			self._apply_filter()
			# Translators: Announced when IoT devices finish loading.
			msg = _("Loaded {count} devices").format(count=len(self._filtered_devices))
			self._set_busy(False, msg)
			ui.message(msg)

		# Translators: Status message while fetching IoT devices.
		self._run_in_background(_("Loading devices..."), _worker, _done)

	def _on_filter_changed(self, evt: wx.CommandEvent) -> None:
		self._apply_filter()

	def _apply_filter(self, selected_entity_id: str | None = None) -> None:
		query = self.filterEdit.GetValue().strip().lower()
		if query:
			self._filtered_devices = [
				d
				for d in self._all_devices
				if query in d.friendly_name.lower() or query in d.entity_id.lower()
			]
		else:
			self._filtered_devices = list(self._all_devices)

		self.deviceList.Set([d.display_label for d in self._filtered_devices])
		if not self._filtered_devices:
			return

		target_index = 0
		if selected_entity_id:
			for idx, dev in enumerate(self._filtered_devices):
				if dev.entity_id == selected_entity_id:
					target_index = idx
					break
		self.deviceList.SetSelection(target_index)

	def _get_selected_device(self) -> IoTDevice | None:
		idx = self.deviceList.GetSelection()
		if idx == wx.NOT_FOUND or idx >= len(self._filtered_devices):
			return None
		return self._filtered_devices[idx]

	def _on_device_activate(self) -> None:
		device = self._get_selected_device()
		if device is not None and not device.is_controllable:
			self._read_selected_device_state()
			return
		self._run_device_action("toggle")

	def _read_selected_device_state(self) -> None:
		device = self._get_selected_device()
		if device is None:
			# Translators: Spoken when no IoT device is selected.
			ui.message(_("No device selected"))
			return

		def _worker() -> IoTDevice:
			return build_client_from_config().get_entity_state(device.entity_id)

		def _done(updated: object) -> None:
			if not self:
				return
			assert isinstance(updated, IoTDevice)
			self._all_devices = [
				updated if d.entity_id == updated.entity_id else d for d in self._all_devices
			]
			self._apply_filter(selected_entity_id=updated.entity_id)
			# Translators: Announced when reading an IoT device or sensor state.
			msg = _("{name}: {state}").format(name=updated.friendly_name, state=updated.formatted_state)
			self._set_busy(False, msg)
			ui.message(msg)

		# Translators: Status message while reading an IoT device or sensor state.
		self._run_in_background(_("Reading {name}...").format(name=device.friendly_name), _worker, _done)

	def _run_device_action(self, action: str) -> None:
		device = self._get_selected_device()
		if device is None:
			# Translators: Spoken when no IoT device is selected.
			ui.message(_("No device selected"))
			return

		def _worker() -> IoTDevice:
			return build_client_from_config().control_device(device.entity_id, action)

		def _done(updated: object) -> None:
			if not self:
				return
			assert isinstance(updated, IoTDevice)
			self._all_devices = [
				updated if d.entity_id == updated.entity_id else d for d in self._all_devices
			]
			self._apply_filter(selected_entity_id=updated.entity_id)
			# Translators: Announced after an IoT device state changes.
			msg = _("{name} is now {state}").format(name=updated.friendly_name, state=updated.formatted_state)
			self._set_busy(False, msg)
			ui.message(msg)

		# Translators: Status message while sending a command to an IoT device.
		self._run_in_background(_("Sending command to {name}...").format(name=device.friendly_name), _worker, _done)

	def _refresh_board_list(self, select_index: int = 0) -> None:
		self.boardList.Set([b.display_label for b in self._board_presets])
		if self._board_presets:
			bounded = max(0, min(select_index, len(self._board_presets) - 1))
			self.boardList.SetSelection(bounded)

	def _get_selected_board(self) -> BoardPreset | None:
		idx = self.boardList.GetSelection()
		if idx == wx.NOT_FOUND or idx >= len(self._board_presets):
			return None
		return self._board_presets[idx]

	def _on_add_board(self, evt: wx.CommandEvent) -> None:
		dlg = AddBoardDialog(self)
		try:
			if dlg.ShowModal() == wx.ID_OK and dlg.created_preset is not None:
				self._board_presets.append(dlg.created_preset)
				save_board_presets(self._board_presets)
				self._refresh_board_list(len(self._board_presets) - 1)
				# Translators: Announced when a new direct IoT board is added.
				ui.message(_("Added board {name}").format(name=dlg.created_preset.name))
		finally:
			dlg.Destroy()

	def _on_delete_board(self, evt: wx.CommandEvent) -> None:
		idx = self.boardList.GetSelection()
		if idx == wx.NOT_FOUND or idx >= len(self._board_presets):
			# Translators: Spoken when no board is selected for deletion.
			ui.message(_("No board selected"))
			return
		removed = self._board_presets.pop(idx)
		save_board_presets(self._board_presets)
		self._refresh_board_list(idx)
		# Translators: Announced when a direct IoT board is removed.
		ui.message(_("Removed board {name}").format(name=removed.name))

	def _on_list_ports(self, evt: wx.CommandEvent) -> None:
		try:
			ports = list_serial_ports()
		except BoardError as exc:
			self._handle_error(str(exc))
			return
		if not ports:
			# Translators: Spoken when no COM/Serial ports are detected.
			msg = _("No COM ports found")
		else:
			msg = ", ".join(ports)
		self.statusLabel.SetLabel(msg)
		ui.message(msg)

	def _run_board_action(self, action: str) -> None:
		board = self._get_selected_board()
		if board is None:
			# Translators: Spoken when no direct IoT board is selected.
			ui.message(_("No board selected"))
			return

		timeout = float(config.conf["iotControl"]["timeout"])

		def _worker() -> str:
			return execute_board_action(board, action, timeout=timeout)

		def _done(reply: object) -> None:
			if not self:
				return
			msg = f"{board.name}: {reply}"
			self._set_busy(False, msg)
			ui.message(msg)

		# Translators: Status message while sending a command to a direct IoT board.
		self._run_in_background(_("Sending command to {name}...").format(name=board.name), _worker, _done)

	def _get_obd_client(self) -> ELM327Client:
		target = self.obdTargetEdit.GetValue().strip()
		config.conf["iotControl"]["obdPort"] = target
		timeout = min(float(config.conf["iotControl"]["timeout"]), 3.0)
		return ELM327Client(target=target, timeout=timeout)

	def _on_obd_read_summary(self) -> None:
		def _worker() -> list[str]:
			return self._get_obd_client().read_summary()

		def _done(items: object) -> None:
			if not self:
				return
			assert isinstance(items, list)
			self.obdResultList.Set(items)
			if items:
				self.obdResultList.SetSelection(0)
			summary = ", ".join(items)
			self._set_busy(False, summary)
			ui.message(summary)

		# Translators: Status message while reading OBD2 data from vehicle.
		self._run_in_background(_("Reading OBD2 summary..."), _worker, _done)

	def _on_obd_read_dtcs(self) -> None:
		def _worker() -> list[str]:
			return self._get_obd_client().read_dtcs()

		def _done(codes: object) -> None:
			if not self:
				return
			assert isinstance(codes, list)
			if not codes:
				# Translators: Spoken when no OBD2 trouble codes are found.
				items = [_("No trouble codes found")]
			else:
				items = [f"DTC: {c}" for c in codes]
			self.obdResultList.Set(items)
			self.obdResultList.SetSelection(0)
			msg = ", ".join(items)
			self._set_busy(False, msg)
			ui.message(msg)

		# Translators: Status message while reading OBD2 trouble codes.
		self._run_in_background(_("Reading trouble codes..."), _worker, _done)

	def _on_obd_clear_dtcs(self) -> None:
		confirm = wx.MessageBox(
			# Translators: Confirmation prompt before clearing OBD2 trouble codes.
			_("Are you sure you want to clear all OBD2 trouble codes?"),
			# Translators: Confirmation dialog title.
			_("Confirm Clear Codes"),
			wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
			self,
		)
		if confirm != wx.YES:
			return

		def _worker() -> str:
			return self._get_obd_client().clear_dtcs()

		def _done(msg: object) -> None:
			if not self:
				return
			text = str(msg)
			self.obdResultList.Set([text])
			self.obdResultList.SetSelection(0)
			self._set_busy(False, text)
			ui.message(text)

		# Translators: Status message while clearing OBD2 trouble codes.
		self._run_in_background(_("Clearing trouble codes..."), _worker, _done)
