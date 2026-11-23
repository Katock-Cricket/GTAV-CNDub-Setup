import json
import os
import tempfile
import threading
import tkinter as tk
import winreg
from pathlib import Path
from tkinter import messagebox

import webview

from installer import PACKAGE_DIR, get_operation_status, install_main, request_shutdown, uninstall_main

ASSETS = Path(__file__).resolve().parent / 'Assets'
SETTINGS = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'GTAV-CNDub-Setup' / 'config.json'


def is_webview2_installed():
    paths = (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients"),
    )
    for hive, path in paths:
        try:
            with winreg.OpenKey(hive, path + r"\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}") as key:
                version = winreg.QueryValueEx(key, "pv")[0]
                if version and version != "0.0.0.0":
                    return True
        except OSError:
            continue
    return False


def check_dotnet_version():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full") as key:
            release = winreg.QueryValueEx(key, "Release")[0]
            return release >= 528040
    except OSError:
        return False


def _load_directory():
    for path in (SETTINGS, ASSETS / 'config.json'):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, dict) and isinstance(data.get('game_dir'), str):
                return data['game_dir']
        except (OSError, ValueError):
            continue
    return ''


def _save_directory(directory):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=SETTINGS.parent) as temporary:
        staged = Path(temporary) / SETTINGS.name
        staged.write_text(json.dumps({'game_dir': directory}, ensure_ascii=False), encoding='utf-8')
        os.replace(staged, SETTINGS)


class API:
    def __init__(self):
        self.directory = _load_directory()

    def get_directory(self):
        return self.directory

    def select_directory(self):
        directories = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
        if directories:
            _save_directory(directories[0])
            self.directory = directories[0]
        return self.directory

    def install(self, modules=None):
        return install_main(self.directory, modules)

    def uninstall(self):
        return uninstall_main(self.directory)

    def operation_status(self):
        return get_operation_status()


def _close_handler(window):
    waiting = False

    def close_after_operation(operation):
        operation.join()
        window.destroy()

    def on_closing():
        nonlocal waiting
        operation = request_shutdown()
        if operation is None or not operation.is_alive():
            return True
        if not waiting:
            threading.Thread(target=close_after_operation, args=(operation,), daemon=True).start()
            waiting = True
        return False

    return on_closing


def _show_prerequisite(message, installer_name):
    root = tk.Tk()
    root.withdraw()
    try:
        installer = PACKAGE_DIR / 'pre_install' / installer_name
        messagebox.showerror('错误', message, parent=root)
        if installer.is_file():
            try:
                os.startfile(str(installer))
            except OSError as exc:
                messagebox.showerror('启动前置程序失败', str(exc), parent=root)
        else:
            messagebox.showerror('前置程序缺失', str(installer), parent=root)
    finally:
        root.destroy()


if __name__ == '__main__':
    if not check_dotnet_version():
        _show_prerequisite('未检测到 .NET Framework 4.8 或更高版本。安装后可能需要重启电脑。',
                           '.NET4.8安装程序.exe')
        raise SystemExit(1)

    if not is_webview2_installed():
        _show_prerequisite('未检测到 WebView2 运行时。安装后请重新打开安装器。', 'WebView2安装程序.exe')
        raise SystemExit(2)

    window = webview.create_window(
        'GTAV中配MOD安装器丨Powered by Cyber蝈蝈总 和 鼠子Tomoriゞ ',
        str(ASSETS / 'UI' / 'index.html'),
        js_api=API(),
        width=920,
        height=680
    )
    window.events.closing += _close_handler(window)
    try:
        webview.start()
    finally:
        operation = request_shutdown()
        if operation is not None:
            operation.join()
