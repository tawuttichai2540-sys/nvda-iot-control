# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2026 NV Access Limited
# This file is covered by the GNU General Public License.
# See the file COPYING for more details.

"""CSV Data Logger for recording IoT, Solar, and OBD2 readings over time."""

import csv
from datetime import datetime
import os
import pathlib


def default_log_dir() -> pathlib.Path:
	"""Return the default directory for IoT Control CSV logs."""
	appdata = os.environ.get("APPDATA")
	if appdata:
		return pathlib.Path(appdata) / "NVDA-IoT-Control" / "logs"
	return pathlib.Path.home() / ".nvda-iot-control" / "logs"


class CsvDataLogger:
	"""Appends timestamped IoT/OBD2 readings and alerts to a daily CSV file."""

	def __init__(self, log_dir: pathlib.Path | None = None):
		self.log_dir = pathlib.Path(log_dir) if log_dir is not None else default_log_dir()
		self.log_dir.mkdir(parents=True, exist_ok=True)

	def current_log_file(self) -> pathlib.Path:
		"""Return today's CSV log file path."""
		date_str = datetime.now().strftime("%Y-%m-%d")
		return self.log_dir / f"iot_log_{date_str}.csv"

	def log_entry(self, source: str, message: str) -> pathlib.Path:
		"""Append a timestamped entry to today's CSV log file."""
		path = self.current_log_file()
		is_new = not path.exists() or path.stat().st_size == 0
		timestamp = datetime.now().isoformat(timespec="seconds")

		with path.open("a", encoding="utf-8-sig", newline="") as fh:
			writer = csv.writer(fh)
			if is_new:
				writer.writerow(["timestamp", "source", "message"])
			writer.writerow([timestamp, source, message])
		return path
