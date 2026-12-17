"""Standalone Windows desktop application for NVDA IoT Control (wxPython).

Uses native Win32/UIA-accessible wxPython controls so keyboard navigation
(Tab, Shift+Tab, Ctrl+Tab, Arrow keys, Enter) and NVDA work seamlessly.
"""

import json
import os
import pathlib
import sys
import threading
import types
from typing import Any, Callable
import winsound

import wx


def _register_iot_package() -> None:
	"""Expose `globalPlugins.iotControl` without executing NVDA's plugin `__init__.py`."""
	base = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).resolve().parent))
	gp_dir = base / "addon" / "globalPlugins"
	iot_dir = gp_dir / "iotControl"

	if "globalPlugins" not in sys.modules:
		gp_pkg = types.ModuleType("globalPlugins")
		gp_pkg.__path__ = [str(gp_dir)]
		sys.modules["globalPlugins"] = gp_pkg

	if "globalPlugins.iotControl" not in sys.modules:
		iot_pkg = types.ModuleType("globalPlugins.iotControl")
		iot_pkg.__path__ = [str(iot_dir)]
		sys.modules["globalPlugins.iotControl"] = iot_pkg


_register_iot_package()

from globalPlugins.iotControl.boardClient import (  # noqa: E402
	BoardError,
	BoardPreset,
	execute_board_action,
	list_serial_ports,
	parse_presets_json,
	serialize_presets_json,
)
from globalPlugins.iotControl.haClient import (  # noqa: E402
	HomeAssistantClient,
	HomeAssistantError,
	IoTDevice,
)
from globalPlugins.iotControl.logger import CsvDataLogger, default_log_dir  # noqa: E402
from globalPlugins.iotControl.monitor import IoTMonitor  # noqa: E402
from globalPlugins.iotControl.obdClient import ELM327Client, OBDError  # noqa: E402


def _config_path() -> pathlib.Path:
	appdata = os.environ.get("APPDATA")
	if appdata:
		folder = pathlib.Path(appdata) / "NVDA-IoT-Control"
	else:
		folder = pathlib.Path.home() / ".nvda-iot-control"
	folder.mkdir(parents=True, exist_ok=True)
	return folder / "config.json"


def _load_config() -> dict[str, Any]:
	defaults: dict[str, Any] = {
		"baseUrl": "",
		"token": "",
		"timeout": 5,
		"verifySsl": True,
		"obdPort": "COM3@38400",
		"boardPresets": "[]",
	}
	path = _config_path()
	if not path.exists():
		return defaults
	try:
		loaded = json.loads(path.read_text(encoding="utf-8"))
		if isinstance(loaded, dict):
			defaults.update(loaded)
	except Exception:  # noqa: BLE001
		pass
	return defaults


def _save_config(conf: dict[str, Any]) -> None:
	_config_path().write_text(json.dumps(conf, indent=2, ensure_ascii=False), encoding="utf-8")


class AddBoardDialog(wx.Dialog):
	"""Accessible modal dialog for adding an HTTP or USB Serial board preset."""

	def __init__(self, parent: wx.Window):
		super().__init__(parent, title="Add IoT Board", style=wx.DEFAULT_DIALOG_STYLE)
		self.created_preset: BoardPreset | None = None

		panel = wx.Panel(self, style=wx.TAB_TRAVERSAL)
		sizer = wx.BoxSizer(wx.VERTICAL)

		sizer.Add(wx.StaticText(panel, label="Board &Name:"), flag=wx.TOP | wx.LEFT | wx.RIGHT, border=8)
		self.name_edit = wx.TextCtrl(panel)
		sizer.Add(self.name_edit, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=8)

		sizer.Add(wx.StaticText(panel, label="&Connection Type:"), flag=wx.TOP | wx.LEFT | wx.RIGHT, border=8)
		self.transport_choice = wx.Choice(
			panel,
			choices=["HTTP (Wi-Fi / ESP32 / ESP8266)", "USB Serial (COM Port / Arduino)"],
		)
		self.transport_choice.SetSelection(0)
		self.transport_choice.Bind(wx.EVT_CHOICE, self._on_transport_changed)
		sizer.Add(self.transport_choice, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=8)

		sizer.Add(
			wx.StaticText(panel, label="&URL or COM Port (e.g. http://192.168.1.50 or COM3@9600):"),
			flag=wx.TOP | wx.LEFT | wx.RIGHT,
			border=8,
		)
		self.target_edit = wx.TextCtrl(panel, value="http://192.168.1.50")
		sizer.Add(self.target_edit, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=8)

		sizer.Add(wx.StaticText(panel, label="HTTP &Method:"), flag=wx.TOP | wx.LEFT | wx.RIGHT, border=8)
		self.method_choice = wx.Choice(panel, choices=["GET", "POST"])
		self.method_choice.SetSelection(0)
		sizer.Add(self.method_choice, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=8)

		sizer.Add(wx.StaticText(panel, label="Turn &On command/path:"), flag=wx.TOP | wx.LEFT | wx.RIGHT, border=8)
		self.on_edit = wx.TextCtrl(panel, value="/on")
		sizer.Add(self.on_edit, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=8)

		sizer.Add(wx.StaticText(panel, label="Turn O&ff command/path:"), flag=wx.TOP | wx.LEFT | wx.RIGHT, border=8)
		self.off_edit = wx.TextCtrl(panel, value="/off")
		sizer.Add(self.off_edit, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=8)

		sizer.Add(wx.StaticText(panel, label="&Toggle command/path:"), flag=wx.TOP | wx.LEFT | wx.RIGHT, border=8)
		self.toggle_edit = wx.TextCtrl(panel, value="/toggle")
		sizer.Add(self.toggle_edit, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=8)

		btn_sizer = self.CreateButtonSizer(wx.OK | wx.CANCEL)
		sizer.Add(btn_sizer, flag=wx.ALL | wx.ALIGN_RIGHT, border=10)

		panel.SetSizerAndFit(sizer)
		outer = wx.BoxSizer(wx.VERTICAL)
		outer.Add(panel, proportion=1, flag=wx.EXPAND)
		self.SetSizerAndFit(outer)
		self.SetMinSize((420, -1))
		self.CentreOnParent()
		self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
		self.name_edit.SetFocus()

	def _on_transport_changed(self, evt: wx.CommandEvent) -> None:
		is_serial = self.transport_choice.GetSelection() == 1
		self.method_choice.Enable(not is_serial)
		if is_serial:
			if self.target_edit.GetValue().startswith("http"):
				self.target_edit.SetValue("COM3@9600")
			if self.on_edit.GetValue() == "/on":
				self.on_edit.SetValue("ON")
				self.off_edit.SetValue("OFF")
				self.toggle_edit.SetValue("TOGGLE")
		else:
			if not self.target_edit.GetValue().startswith("http"):
				self.target_edit.SetValue("http://192.168.1.50")
			if self.on_edit.GetValue() == "ON":
				self.on_edit.SetValue("/on")
				self.off_edit.SetValue("/off")
				self.toggle_edit.SetValue("/toggle")

	def _on_ok(self, evt: wx.CommandEvent) -> None:
		name = self.name_edit.GetValue().strip()
		target = self.target_edit.GetValue().strip()
		if not name or not target:
			wx.MessageBox("Please enter both Board Name and URL/COM Port.", "Missing Information", wx.OK | wx.ICON_WARNING, self)
			return
		is_serial = self.transport_choice.GetSelection() == 1
		self.created_preset = BoardPreset(
			name=name,
			transport="serial" if is_serial else "http",
			target=target,
			method=self.method_choice.GetStringSelection() or "GET",
			on_command=self.on_edit.GetValue().strip(),
			off_command=self.off_edit.GetValue().strip(),
			toggle_command=self.toggle_edit.GetValue().strip(),
		)
		self.EndModal(wx.ID_OK)


class IoTControlFrame(wx.Frame):
	"""Accessible wxPython desktop window for NVDA IoT Control."""

	def __init__(self) -> None:
		super().__init__(None, title="NVDA IoT Control", size=(700, 520))
		self.SetMinSize((600, 440))

		self.conf = _load_config()
		self._all_devices: list[IoTDevice] = []
		self._filtered_devices: list[IoTDevice] = []
		self._board_presets: list[BoardPreset] = parse_presets_json(str(self.conf.get("boardPresets", "[]")))
		self._busy = False
		self._monitor: IoTMonitor | None = None

		self._root_panel = wx.Panel(self, style=wx.TAB_TRAVERSAL)
		self._build_ui()
		self.CentreOnScreen()
		self.Bind(wx.EVT_CLOSE, self._on_close)

		self._refresh_board_list()
		if self.conf.get("baseUrl") and self.conf.get("token"):
			self._refresh_devices()
		self.filter_edit.SetFocus()

	def _build_ui(self) -> None:
		root_sizer = wx.BoxSizer(wx.VERTICAL)

		self.notebook = wx.Notebook(self._root_panel)
		self.notebook.AddPage(self._build_ha_tab(self.notebook), "Home Assistant")
		self.notebook.AddPage(self._build_boards_tab(self.notebook), "Direct Boards (HTTP / Serial)")
		self.notebook.AddPage(self._build_obd_tab(self.notebook), "OBD2 (Car / ELM327)")
		self.notebook.AddPage(self._build_monitor_tab(self.notebook), "Auto-Monitor")
		self.notebook.AddPage(self._build_settings_tab(self.notebook), "Settings")

		root_sizer.Add(self.notebook, proportion=1, flag=wx.EXPAND | wx.ALL, border=8)

		self.status_label = wx.StaticText(self._root_panel, label="Ready")
		root_sizer.Add(self.status_label, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=8)

		self._root_panel.SetSizer(root_sizer)

	def _build_ha_tab(self, parent: wx.Window) -> wx.Panel:
		panel = wx.Panel(parent, style=wx.TAB_TRAVERSAL)
		sizer = wx.BoxSizer(wx.VERTICAL)

		top = wx.BoxSizer(wx.HORIZONTAL)
		top.Add(wx.StaticText(panel, label="&Filter:"), flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=6)
		self.filter_edit = wx.TextCtrl(panel)
		self.filter_edit.Bind(wx.EVT_TEXT, lambda _e: self._apply_filter())
		top.Add(self.filter_edit, proportion=1, flag=wx.EXPAND | wx.RIGHT, border=8)

		self.show_sensors_chk = wx.CheckBox(panel, label="&Show Sensors (Solar/Battery/Temp)")
		self.show_sensors_chk.Bind(wx.EVT_CHECKBOX, lambda _e: self._refresh_devices())
		top.Add(self.show_sensors_chk, flag=wx.ALIGN_CENTER_VERTICAL)
		sizer.Add(top, flag=wx.EXPAND | wx.ALL, border=6)

		sizer.Add(wx.StaticText(panel, label="&Devices:"), flag=wx.LEFT | wx.RIGHT, border=6)
		self.device_list = wx.ListBox(panel, style=wx.LB_SINGLE)
		self.device_list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._run_device_action("toggle"))
		sizer.Add(self.device_list, proportion=1, flag=wx.EXPAND | wx.ALL, border=6)

		btns = wx.BoxSizer(wx.HORIZONTAL)
		for label, handler in (
			("&Toggle", lambda _e: self._run_device_action("toggle")),
			("Turn &On", lambda _e: self._run_device_action("on")),
			("Turn O&ff", lambda _e: self._run_device_action("off")),
			("Read &State", lambda _e: self._read_selected_device_state()),
			("&Refresh", lambda _e: self._refresh_devices()),
		):
			btn = wx.Button(panel, label=label)
			btn.Bind(wx.EVT_BUTTON, handler)
			btns.Add(btn, flag=wx.RIGHT, border=6)
		sizer.Add(btns, flag=wx.ALL, border=6)

		panel.SetSizer(sizer)
		return panel

	def _build_boards_tab(self, parent: wx.Window) -> wx.Panel:
		panel = wx.Panel(parent, style=wx.TAB_TRAVERSAL)
		sizer = wx.BoxSizer(wx.VERTICAL)

		sizer.Add(wx.StaticText(panel, label="Direct &Boards:"), flag=wx.TOP | wx.LEFT | wx.RIGHT, border=6)
		self.board_list = wx.ListBox(panel, style=wx.LB_SINGLE)
		self.board_list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._run_board_action("toggle"))
		sizer.Add(self.board_list, proportion=1, flag=wx.EXPAND | wx.ALL, border=6)

		row1 = wx.BoxSizer(wx.HORIZONTAL)
		for label, act in (("&Toggle", "toggle"), ("Turn &On", "on"), ("Turn O&ff", "off")):
			btn = wx.Button(panel, label=label)
			btn.Bind(wx.EVT_BUTTON, lambda _e, a=act: self._run_board_action(a))
			row1.Add(btn, flag=wx.RIGHT, border=6)
		sizer.Add(row1, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM, border=6)

		row2 = wx.BoxSizer(wx.HORIZONTAL)
		for label, handler in (
			("&Add Board...", self._on_add_board),
			("&Delete Board", self._on_delete_board),
			("List &COM Ports", self._on_list_ports),
		):
			btn = wx.Button(panel, label=label)
			btn.Bind(wx.EVT_BUTTON, handler)
			row2.Add(btn, flag=wx.RIGHT, border=6)
		sizer.Add(row2, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM, border=6)

		panel.SetSizer(sizer)
		return panel

	def _build_obd_tab(self, parent: wx.Window) -> wx.Panel:
		panel = wx.Panel(parent, style=wx.TAB_TRAVERSAL)
		sizer = wx.BoxSizer(wx.VERTICAL)

		top = wx.BoxSizer(wx.HORIZONTAL)
		top.Add(wx.StaticText(panel, label="OBD2 &Port (e.g. COM3@38400):"), flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=6)
		self.obd_port_edit = wx.TextCtrl(panel, value=str(self.conf.get("obdPort", "COM3@38400")))
		top.Add(self.obd_port_edit, proportion=1, flag=wx.EXPAND | wx.RIGHT, border=6)
		ports_btn = wx.Button(panel, label="List &COM Ports")
		ports_btn.Bind(wx.EVT_BUTTON, self._on_list_ports)
		top.Add(ports_btn)
		sizer.Add(top, flag=wx.EXPAND | wx.ALL, border=6)

		sizer.Add(wx.StaticText(panel, label="OBD2 &Readings / Codes:"), flag=wx.LEFT | wx.RIGHT, border=6)
		self.obd_list = wx.ListBox(panel, style=wx.LB_SINGLE)
		sizer.Add(self.obd_list, proportion=1, flag=wx.EXPAND | wx.ALL, border=6)

		btns = wx.BoxSizer(wx.HORIZONTAL)
		for label, handler in (
			("&Read Car Summary", lambda _e: self._read_obd_summary()),
			("Read &Trouble Codes", lambda _e: self._read_obd_dtcs()),
			("C&lear Codes", lambda _e: self._clear_obd_dtcs()),
		):
			btn = wx.Button(panel, label=label)
			btn.Bind(wx.EVT_BUTTON, handler)
			btns.Add(btn, flag=wx.RIGHT, border=6)
		sizer.Add(btns, flag=wx.ALL, border=6)

		panel.SetSizer(sizer)
		return panel

	def _build_monitor_tab(self, parent: wx.Window) -> wx.Panel:
		panel = wx.Panel(parent, style=wx.TAB_TRAVERSAL)
		sizer = wx.BoxSizer(wx.VERTICAL)

		opts = wx.BoxSizer(wx.HORIZONTAL)
		opts.Add(wx.StaticText(panel, label="&Interval (sec):"), flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=4)
		self.mon_interval_spin = wx.SpinCtrl(panel, min=5, max=300, initial=15)
		opts.Add(self.mon_interval_spin, flag=wx.RIGHT, border=8)

		self.mon_com_chk = wx.CheckBox(panel, label="&Watch USB/COM Ports")
		self.mon_com_chk.SetValue(True)
		opts.Add(self.mon_com_chk, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=8)

		self.mon_obd_chk = wx.CheckBox(panel, label="Watch &OBD2 Alerts")
		opts.Add(self.mon_obd_chk, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=8)

		self.mon_csv_chk = wx.CheckBox(panel, label="Save &CSV Log")
		self.mon_csv_chk.SetValue(True)
		opts.Add(self.mon_csv_chk, flag=wx.ALIGN_CENTER_VERTICAL)
		sizer.Add(opts, flag=wx.EXPAND | wx.ALL, border=6)

		sizer.Add(wx.StaticText(panel, label="&Alerts:"), flag=wx.LEFT | wx.RIGHT, border=6)
		self.alert_list = wx.ListBox(panel, style=wx.LB_SINGLE)
		sizer.Add(self.alert_list, proportion=1, flag=wx.EXPAND | wx.ALL, border=6)

		btns = wx.BoxSizer(wx.HORIZONTAL)
		self.mon_btn = wx.Button(panel, label="&Start Auto-Monitor")
		self.mon_btn.Bind(wx.EVT_BUTTON, lambda _e: self._toggle_monitor())
		btns.Add(self.mon_btn, flag=wx.RIGHT, border=6)

		clear_btn = wx.Button(panel, label="&Clear Alert Log")
		clear_btn.Bind(wx.EVT_BUTTON, lambda _e: self.alert_list.Clear())
		btns.Add(clear_btn, flag=wx.RIGHT, border=6)

		open_log_btn = wx.Button(panel, label="&Open Log Folder")
		open_log_btn.Bind(wx.EVT_BUTTON, lambda _e: self._open_log_folder())
		btns.Add(open_log_btn)
		sizer.Add(btns, flag=wx.ALL, border=6)

		panel.SetSizer(sizer)
		return panel

	def _build_settings_tab(self, parent: wx.Window) -> wx.Panel:
		panel = wx.Panel(parent, style=wx.TAB_TRAVERSAL)
		sizer = wx.BoxSizer(wx.VERTICAL)

		sizer.Add(wx.StaticText(panel, label="Home Assistant &URL:"), flag=wx.TOP | wx.LEFT | wx.RIGHT, border=6)
		self.url_edit = wx.TextCtrl(panel, value=str(self.conf.get("baseUrl", "")))
		sizer.Add(self.url_edit, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=6)

		sizer.Add(wx.StaticText(panel, label="Long-Lived Access &Token:"), flag=wx.TOP | wx.LEFT | wx.RIGHT, border=6)
		self.token_edit = wx.TextCtrl(panel, value=str(self.conf.get("token", "")), style=wx.TE_PASSWORD)
		sizer.Add(self.token_edit, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=6)

		sizer.Add(wx.StaticText(panel, label="Request Time&out (seconds):"), flag=wx.TOP | wx.LEFT | wx.RIGHT, border=6)
		self.timeout_spin = wx.SpinCtrl(panel, min=1, max=60, initial=int(self.conf.get("timeout", 5)))
		sizer.Add(self.timeout_spin, flag=wx.LEFT | wx.RIGHT, border=6)

		self.verify_ssl_chk = wx.CheckBox(panel, label="&Verify SSL certificate")
		self.verify_ssl_chk.SetValue(bool(self.conf.get("verifySsl", True)))
		sizer.Add(self.verify_ssl_chk, flag=wx.ALL, border=8)

		save_btn = wx.Button(panel, label="&Save Settings")
		save_btn.Bind(wx.EVT_BUTTON, lambda _e: self._save_settings())
		sizer.Add(save_btn, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM, border=6)

		panel.SetSizer(sizer)
		return panel

	def _set_status(self, text: str) -> None:
		self.status_label.SetLabel(text)

	def _save_settings(self) -> None:
		self.conf["baseUrl"] = self.url_edit.GetValue().strip()
		self.conf["token"] = self.token_edit.GetValue().strip()
		self.conf["timeout"] = self.timeout_spin.GetValue()
		self.conf["verifySsl"] = self.verify_ssl_chk.IsChecked()
		self.conf["obdPort"] = self.obd_port_edit.GetValue().strip()
		_save_config(self.conf)
		self._set_status("Settings saved")

	def _build_ha_client(self) -> HomeAssistantClient:
		return HomeAssistantClient(
			base_url=str(self.conf.get("baseUrl", "")),
			token=str(self.conf.get("token", "")),
			timeout=float(self.conf.get("timeout", 5)),
			verify_ssl=bool(self.conf.get("verifySsl", True)),
		)

	def _run_bg(self, status: str, worker: Callable[[], object], on_done: Callable[[object], None]) -> None:
		if self._busy:
			return
		self._busy = True
		self._set_status(status)

		def _task() -> None:
			try:
				result = worker()
			except (HomeAssistantError, BoardError, OBDError) as exc:
				wx.CallAfter(self._on_error, str(exc))
			except Exception as exc:  # noqa: BLE001
				wx.CallAfter(self._on_error, str(exc))
			else:
				wx.CallAfter(self._finish_bg, result, on_done)

		threading.Thread(target=_task, daemon=True).start()

	def _finish_bg(self, result: object, on_done: Callable[[object], None]) -> None:
		self._busy = False
		if self:
			on_done(result)

	def _on_error(self, message: str) -> None:
		self._busy = False
		if not self:
			return
		self._set_status(message)
		wx.MessageBox(message, "IoT Control Error", wx.OK | wx.ICON_ERROR, self)

	def _refresh_devices(self) -> None:
		controllable_only = not self.show_sensors_chk.IsChecked()

		def _done(res: object) -> None:
			assert isinstance(res, list)
			self._all_devices = res
			self._apply_filter()
			self._set_status(f"Loaded {len(self._filtered_devices)} devices")

		self._run_bg(
			"Loading Home Assistant devices...",
			lambda: self._build_ha_client().get_states(controllable_only=controllable_only),
			_done,
		)

	def _apply_filter(self, selected_id: str | None = None) -> None:
		query = self.filter_edit.GetValue().strip().lower()
		if query:
			self._filtered_devices = [
				d for d in self._all_devices if query in d.friendly_name.lower() or query in d.entity_id.lower()
			]
		else:
			self._filtered_devices = list(self._all_devices)
		self.device_list.Set([d.display_label for d in self._filtered_devices])
		if self._filtered_devices:
			idx = 0
			if selected_id:
				for i, dev in enumerate(self._filtered_devices):
					if dev.entity_id == selected_id:
						idx = i
						break
			self.device_list.SetSelection(idx)

	def _selected_device(self) -> IoTDevice | None:
		idx = self.device_list.GetSelection()
		if idx == wx.NOT_FOUND or idx >= len(self._filtered_devices):
			return None
		return self._filtered_devices[idx]

	def _read_selected_device_state(self) -> None:
		dev = self._selected_device()
		if dev is None:
			self._set_status("No device selected")
			return

		def _done(res: object) -> None:
			assert isinstance(res, IoTDevice)
			self._all_devices = [res if d.entity_id == res.entity_id else d for d in self._all_devices]
			self._apply_filter(selected_id=res.entity_id)
			self._set_status(f"{res.friendly_name}: {res.formatted_state}")

		self._run_bg(f"Reading {dev.friendly_name}...", lambda: self._build_ha_client().get_entity_state(dev.entity_id), _done)

	def _run_device_action(self, action: str) -> None:
		dev = self._selected_device()
		if dev is None:
			self._set_status("No device selected")
			return

		def _done(res: object) -> None:
			assert isinstance(res, IoTDevice)
			self._all_devices = [res if d.entity_id == res.entity_id else d for d in self._all_devices]
			self._apply_filter(selected_id=res.entity_id)
			self._set_status(f"{res.friendly_name} is now {res.formatted_state}")

		self._run_bg(
			f"Sending {action} to {dev.friendly_name}...",
			lambda: self._build_ha_client().control_device(dev.entity_id, action),
			_done,
		)

	def _refresh_board_list(self, select_idx: int = 0) -> None:
		self.board_list.Set([b.display_label for b in self._board_presets])
		if self._board_presets:
			self.board_list.SetSelection(max(0, min(select_idx, len(self._board_presets) - 1)))

	def _on_add_board(self, evt: wx.CommandEvent) -> None:
		dlg = AddBoardDialog(self)
		try:
			if dlg.ShowModal() == wx.ID_OK and dlg.created_preset is not None:
				self._board_presets.append(dlg.created_preset)
				self.conf["boardPresets"] = serialize_presets_json(self._board_presets)
				_save_config(self.conf)
				self._refresh_board_list(len(self._board_presets) - 1)
				self._set_status(f"Added board {dlg.created_preset.name}")
		finally:
			dlg.Destroy()

	def _on_delete_board(self, evt: wx.CommandEvent) -> None:
		idx = self.board_list.GetSelection()
		if idx == wx.NOT_FOUND or idx >= len(self._board_presets):
			self._set_status("No board selected")
			return
		removed = self._board_presets.pop(idx)
		self.conf["boardPresets"] = serialize_presets_json(self._board_presets)
		_save_config(self.conf)
		self._refresh_board_list(idx)
		self._set_status(f"Removed board {removed.name}")

	def _run_board_action(self, action: str) -> None:
		idx = self.board_list.GetSelection()
		if idx == wx.NOT_FOUND or idx >= len(self._board_presets):
			self._set_status("No board selected")
			return
		board = self._board_presets[idx]
		timeout = float(self.conf.get("timeout", 5))

		def _done(res: object) -> None:
			self._set_status(f"{board.name}: {res}")

		self._run_bg(
			f"Sending {action} to {board.name}...",
			lambda: execute_board_action(board, action, timeout=timeout),
			_done,
		)

	def _on_list_ports(self, evt: wx.CommandEvent) -> None:
		try:
			ports = list_serial_ports()
		except BoardError as exc:
			wx.MessageBox(str(exc), "COM Ports", wx.OK | wx.ICON_ERROR, self)
			return
		msg = "\n".join(ports) if ports else "No COM ports found."
		self._set_status(msg.replace("\n", ", "))
		wx.MessageBox(msg, "Available COM Ports", wx.OK | wx.ICON_INFORMATION, self)

	def _get_obd_client(self) -> ELM327Client:
		target = self.obd_port_edit.GetValue().strip()
		self.conf["obdPort"] = target
		_save_config(self.conf)
		return ELM327Client(target=target, timeout=min(float(self.conf.get("timeout", 5)), 3.0))

	def _read_obd_summary(self) -> None:
		def _done(res: object) -> None:
			assert isinstance(res, list)
			self.obd_list.Set(res)
			if res:
				self.obd_list.SetSelection(0)
			self._set_status(", ".join(res))

		self._run_bg("Reading OBD2 summary...", lambda: self._get_obd_client().read_summary(), _done)

	def _read_obd_dtcs(self) -> None:
		def _done(res: object) -> None:
			assert isinstance(res, list)
			items = [f"DTC: {c}" for c in res] if res else ["No trouble codes found"]
			self.obd_list.Set(items)
			self.obd_list.SetSelection(0)
			self._set_status(", ".join(items))

		self._run_bg("Reading OBD2 trouble codes...", lambda: self._get_obd_client().read_dtcs(), _done)

	def _clear_obd_dtcs(self) -> None:
		res = wx.MessageBox(
			"Are you sure you want to clear all OBD2 trouble codes?",
			"Confirm Clear Codes",
			wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
			self,
		)
		if res != wx.YES:
			return

		def _done(msg: object) -> None:
			text = str(msg)
			self.obd_list.Set([text])
			self.obd_list.SetSelection(0)
			self._set_status(text)

		self._run_bg("Clearing OBD2 trouble codes...", lambda: self._get_obd_client().clear_dtcs(), _done)

	def _toggle_monitor(self) -> None:
		if self._monitor is not None and self._monitor.is_running:
			self._monitor.stop()
			self._monitor = None
			self.mon_btn.SetLabel("&Start Auto-Monitor")
			self._set_status("Auto-monitor stopped")
			return

		interval = float(self.mon_interval_spin.GetValue())
		csv_logger = CsvDataLogger() if self.mon_csv_chk.IsChecked() else None
		self._monitor = IoTMonitor(
			on_alert=lambda msg: wx.CallAfter(self._on_monitor_alert, msg),
			interval_seconds=interval,
			watch_com_ports=self.mon_com_chk.IsChecked(),
			watch_obd=self.mon_obd_chk.IsChecked(),
			obd_target_getter=lambda: self.obd_port_edit.GetValue().strip(),
			csv_logger=csv_logger,
		)
		self._monitor.start()
		self.mon_btn.SetLabel("&Stop Auto-Monitor")
		self._set_status(f"Auto-monitor running (every {int(interval)}s)")

	def _on_monitor_alert(self, message: str) -> None:
		if not self:
			return
		self.alert_list.Insert(message, 0)
		self.alert_list.SetSelection(0)
		self._set_status(f"ALERT: {message}")
		winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)

	def _open_log_folder(self) -> None:
		folder = default_log_dir()
		folder.mkdir(parents=True, exist_ok=True)
		os.startfile(str(folder))

	def _on_close(self, evt: wx.CloseEvent) -> None:
		if self._monitor is not None:
			self._monitor.stop()
		self.Destroy()


if __name__ == "__main__":
	app = wx.App(False)
	frame = IoTControlFrame()
	frame.Show()
	app.MainLoop()
