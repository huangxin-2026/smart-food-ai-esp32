"""Smart Food AI desktop launcher; Windows only. No changes to ESP32 or API key."""
import hashlib
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
URL = 'http://127.0.0.1:8001'
EVENT = r'Local\SmartFoodAI_Public_Stop_' + hashlib.sha256(str(ROOT).lower().encode('utf-8')).hexdigest()[:24]


def install():
    """Create a NEW shortcut only on explicit --install; never modify an existing one."""
    for name in ('smart_food_start_v10_10.py', 'server_ai_v10_10.py',
                 'smart_food_ai_inventory.py', 'index_ble_v10_09.html',
                 'pwa/desktop.ico'):
        if not (ROOT / name).is_file():
            raise RuntimeError('Missing: ' + name)
    pythonw = Path(sys.executable).with_name('pythonw.exe')
    if not pythonw.is_file():
        raise RuntimeError('pythonw.exe not found.')
    env = dict(os.environ, SF_ROOT=str(ROOT), SF_PYTHONW=str(pythonw),
               SF_FILE=str(Path(__file__).resolve()), SF_ICO=str(ROOT / 'pwa' / 'desktop.ico'))
    script = r"""
$ErrorActionPreference='Stop'
$desktop=[Environment]::GetFolderPath('Desktop')
$lnk=Join-Path $desktop 'Smart Food AI Public V10.10.lnk'
if(Test-Path -LiteralPath $lnk){throw 'Public shortcut already exists. No existing shortcut was changed.'}
$w=New-Object -ComObject WScript.Shell
$s=$w.CreateShortcut($lnk)
$s.TargetPath=$env:SF_PYTHONW
$s.Arguments='"'+$env:SF_FILE+'"'
$s.WorkingDirectory=$env:SF_ROOT
$s.IconLocation=$env:SF_ICO+',0'
$s.Save()
Write-Host 'PUBLIC DESKTOP SHORTCUT CREATED'
"""
    subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script],
                   env=env,check=True)


def backend_ready():
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(URL + '/api/ai/status', timeout=2) as r:
            status = json.load(r)
        with opener.open(URL + '/pwa/manifest.webmanifest', timeout=2) as r:
            manifest = json.load(r)
        return status.get('connected') is True and status.get('stage') == 'gemini-test-public' and manifest.get('short_name') == 'Smart Food AI'
    except (OSError, ValueError, AttributeError):
        return False


def open_app():
    for name in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        root = os.environ.get(name)
        if not root:
            continue
        chrome = Path(root) / 'Google/Chrome/Application/chrome.exe'
        if chrome.is_file():
            try:
                subprocess.Popen([str(chrome), '--app=' + URL], close_fds=True)
                return
            except OSError:
                pass
    webbrowser.open(URL)


def kernel_api():
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    k.CreateEventW.restype = wintypes.HANDLE
    k.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    k.OpenEventW.restype = wintypes.HANDLE
    k.SetEvent.argtypes = [wintypes.HANDLE]
    k.SetEvent.restype = wintypes.BOOL
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    return k


def stop():
    k = kernel_api()
    h = k.OpenEventW(0x0002, False, EVENT)
    if not h:
        print('No hidden Smart Food AI backend found. If CMD server is open, use Ctrl+C there.')
        return
    try:
        if not k.SetEvent(h):
            raise ctypes.WinError(ctypes.get_last_error())
        print('STOP REQUEST SENT')
    finally:
        k.CloseHandle(h)


def run():
    if backend_ready():
        open_app()
        return
    import server_ai_v10_10 as app
    import smart_food_start_v10_10 as old
    if not (app.BASE / 'index_ble_v10_09.html').is_file() or not (app.BASE / 'pwa' / 'manifest.webmanifest').is_file():
        raise RuntimeError('Missing webpage or PWA settings. Please restore the project files.')
    try:
        server = app.ThreadingHTTPServer(('127.0.0.1', app.PORT), app.Handler)
    except OSError:
        # A second launch during initialization may see the port before it serves.
        for _ in range(15):
            if backend_ready():
                open_app()
                return
            time.sleep(0.2)
        raise RuntimeError('Port 8001 is busy. Stop the old server and try again.') from None
    k = None
    h = None
    try:
        if not old.key_path().is_file():
            raise RuntimeError('Saved Gemini key not found. Run Start_SmartFood_v10_10.cmd once to set it up.')
        try:
            app.API_KEY = old.load_or_setup(old.key_path())
        except SystemExit:
            raise RuntimeError('Saved key could not be loaded. Use the existing CMD launcher to reset it.') from None
        k = kernel_api()
        h = k.CreateEventW(None, True, False, EVENT)
        if not h:
            raise ctypes.WinError(ctypes.get_last_error())
        server.timeout = 0.4
        open_app()
        while k.WaitForSingleObject(h, 0) == 0x102:
            server.handle_request()
    finally:
        server.server_close()
        app.API_KEY = ''
        if h:
            k.CloseHandle(h)


def main():
    if os.name != 'nt':
        raise RuntimeError('Windows only.')
    if sys.argv[1:] == ['--install']:
        install()
    elif sys.argv[1:] == ['--stop']:
        stop()
    elif not sys.argv[1:]:
        if sys.stdout is None:
            sys.stdout = open(os.devnull, 'w', encoding='utf-8')
        if sys.stderr is None:
            sys.stderr = open(os.devnull, 'w', encoding='utf-8')
        run()
    else:
        raise RuntimeError('Unknown command.')


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        if sys.argv[1:] or not sys.executable.lower().endswith('pythonw.exe'):
            print('Smart Food AI:', e, file=sys.stderr)
            sys.exit(1)
        ctypes.windll.user32.MessageBoxW(None, str(e), 'Smart Food AI', 0x10)
