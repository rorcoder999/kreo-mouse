# KreoMouse

Use the **Kreo Mirage** controller (or any Xbox / PlayStation-style pad) as a mouse on Windows.

**Start it:** double-click **KreoMouse** on the desktop (or `dist\KreoMouse.exe`). The settings window opens and a controller icon appears in the tray (orange = mouse mode on, grey = off). Closing the window keeps it running in the tray; use the tray menu → **Quit** to exit.

## Default controls

| Control | Action |
|---|---|
| Left stick | Move cursor |
| Right stick | Scroll (up/down and sideways) |
| Trackpad *(D mode only)* | Move cursor · tap = left click · press right half = right click · **slide one finger along the right edge = scroll** (bottom-edge sideways scroll can be turned on) · 2-finger tap/drag = right click/scroll if the pad reports two fingers |
| **LT** | Left click (hold to drag) |
| **RT** | Right click |
| **LB** | **Ctrl** (hold) |
| **RB** | **Shift** (hold) |
| R3 | Alt (hold) |
| A / B / X | Left / right / middle click |
| Y | Precision mode while held (slow cursor) |
| L3 | Switch the cursor stick between **joystick** and **trackpad** style |
| D-pad ↑ / ↓ | Sensitivity up / down |
| D-pad ← / → | Browser back / forward |
| Back | On-screen keyboard |
| Start | Windows key |
| Home, or hold Back + Start 1 s | Mouse mode on / off (so games get the controller) |

Every button can be changed in **Settings → Buttons**, including your own combos such as `key:ctrl+shift+t`.

## Stick styles

- **Joystick:** tilt = speed. Tune it with deadzone, response curve, max speed, full-tilt boost and smoothing.
- **Trackpad:** the stick works like a finger on a pad. Pushing it out drags the cursor by an amount you set. Letting it spring back to the centre doesn't move the cursor, so you can "swipe" again. Holding it at the rim keeps the cursor gliding.

## Trackpad needs D mode

In X mode (Xbox), Windows can't see the trackpad. To use it, switch the Mirage to D mode (PlayStation-style); KreoMouse picks it up automatically. If Steam is running, turn off *PlayStation Configuration Support* so Steam doesn't take over the controller. Settings → General shows which mode was detected and the raw data.

## Notes

- Settings are saved in `%APPDATA%\KreoMouse\config.json`.
- Windows won't let it control apps running as administrator (Task Manager, installers) unless KreoMouse itself runs as admin.
- Run from source: `python kreomouse_app.pyw`. Rebuild the exe: `python -m PyInstaller --onefile --noconsole --name KreoMouse --icon kreomouse.ico kreomouse_app.pyw`.
