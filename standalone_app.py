"""Standalone Windows desktop application for NVDA IoT Control.

Reuses the exact Home Assistant, Direct Board (HTTP/Serial), and OBD2 (ELM327)
client modules from the NVDA add-on with an accessible Tkinter GUI.
"""

import json
import os
import pathlib
import sys
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
import types
from typing import Any, Callable
import winsound


def _register_iot_package() -> None:
	"""Expose `globalPlugins.iotControl` without executing NVDA's `wx`-dependent `__init__.py`."""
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


class IoTControlApp(tk.Tk):
	"""Accessible standalone GUI for Home Assistant, Direct Boards, and OBD2."""

	def __init__(self) -> None:
		super().__init__()
		self.title("NVDA IoT Control")
		self.geometry("680x500")
		self.minsize(600, 440)

		self.conf = _load_config()
		self._all_devices: list[IoTDevice] = []
		self._filtered_devices: list[IoTDevice] = []
		self._board_presets: list[BoardPreset] = parse_presets_json(str(self.conf.get("boardPresets", "[]")))
		self._busy = False
		self._monitor: IoTMonitor | None = None

		self._build_ui()
		self._refresh_board_list()
		self.protocol("WM_DELETE_WINDOW", self._on_close)
		if self.conf.get("baseUrl") and self.conf.get("token"):
			self._refresh_devices()

	def _build_ui(self) -> None:
		self.notebook = ttk.Notebook(self)
		self.notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=(8, 4))

		self._ha_tab = ttk.Frame(self.notebook, padding=8)
		self._boards_tab = ttk.Frame(self.notebook, padding=8)
		self._obd_tab = ttk.Frame(self.notebook, padding=8)
		self._monitor_tab = ttk.Frame(self.notebook, padding=8)
		self._settings_tab = ttk.Frame(self.notebook, padding=8)

		self.notebook.add(self._ha_tab, text="Home Assistant")
		self.notebook.add(self._boards_tab, text="Direct Boards (HTTP / Serial)")
		self.notebook.add(self._obd_tab, text="OBD2 (Car / ELM327)")
		self.notebook.add(self._monitor_tab, text="Auto-Monitor")
		self.notebook.add(self._settings_tab, text="Settings")

		self._build_ha_tab()
		self._build_boards_tab()
		self._build_obd_tab()
		self._build_monitor_tab()
		self._build_settings_tab()

		self.status_var = tk.StringVar(value="Ready")
		status_bar = ttk.Label(self, textvariable=self.status_var, anchor=tk.W)
		status_bar.pack(fill=tk.X, padx=10, pady=(0, 8))

	def _build_ha_tab(self) -> None:
		top = ttk.Frame(self._ha_tab)
		top.pack(fill=tk.X, pady=(0, 6))
		ttk.Label(top, text="Filter:").pack(side=tk.LEFT)
		self.filter_var = tk.StringVar()
		self.filter_var.trace_add("write", lambda *_: self._apply_filter())
		ttk.Entry(top, textvariable=self.filter_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

		self.show_sensors_var = tk.BooleanVar(value=False)
		ttk.Checkbutton(
			top,
			text="Show Sensors (Solar/Battery/Temp)",
			variable=self.show_sensors_var,
			command=self._refresh_devices,
		).pack(side=tk.LEFT)

		self.device_list = tk.Listbox(self._ha_tab, exportselection=False)
		self.device_list.pack(fill=tk.BOTH, expand=True, pady=4)
		self.device_list.bind("<Double-Button-1>", lambda _e: self._run_device_action("toggle"))

		btns = ttk.Frame(self._ha_tab)
		btns.pack(fill=tk.X, pady=(4, 0))
		ttk.Button(btns, text="Toggle", command=lambda: self._run_device_action("toggle")).pack(side=tk.LEFT, padx=2)
		ttk.Button(btns, text="Turn On", command=lambda: self._run_device_action("on")).pack(side=tk.LEFT, padx=2)
		ttk.Button(btns, text="Turn Off", command=lambda: self._run_device_action("off")).pack(side=tk.LEFT, padx=2)
		ttk.Button(btns, text="Read State", command=self._read_selected_device_state).pack(side=tk.LEFT, padx=2)
		ttk.Button(btns, text="Refresh", command=self._refresh_devices).pack(side=tk.LEFT, padx=2)

	def _build_boards_tab(self) -> None:
		self.board_list = tk.Listbox(self._boards_tab, exportselection=False)
		self.board_list.pack(fill=tk.BOTH, expand=True, pady=4)
		self.board_list.bind("<Double-Button-1>", lambda _e: self._run_board_action("toggle"))

		row1 = ttk.Frame(self._boards_tab)
		row1.pack(fill=tk.X, pady=2)
		ttk.Button(row1, text="Toggle", command=lambda: self._run_board_action("toggle")).pack(side=tk.LEFT, padx=2)
		ttk.Button(row1, text="Turn On", command=lambda: self._run_board_action("on")).pack(side=tk.LEFT, padx=2)
		ttk.Button(row1, text="Turn Off", command=lambda: self._run_board_action("off")).pack(side=tk.LEFT, padx=2)

		row2 = ttk.Frame(self._boards_tab)
		row2.pack(fill=tk.X, pady=2)
		ttk.Button(row2, text="Add HTTP Board...", command=lambda: self._add_board("http")).pack(side=tk.LEFT, padx=2)
		ttk.Button(row2, text="Add Serial Board...", command=lambda: self._add_board("serial")).pack(side=tk.LEFT, padx=2)
		ttk.Button(row2, text="Delete Board", command=self._delete_board).pack(side=tk.LEFT, padx=2)
		ttk.Button(row2, text="List COM Ports", command=self._show_com_ports).pack(side=tk.LEFT, padx=2)

	def _build_obd_tab(self) -> None:
		top = ttk.Frame(self._obd_tab)
		top.pack(fill=tk.X, pady=(0, 6))
		ttk.Label(top, text="OBD2 Port (e.g. COM3@38400):").pack(side=tk.LEFT)
		self.obd_port_var = tk.StringVar(value=str(self.conf.get("obdPort", "COM3@38400")))
		ttk.Entry(top, textvariable=self.obd_port_var, width=22).pack(side=tk.LEFT, padx=6)
		ttk.Button(top, text="List COM Ports", command=self._show_com_ports).pack(side=tk.LEFT)

		self.obd_list = tk.Listbox(self._obd_tab, exportselection=False)
		self.obd_list.pack(fill=tk.BOTH, expand=True, pady=4)

		btns = ttk.Frame(self._obd_tab)
		btns.pack(fill=tk.X, pady=(4, 0))
		ttk.Button(btns, text="Read Car Summary", command=self._read_obd_summary).pack(side=tk.LEFT, padx=2)
		ttk.Button(btns, text="Read Trouble Codes", command=self._read_obd_dtcs).pack(side=tk.LEFT, padx=2)
		ttk.Button(btns, text="Clear Codes", command=self._clear_obd_dtcs).pack(side=tk.LEFT, padx=2)

	def _build_monitor_tab(self) -> None:
		opts = ttk.Frame(self._monitor_tab)
		opts.pack(fill=tk.X, pady=(0, 6))

		ttk.Label(opts, text="Interval (sec):").pack(side=tk.LEFT)
		self.mon_interval_var = tk.StringVar(value="15")
		ttk.Entry(opts, textvariable=self.mon_interval_var, width=6).pack(side=tk.LEFT, padx=4)

		self.mon_com_var = tk.BooleanVar(value=True)
		ttk.Checkbutton(opts, text="Watch USB/COM Ports", variable=self.mon_com_var).pack(side=tk.LEFT, padx=6)

		self.mon_obd_var = tk.BooleanVar(value=False)
		ttk.Checkbutton(opts, text="Watch OBD2 Alerts", variable=self.mon_obd_var).pack(side=tk.LEFT, padx=6)

		self.mon_csv_var = tk.BooleanVar(value=True)
		ttk.Checkbutton(opts, text="Save CSV Log", variable=self.mon_csv_var).pack(side=tk.LEFT, padx=6)

		self.mon_btn = ttk.Button(opts, text="Start Auto-Monitor", command=self._toggle_monitor)
		self.mon_btn.pack(side=tk.RIGHT)

		self.alert_list = tk.Listbox(self._monitor_tab, exportselection=False)
		self.alert_list.pack(fill=tk.BOTH, expand=True, pady=4)

		log_btns = ttk.Frame(self._monitor_tab)
		log_btns.pack(fill=tk.X)
		ttk.Button(
			log_btns,
			text="Clear Alert Log",
			command=lambda: self.alert_list.delete(0, tk.END),
		).pack(side=tk.LEFT, padx=2)
		ttk.Button(
			log_btns,
			text="Open Log Folder",
			command=self._open_log_folder,
		).pack(side=tk.LEFT, padx=2)

	def _build_settings_tab(self) -> None:
		self.url_var = tk.StringVar(value=str(self.conf.get("baseUrl", "")))
		self.token_var = tk.StringVar(value=str(self.conf.get("token", "")))
		self.timeout_var = tk.StringVar(value=str(self.conf.get("timeout", 5)))
		self.verify_ssl_var = tk.BooleanVar(value=bool(self.conf.get("verifySsl", True)))

		fields = (
			("Home Assistant URL:", self.url_var, ""),
			("Long-Lived Access Token:", self.token_var, "*"),
			("Timeout (seconds):", self.timeout_var, ""),
		)
		for idx, (label, var, show) in enumerate(fields):
			ttk.Label(self._settings_tab, text=label).grid(row=idx, column=0, sticky=tk.W, pady=4)
			ttk.Entry(self._settings_tab, textvariable=var, show=show, width=48).grid(
				row=idx,
				column=1,
				sticky=tk.EW,
				padx=6,
				pady=4,
			)
		ttk.Checkbutton(self._settings_tab, text="Verify SSL certificate", variable=self.verify_ssl_var).grid(
			row=3,
			column=1,
			sticky=tk.W,
			padx=6,
			pady=4,
		)
		ttk.Button(self._settings_tab, text="Save Settings", command=self._save_settings).grid(
			row=4,
			column=1,
			sticky=tk.W,
			padx=6,
			pady=8,
		)
		self._settings_tab.columnconfigure(1, weight=1)

	def _save_settings(self) -> None:
		try:
			timeout = max(1, min(60, int(self.timeout_var.get().strip())))
		except ValueError:
			messagebox.showerror("Invalid Timeout", "Timeout must be a number between 1 and 60.")
			return
		self.conf["baseUrl"] = self.url_var.get().strip()
		self.conf["token"] = self.token_var.get().strip()
		self.conf["timeout"] = timeout
		self.conf["verifySsl"] = bool(self.verify_ssl_var.get())
		self.conf["obdPort"] = self.obd_port_var.get().strip()
		_save_config(self.conf)
		self.status_var.set("Settings saved")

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
		self.status_var.set(status)

		def _task() -> None:
			try:
				result = worker()
			except (HomeAssistantError, BoardError, OBDError) as exc:
				self.after(0, lambda: self._on_error(str(exc)))
			except Exception as exc:  # noqa: BLE001
				self.after(0, lambda: self._on_error(str(exc)))
			else:
				self.after(0, lambda: self._finish_bg(result, on_done))

		threading.Thread(target=_task, daemon=True).start()

	def _finish_bg(self, result: object, on_done: Callable[[object], None]) -> None:
		self._busy = False
		on_done(result)

	def _on_error(self, message: str) -> None:
		self._busy = False
		self.status_var.set(message)
		messagebox.showerror("IoT Control Error", message)

	def _refresh_devices(self) -> None:
		controllable_only = not self.show_sensors_var.get()

		def _done(res: object) -> None:
			assert isinstance(res, list)
			self._all_devices = res
			self._apply_filter()
			self.status_var.set(f"Loaded {len(self._filtered_devices)} devices")

		self._run_bg(
			"Loading Home Assistant devices...",
			lambda: self._build_ha_client().get_states(controllable_only=controllable_only),
			_done,
		)

	def _apply_filter(self, selected_id: str | None = None) -> None:
		query = self.filter_var.get().strip().lower()
		if query:
			self._filtered_devices = [
				d for d in self._all_devices if query in d.friendly_name.lower() or query in d.entity_id.lower()
			]
		else:
			self._filtered_devices = list(self._all_devices)
		self.device_list.delete(0, tk.END)
		for dev in self._filtered_devices:
			self.device_list.insert(tk.END, dev.display_label)
		if self._filtered_devices:
			idx = 0
			if selected_id:
				for i, dev in enumerate(self._filtered_devices):
					if dev.entity_id == selected_id:
						idx = i
						break
			self.device_list.selection_set(idx)

	def _selected_device(self) -> IoTDevice | None:
		sel = self.device_list.curselection()
		if not sel:
			return None
		return self._filtered_devices[int(sel[0])]

	def _read_selected_device_state(self) -> None:
		dev = self._selected_device()
		if dev is None:
			self.status_var.set("No device selected")
			return

		def _done(res: object) -> None:
			assert isinstance(res, IoTDevice)
			self._all_devices = [res if d.entity_id == res.entity_id else d for d in self._all_devices]
			self._apply_filter(selected_id=res.entity_id)
			self.status_var.set(f"{res.friendly_name}: {res.formatted_state}")

		self._run_bg(f"Reading {dev.friendly_name}...", lambda: self._build_ha_client().get_entity_state(dev.entity_id), _done)

	def _run_device_action(self, action: str) -> None:
		dev = self._selected_device()
		if dev is None:
			self.status_var.set("No device selected")
			return

		def _done(res: object) -> None:
			assert isinstance(res, IoTDevice)
			self._all_devices = [res if d.entity_id == res.entity_id else d for d in self._all_devices]
			self._apply_filter(selected_id=res.entity_id)
			self.status_var.set(f"{res.friendly_name} is now {res.formatted_state}")

		self._run_bg(
			f"Sending {action} to {dev.friendly_name}...",
			lambda: self._build_ha_client().control_device(dev.entity_id, action),
			_done,
		)

	def _refresh_board_list(self) -> None:
		self.board_list.delete(0, tk.END)
		for b in self._board_presets:
			self.board_list.insert(tk.END, b.display_label)
		if self._board_presets:
			self.board_list.selection_set(0)

	def _add_board(self, transport: str) -> None:
		name = simpledialog.askstring("Add Board", "Board name:", parent=self)
		if not name:
			return
		prompt = "Base URL (e.g. http://192.168.1.50):" if transport == "http" else "COM Port (e.g. COM3@9600):"
		target = simpledialog.askstring("Add Board", prompt, parent=self)
		if not target:
			return
		preset = BoardPreset(
			name=name.strip(),
			transport=transport,
			target=target.strip(),
			method="GET",
			on_command="/on" if transport == "http" else "ON",
			off_command="/off" if transport == "http" else "OFF",
			toggle_command="/toggle" if transport == "http" else "TOGGLE",
		)
		self._board_presets.append(preset)
		self.conf["boardPresets"] = serialize_presets_json(self._board_presets)
		_save_config(self.conf)
		self._refresh_board_list()
		self.status_var.set(f"Added board {preset.name}")

	def _delete_board(self) -> None:
		sel = self.board_list.curselection()
		if not sel:
			return
		removed = self._board_presets.pop(int(sel[0]))
		self.conf["boardPresets"] = serialize_presets_json(self._board_presets)
		_save_config(self.conf)
		self._refresh_board_list()
		self.status_var.set(f"Removed board {removed.name}")

	def _run_board_action(self, action: str) -> None:
		sel = self.board_list.curselection()
		if not sel:
			self.status_var.set("No board selected")
			return
		board = self._board_presets[int(sel[0])]
		timeout = float(self.conf.get("timeout", 5))

		def _done(res: object) -> None:
			self.status_var.set(f"{board.name}: {res}")

		self._run_bg(
			f"Sending {action} to {board.name}...",
			lambda: execute_board_action(board, action, timeout=timeout),
			_done,
		)

	def _show_com_ports(self) -> None:
		try:
			ports = list_serial_ports()
		except BoardError as exc:
			messagebox.showerror("COM Ports", str(exc))
			return
		msg = "\n".join(ports) if ports else "No COM ports found."
		self.status_var.set(msg.replace("\n", ", "))
		messagebox.showinfo("Available COM Ports", msg)

	def _get_obd_client(self) -> ELM327Client:
		target = self.obd_port_var.get().strip()
		self.conf["obdPort"] = target
		_save_config(self.conf)
		return ELM327Client(target=target, timeout=min(float(self.conf.get("timeout", 5)), 3.0))

	def _read_obd_summary(self) -> None:
		def _done(res: object) -> None:
			assert isinstance(res, list)
			self.obd_list.delete(0, tk.END)
			for item in res:
				self.obd_list.insert(tk.END, item)
			self.status_var.set(", ".join(res))

		self._run_bg("Reading OBD2 summary...", lambda: self._get_obd_client().read_summary(), _done)

	def _read_obd_dtcs(self) -> None:
		def _done(res: object) -> None:
			assert isinstance(res, list)
			items = [f"DTC: {c}" for c in res] if res else ["No trouble codes found"]
			self.obd_list.delete(0, tk.END)
			for item in items:
				self.obd_list.insert(tk.END, item)
			self.status_var.set(", ".join(items))

		self._run_bg("Reading OBD2 trouble codes...", lambda: self._get_obd_client().read_dtcs(), _done)

	def _clear_obd_dtcs(self) -> None:
		if not messagebox.askyesno("Confirm Clear Codes", "Clear all OBD2 trouble codes?"):
			return

		def _done(res: object) -> None:
			self.obd_list.delete(0, tk.END)
			self.obd_list.insert(tk.END, str(res))
			self.status_var.set(str(res))

		self._run_bg("Clearing OBD2 trouble codes...", lambda: self._get_obd_client().clear_dtcs(), _done)

	def _toggle_monitor(self) -> None:
		if self._monitor is not None and self._monitor.is_running:
			self._monitor.stop()
			self._monitor = None
			self.mon_btn.config(text="Start Auto-Monitor")
			self.status_var.set("Auto-monitor stopped")
			return

		try:
			interval = max(5.0, float(self.mon_interval_var.get().strip()))
		except ValueError:
			messagebox.showerror("Invalid Interval", "Interval must be a number (minimum 5 seconds).")
			return

		csv_logger = CsvDataLogger() if self.mon_csv_var.get() else None
		self._monitor = IoTMonitor(
			on_alert=lambda msg: self.after(0, lambda m=msg: self._on_monitor_alert(m)),
			interval_seconds=interval,
			watch_com_ports=bool(self.mon_com_var.get()),
			watch_obd=bool(self.mon_obd_var.get()),
			obd_target_getter=lambda: self.obd_port_var.get().strip(),
			csv_logger=csv_logger,
		)
		self._monitor.start()
		self.mon_btn.config(text="Stop Auto-Monitor")
		self.status_var.set(f"Auto-monitor running (every {int(interval)}s)")

	def _on_monitor_alert(self, message: str) -> None:
		self.alert_list.insert(0, message)
		self.alert_list.selection_clear(0, tk.END)
		self.alert_list.selection_set(0)
		self.status_var.set(f"ALERT: {message}")
		winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)

	def _open_log_folder(self) -> None:
		folder = default_log_dir()
		folder.mkdir(parents=True, exist_ok=True)
		os.startfile(str(folder))

	def _on_close(self) -> None:
		if self._monitor is not None:
			self._monitor.stop()
		self.destroy()


if __name__ == "__main__":
	app = IoTControlApp()
	app.mainloop()
