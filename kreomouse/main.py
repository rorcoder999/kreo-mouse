import sys
import traceback

from . import winapi
from .config import Config


def main():
    winapi.set_dpi_aware()
    mutex = winapi.single_instance()
    if mutex is None:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, "KreoMouse is already running (look in the tray).", "KreoMouse", 0x40)
        return
    from .engine import Engine
    from .ui import App

    cfg = Config()
    engine = Engine(cfg)
    engine.start()
    try:
        App(cfg, engine, start_hidden="--tray" in sys.argv).run()
    except Exception:
        traceback.print_exc()
        raise
    finally:
        engine.stop()
        cfg.save_now()


if __name__ == "__main__":
    main()
