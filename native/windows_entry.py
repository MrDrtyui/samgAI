"""Check the Windows GUI prerequisites before pywebview can fall back to MSHTML."""

import runpy
import sys
from pathlib import Path


HEADLESS = {"--self-check", "--probe", "--voice-worker", "--console", "--init"}
GUI_ERROR_SHOWN = 73  # native/launch.go suppresses its generic dialog for this code.
NET_KEY = r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full"
# Same channels and order as pywebview 5.4 platforms/winforms.py on x64.
EDGE_CLIENTS = (
    "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",  # WebView2 Runtime
    "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",  # Beta
    "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",  # Dev
    "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",  # Canary
)


def gui_requirement():
    import winreg

    def read(root, path, name):
        try:
            with winreg.OpenKey(root, path) as key:
                return winreg.QueryValueEx(key, name)[0]
        except OSError:
            return None

    release = read(winreg.HKEY_LOCAL_MACHINE, NET_KEY, "Release")
    if not isinstance(release, int) or release < 394802:
        return ".NET Framework 4.6.2+"

    edge = "Microsoft Edge WebView2 Runtime 86.0.622.0+"
    for client in EDGE_CLIENTS:
        for root, base in (
            (winreg.HKEY_CURRENT_USER, "SOFTWARE"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node"),
        ):
            version = read(root, rf"{base}\Microsoft\EdgeUpdate\Clients\{client}", "pv")
            if version is None:
                continue
            try:
                parts = tuple(map(int, str(version).split(".")))
            except ValueError:
                # A malformed first component also aborts pywebview's search.
                return edge
            if len(parts) == 4 and min(parts) >= 0 and parts >= (86, 0, 622, 0):
                return None
    return edge


def show_error(requirement):
    import ctypes

    message = (
        f"Терезені ашу үшін {requirement} қажет. Жүйе әкімшісіне хабарласыңыз.\n\n"
        f"Для открытия окна требуется {requirement}. Обратитесь к администратору."
    )
    if sys.stderr is not None:
        print(message, file=sys.stderr)
    return ctypes.windll.user32.MessageBoxW(None, message, "Samgai", 0x10)


def main():
    if HEADLESS.isdisjoint(sys.argv[1:]):
        requirement = gui_requirement()
        if requirement:
            raise SystemExit(GUI_ERROR_SHOWN if show_error(requirement) else 1)
    app = Path(__file__).resolve().with_name("app.py")
    runpy.run_path(str(app), run_name="__main__")


if __name__ == "__main__":
    main()
