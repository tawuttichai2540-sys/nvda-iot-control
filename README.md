# NVDA IoT Control

An NVDA add-on and standalone Windows desktop application (`IoTControl.exe`) for controlling smart home devices, reading solar/battery sensors, connecting directly to IoT boards (ESP32, ESP8266, Arduino), and reading vehicle diagnostics via OBD2 (ELM327).

## Features

- **Home Assistant (REST API)**
  - Browse and filter controllable entities (`light`, `switch`, `fan`, `cover`, `lock`, `climate`, `media_player`, `scene`, `script`, `automation`, `input_boolean`, `button`).
  - Toggle, Turn On, Turn Off, and Read State with spoken feedback via NVDA.
  - **Show Sensors**: Display and read `sensor` entities with units of measurement (e.g. Solar PV watts, battery percentage, temperature).
- **Direct Boards (HTTP / USB Serial)**
  - **HTTP (Wi-Fi)**: Send `GET` or `POST` commands directly to ESP32, ESP8266, or Raspberry Pi Pico W web endpoints.
  - **USB Serial (COM Port)**: Send line-terminated commands over Serial (e.g. `COM3@9600`) to Arduino or USB-connected boards, and list available COM ports.
- **OBD2 Vehicle Diagnostics (ELM327)**
  - Read live vehicle summary: Battery voltage (V), Engine RPM, Speed (km/h), and Coolant Temperature (°C).
  - Read and clear Diagnostic Trouble Codes (DTC / Check Engine).
- **Auto-Monitor & CSV Data Logger**
  - Background monitoring for USB/COM port plug/unplug events, Home Assistant favorite device state changes, and OBD2 low-battery / high-coolant-temp warnings.
  - Daily UTF-8 CSV logging (`%APPDATA%\NVDA-IoT-Control\logs\iot_log_YYYY-MM-DD.csv`).
- **Thai Localization (`th`)**
  - Includes Thai UI translations in `addon/locale/th/LC_MESSAGES/nvda.po`.

## Keyboard Shortcuts (NVDA Add-on)

All shortcuts can be customized in **NVDA Settings -> Input Gestures -> IoT Control**:

- `NVDA+Alt+I`: Open the **IoT Device Control** dialog (also in **Tools -> IoT Device Control...**).
- `NVDA+Alt+1` / `NVDA+Alt+2`: Toggle Favorite Home Assistant Device 1 / 2.
- `NVDA+Shift+Alt+1` / `NVDA+Shift+Alt+2`: Announce current state of Favorite Device 1 / 2.
- `NVDA+Alt+B`: Toggle the first configured Direct IoT Board.
- `NVDA+Alt+O`: Read OBD2 car summary (Battery, RPM, Speed, Coolant Temp).
- `NVDA+Alt+M`: Toggle background Auto-Monitor on/off.

## Building the `.nvda-addon` Package

```bash
python build_addon.py
```

The package will be generated at `dist/iotControl-1.3.0.nvda-addon` (including compiled `.mo` locale files).

## Running Tests

```bash
python tests/test_iotControl.py -v
```

## License

Licensed under the GNU General Public License (see [LICENSE](LICENSE)).
