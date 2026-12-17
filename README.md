# NVDA IoT Control

An NVDA add-on for controlling smart home devices, reading solar/battery sensors, and sending direct commands to IoT boards (ESP32, ESP8266, Arduino) using keyboard shortcuts and an accessible dialog.

## Features

- **Home Assistant (REST API)**
  - Browse and filter controllable entities (`light`, `switch`, `fan`, `cover`, `lock`, `climate`, `media_player`, `scene`, `script`, `automation`, `input_boolean`, `button`).
  - Toggle, Turn On, Turn Off, and Read State with spoken feedback via NVDA.
  - **Show Sensors**: Display and read `sensor` entities with units of measurement (e.g. Solar PV watts, battery percentage, temperature).
- **Direct Boards (HTTP / USB Serial)**
  - **HTTP (Wi-Fi)**: Send `GET` or `POST` commands directly to ESP32, ESP8266, or Raspberry Pi Pico W web endpoints.
  - **USB Serial (COM Port)**: Send line-terminated commands over Serial (e.g. `COM3@9600`) to Arduino or USB-connected boards, and list available COM ports.

## Keyboard Shortcuts

All shortcuts can be customized in **NVDA Settings -> Input Gestures -> IoT Control**:

- `NVDA+Alt+I`: Open the **IoT Device Control** dialog (also in **Tools -> IoT Device Control...**).
- `NVDA+Alt+1` / `NVDA+Alt+2`: Toggle Favorite Home Assistant Device 1 / 2.
- `NVDA+Shift+Alt+1` / `NVDA+Shift+Alt+2`: Announce current state of Favorite Device 1 / 2.
- `NVDA+Alt+B`: Toggle the first configured Direct IoT Board.

## Configuration

Open **NVDA Settings -> IoT Control** to configure:

- **Home Assistant URL** (e.g. `http://homeassistant.local:8123`)
- **Long-Lived Access Token**
- **Request timeout (seconds)** & **Verify SSL certificate**
- **Favorite Device 1 & 2** (`entity_id`)

## Building the `.nvda-addon` Package

```bash
python build_addon.py
```

The package will be generated at `dist/iotControl-1.0.0.nvda-addon`.

## Running Tests

```bash
python tests/test_iotControl.py -v
```

## License

Licensed under the GNU General Public License (see [LICENSE](LICENSE)).
