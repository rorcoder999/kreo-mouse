"""The mapping engine: turns controller state into mouse movement, clicks, scroll and keys."""
import math
import queue
import threading
import time

from . import winapi
from .config import SENS_STEPS
from .pad import PadManager, PadState

COMBO_BUTTONS = ("back", "start")


def parse_keys(spec: str):
    """'ctrl+shift+t' -> [VK_LCONTROL, VK_LSHIFT, 'T']"""
    vks = []
    for part in spec.lower().split("+"):
        part = part.strip()
        if part in winapi.VK:
            vks.append(winapi.VK[part])
        elif len(part) == 1 and part.isalnum():
            vks.append(ord(part.upper()))
        elif part.startswith("f") and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vks.append(0x6F + int(part[1:]))
    return vks


class Output:
    """Ref-counted mouse buttons and keys, so two controls bound to the same thing don't fight."""

    def __init__(self):
        self.mouse = {}
        self.keys = {}

    def mouse_down(self, b):
        self.mouse[b] = self.mouse.get(b, 0) + 1
        if self.mouse[b] == 1:
            winapi.mouse_button(b, True)

    def mouse_up(self, b):
        if self.mouse.get(b, 0) <= 0:
            return
        self.mouse[b] -= 1
        if self.mouse[b] == 0:
            winapi.mouse_button(b, False)

    def key_down(self, vk):
        self.keys[vk] = self.keys.get(vk, 0) + 1
        if self.keys[vk] == 1:
            winapi.key(vk, True)

    def key_up(self, vk):
        if self.keys.get(vk, 0) <= 0:
            return
        self.keys[vk] -= 1
        if self.keys[vk] == 0:
            winapi.key(vk, False)

    def release_all(self):
        for b, n in list(self.mouse.items()):
            if n > 0:
                winapi.mouse_button(b, False)
        for vk, n in list(self.keys.items()):
            if n > 0:
                winapi.key(vk, False)
        self.mouse.clear()
        self.keys.clear()


def radial(x, y, dz, outer):
    """Radial deadzone + outer deadzone. Returns (unit_x, unit_y, magnitude 0..1)."""
    m = math.hypot(x, y)
    if m <= dz or m == 0:
        return 0.0, 0.0, 0.0
    mag = min(1.0, (m - dz) / max(1e-6, outer - dz))
    return x / m, y / m, mag


class Engine:
    def __init__(self, cfg):
        self.cfg = cfg
        self.pads = PadManager()
        self.out = Output()
        self.events = queue.Queue()      # (kind, payload) for the UI: toasts, status
        self.commands = queue.Queue()    # (fn, args) to run on the engine thread
        self.view = {}                   # live snapshot for the settings window
        self._stop = threading.Event()
        self._thread = None

        self.prev_buttons = set()
        self.held = {}                   # button -> release callback
        self.trig_down = {"lt": False, "rt": False}
        self.combo_t = 0.0
        self.combo_seen = False
        self.combo_fired = False
        self.precision_holds = 0
        self.precision_toggled = False

        self.acc_x = self.acc_y = 0.0
        self.acc_sv = self.acc_sh = 0.0
        self.vel = [0.0, 0.0]
        self.full_tilt_t = 0.0
        self.stick_prev = {"left": (0.0, 0.0), "right": (0.0, 0.0)}

        self.tp_prev = {}
        self.tp_session = None
        self.connected = False

    # ------------------------------------------------------------ lifecycle
    def start(self):
        self._thread = threading.Thread(target=self._run, name="engine", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self.out.release_all()
        self.pads.close()

    def toast(self, text):
        self.events.put(("toast", text))

    def call(self, fn, *args):
        """Run fn on the engine thread (used by the tray and settings window)."""
        self.commands.put((fn, args))

    # ------------------------------------------------------------ main loop
    def _run(self):
        winapi.high_res_timer(True)
        last = time.perf_counter()
        try:
            while not self._stop.is_set():
                period = 1.0 / max(60, min(1000, self.cfg["poll_hz"]))
                now = time.perf_counter()
                dt = min(0.05, now - last)
                last = now
                self.pads.hid.override = self.cfg["hid_override"]
                while not self.commands.empty():
                    fn, args = self.commands.get_nowait()
                    try:
                        fn(*args)
                    except Exception as e:
                        self.events.put(("error", repr(e)))
                try:
                    self.step(self.pads.poll(), dt)
                except Exception as e:  # never let one bad frame kill the mouse
                    self.events.put(("error", repr(e)))
                spent = time.perf_counter() - now
                time.sleep(max(0.0, period - spent))
        finally:
            winapi.high_res_timer(False)

    def step(self, s: PadState, dt: float):
        cfg = self.cfg
        if s.connected != self.connected:
            self.connected = s.connected
            self.events.put(("status", s.name if s.connected else "No controller"))
            if not s.connected:
                self._release_everything()
        if not s.connected:
            self.view = {"state": s, "enabled": cfg["enabled"]}
            return

        # virtual trigger buttons with hysteresis
        pressed = set(s.buttons)
        t = cfg["triggers"]
        for name, val in (("lt", s.lt), ("rt", s.rt)):
            down = val > t["release"] if self.trig_down[name] else val >= t["press"]
            self.trig_down[name] = down
            if down:
                pressed.add(name)

        self._combo(pressed, dt)

        new = pressed - self.prev_buttons
        gone = self.prev_buttons - pressed
        binds = cfg["buttons"]

        if not cfg["enabled"]:
            for b in new:
                if binds.get(b) == "toggle_mouse":
                    self.set_enabled(True)
            self.prev_buttons = pressed
            self.view = {"state": s, "enabled": False}
            return

        for b in gone:
            if b in COMBO_BUTTONS:
                if not self.combo_seen:
                    self._tap(b, binds.get(b, "none"), s)
            else:
                rel = self.held.pop(b, None)
                if rel:
                    rel()
        for b in new:
            if b not in COMBO_BUTTONS:
                self._press(b, binds.get(b, "none"), s)
        if not ({"back", "start"} & pressed):
            self.combo_seen = False
        self.prev_buttons = pressed
        if not cfg["enabled"]:  # a button just turned mouse mode off
            return

        precision = cfg["precision_factor"] if (self.precision_holds > 0 or self.precision_toggled) else 1.0
        sens = cfg["sensitivity"] * precision

        mx = my = 0.0
        sv = sh = 0.0
        for side, (x, y) in (("left", (s.lx, s.ly)), ("right", (s.rx, s.ry))):
            role = cfg[f"{side}_stick"]
            if role == "cursor":
                if cfg["stick_style"] == "trackpad":
                    dx, dy = self._stick_trackpad(side, x, y, dt, sens)
                else:
                    dx, dy = self._stick_joystick(x, y, dt, sens)
                mx += dx
                my += dy
            elif role == "scroll":
                v, h = self._stick_scroll(x, y, dt)
                sv += v
                sh += h

        if s.has_touchpad and cfg["trackpad"]["enabled"]:
            dx, dy, v, h = self._trackpad(s, dt, sens)
            mx += dx
            my += dy
            sv += v
            sh += h
        else:
            self.tp_prev = {}
            self.tp_session = None

        self._emit_move(mx, my)
        self._emit_scroll(sv, sh)
        self.view = {"state": s, "enabled": True, "precision": precision < 1.0,
                     "sens": cfg["sensitivity"], "style": cfg["stick_style"]}

    # ------------------------------------------------------------ buttons
    def _combo(self, pressed, dt):
        if all(b in pressed for b in COMBO_BUTTONS):
            self.combo_seen = True
            self.combo_t += dt
            if not self.combo_fired and self.combo_t * 1000 >= self.cfg["toggle_combo_ms"]:
                self.combo_fired = True
                self.set_enabled(not self.cfg["enabled"])
        else:
            self.combo_t = 0.0
            if not any(b in pressed for b in COMBO_BUTTONS):
                self.combo_fired = False

    def _press(self, button, action, s):
        rel = self._start_action(action, s)
        if rel:
            self.held[button] = rel

    def _tap(self, button, action, s):
        rel = self._start_action(action, s)
        if rel:
            time.sleep(0.01)
            rel()

    def _start_action(self, action, s):
        """Start an action; return a release callback for held actions, or None."""
        o = self.out
        if action.startswith("click_"):
            b = action[6:]
            if b == "auto":
                b = "left"
                tp = self.cfg["trackpad"]
                if tp["right_click_zone"] and s.touches and s.touches[0].x > 0.5:
                    b = "right"
                if self.tp_session:
                    self.tp_session["clicked"] = True
            o.mouse_down(b)
            return lambda: o.mouse_up(b)
        if action.startswith("key:"):
            vks = parse_keys(action[4:])
            for vk in vks:
                o.key_down(vk)

            def release():
                for vk in reversed(vks):
                    o.key_up(vk)
            return release
        if action == "precision":
            self.precision_holds += 1

            def release():
                self.precision_holds = max(0, self.precision_holds - 1)
            return release
        if action == "precision_toggle":
            self.precision_toggled = not self.precision_toggled
            self.toast("Precision ON" if self.precision_toggled else "Precision OFF")
        elif action in ("sens_up", "sens_down"):
            self.step_sensitivity(+1 if action == "sens_up" else -1)
        elif action == "stick_style_toggle":
            st = "trackpad" if self.cfg["stick_style"] == "joystick" else "joystick"
            self.cfg["stick_style"] = st
            self.stick_prev = {"left": (0.0, 0.0), "right": (0.0, 0.0)}
            self.cfg.save()
            self.toast("Stick: trackpad style" if st == "trackpad" else "Stick: joystick style")
            self.events.put(("config", None))
        elif action == "osk":
            winapi.toggle_osk()
        elif action == "toggle_mouse":
            self.set_enabled(not self.cfg["enabled"])
        return None

    def step_sensitivity(self, direction):
        cur = self.cfg["sensitivity"]
        idx = min(range(len(SENS_STEPS)), key=lambda i: abs(SENS_STEPS[i] - cur))
        idx = max(0, min(len(SENS_STEPS) - 1, idx + direction))
        self.cfg["sensitivity"] = SENS_STEPS[idx]
        self.cfg.save()
        self.toast(f"Speed {SENS_STEPS[idx]:g}x")
        self.events.put(("config", None))

    def set_enabled(self, on):
        self.cfg["enabled"] = on
        self.cfg.save()
        if not on:
            self._release_everything()
        if self.cfg["rumble"]:
            self.pads.rumble(0.6 if on else 0.3, 120 if on else 60)
        self.toast("Mouse mode ON" if on else "Mouse mode OFF")
        self.events.put(("config", None))

    def _release_everything(self):
        for rel in list(self.held.values()):
            try:
                rel()
            except Exception:
                pass
        self.held.clear()
        self.out.release_all()
        self.precision_holds = 0
        self.vel = [0.0, 0.0]
        self.tp_prev = {}
        self.tp_session = None

    # ------------------------------------------------------------ sticks
    def _stick_joystick(self, x, y, dt, sens):
        c = self.cfg["stick"]
        ux, uy, mag = radial(x, y, c["deadzone"], c["outer_deadzone"])
        speed = c["max_speed"] * (mag ** max(0.2, c["curve"])) * sens
        if mag >= 0.98:
            self.full_tilt_t += dt
            delay = c["accel_delay_ms"] / 1000
            if self.full_tilt_t > delay and c["accel_boost"] > 1:
                ramp = min(1.0, (self.full_tilt_t - delay) / max(0.001, c["accel_ramp_ms"] / 1000))
                speed *= 1 + (c["accel_boost"] - 1) * ramp
        else:
            self.full_tilt_t = 0.0
        tx, ty = ux * speed, -uy * speed  # screen Y grows downward
        if c["invert_x"]:
            tx = -tx
        if c["invert_y"]:
            ty = -ty
        sm = c["smoothing"]
        if sm > 0:
            a = 1 - math.exp(-dt / (sm * 0.12))
            self.vel[0] += (tx - self.vel[0]) * a
            self.vel[1] += (ty - self.vel[1]) * a
        else:
            self.vel = [tx, ty]
        return self.vel[0] * dt, self.vel[1] * dt

    def _stick_trackpad(self, side, x, y, dt, sens):
        """Stick as a trackpad: pushing the stick out drags the cursor like a finger;
        letting it spring back is like lifting the finger (ignored)."""
        c = self.cfg["stick"]
        tp = self.cfg["stick_trackpad"]
        ux, uy, mag = radial(x, y, c["deadzone"], c["outer_deadzone"])
        px, py = ux * mag, -uy * mag
        if c["invert_x"]:
            px = -px
        if c["invert_y"]:
            py = -py
        ox, oy = self.stick_prev[side]
        self.stick_prev[side] = (px, py)
        dx, dy = px - ox, py - oy
        om = math.hypot(ox, oy)
        if om > 1e-4:  # drop the inward (spring-back) component of the motion
            rx, ry = ox / om, oy / om
            inward = dx * rx + dy * ry
            if inward < 0:
                dx -= inward * rx
                dy -= inward * ry
        mx, my = dx * tp["range_px"] * sens, dy * tp["range_px"] * sens
        if tp["edge_glide"] and mag >= 0.97:
            pm = math.hypot(px, py)
            if pm > 0:
                mx += px / pm * tp["edge_speed"] * sens * dt
                my += py / pm * tp["edge_speed"] * sens * dt
        return mx, my

    def _stick_scroll(self, x, y, dt):
        c = self.cfg["scroll"]
        ux, uy, mag = radial(x, y, c["deadzone"], self.cfg["stick"]["outer_deadzone"])
        if mag == 0:
            return 0.0, 0.0
        rate = c["speed"] * 120 * (mag ** max(0.2, c["curve"])) * dt
        v = uy * rate
        h = ux * rate if c["horizontal"] else 0.0
        if c["horizontal"] and abs(ux) < 0.35:  # don't drift sideways when scrolling vertically
            h = 0.0
        if abs(uy) < 0.35 and c["horizontal"]:
            v = 0.0
        if c["invert"]:
            v, h = -v, -h
        return v, h

    # ------------------------------------------------------------ real trackpad (D mode)
    def _trackpad(self, s, dt, sens):
        c = self.cfg["trackpad"]
        touches = {t.id: t for t in s.touches}
        now = time.monotonic()
        mx = my = sv = sh = 0.0
        aspect = s.touch_aspect

        if touches and self.tp_session is None:
            first = next(iter(touches.values()))
            # Edge scrolling: a finger that lands on the right edge scrolls vertically,
            # one that lands on the bottom edge scrolls sideways (for single-touch pads).
            mode = "move"
            if c["edge_scroll"]:
                if first.x >= 1 - c["edge_width"]:
                    mode = "vscroll"
                elif c["edge_scroll_horizontal"] and first.y >= 1 - min(0.5, c["edge_width"] * aspect):
                    mode = "hscroll"
            self.tp_session = {"t0": now, "x0": first.x, "y0": first.y, "max": 0, "moved": 0.0,
                               "clicked": "pad_click" in s.buttons, "mode": mode}
        if self.tp_session is not None:
            ses = self.tp_session
            ses["max"] = max(ses["max"], len(touches))
            if "pad_click" in s.buttons:
                ses["clicked"] = True

        common = [i for i in touches if i in self.tp_prev]
        if common:
            ddx = sum(touches[i].x - self.tp_prev[i][0] for i in common) / len(common)
            ddy = sum(touches[i].y - self.tp_prev[i][1] for i in common) / len(common)
            ddy /= aspect  # same physical scale on both axes
            if self.tp_session:
                self.tp_session["moved"] += math.hypot(ddx, ddy)
            mode = self.tp_session["mode"] if self.tp_session else "move"
            if len(touches) == 1 and mode in ("vscroll", "hscroll"):
                # dragging down/right along the edge scrolls down/right, like a scrollbar
                k = 120 * 30 * c["edge_scroll_speed"] * (-1 if c["edge_scroll_invert"] else 1)
                if mode == "vscroll":
                    sv = -ddy * k
                else:
                    sh = ddx * k
            elif len(touches) == 1:
                v = math.hypot(ddx, ddy) / max(dt, 1e-3)  # pad widths per second
                gain = 1000 * c["sensitivity"] * sens * (1 + c["accel"] * min(3.0, v))
                mx, my = ddx * gain, ddy * gain
            elif len(touches) >= 2 and c["two_finger_scroll"]:
                k = 120 * 25 * c["scroll_speed"]
                direction = 1 if c["natural_scroll"] else -1
                sv = ddy * k * direction
                sh = -ddx * k * direction
        if not touches and self.tp_session is not None:
            ses = self.tp_session
            dur = (now - ses["t0"]) * 1000
            if (c["tap_to_click"] and not ses["clicked"] and dur <= c["tap_ms"]
                    and ses["moved"] <= c["tap_move"]):
                btn = "right" if ses["max"] >= 2 else "left"
                self.out.mouse_down(btn)
                self.out.mouse_up(btn)
            self.tp_session = None
        self.tp_prev = {i: (t.x, t.y) for i, t in touches.items()}
        return mx, my, sv, sh

    # ------------------------------------------------------------ output
    def _emit_move(self, dx, dy):
        self.acc_x += dx
        self.acc_y += dy
        ix, iy = int(self.acc_x), int(self.acc_y)
        if ix or iy:
            self.acc_x -= ix
            self.acc_y -= iy
            if self.cfg["move_method"] == "exact":
                winapi.move_exact(ix, iy)
            else:
                winapi.move_relative(ix, iy)

    def _emit_scroll(self, v, h):
        # smooth = 1/6-notch steps (high-resolution wheel), otherwise whole notches
        unit = 20 if self.cfg["scroll"]["smooth"] else 120
        if v == 0:
            self.acc_sv = 0.0
        self.acc_sv += v
        self.acc_sh += h
        iv = int(self.acc_sv / unit) * unit
        ih = int(self.acc_sh / unit) * unit
        if iv:
            self.acc_sv -= iv
            winapi.wheel(iv)
        if ih:
            self.acc_sh -= ih
            winapi.wheel(ih, horizontal=True)
        if h == 0:
            self.acc_sh = 0.0
