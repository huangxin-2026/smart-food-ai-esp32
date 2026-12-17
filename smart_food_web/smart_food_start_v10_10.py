"""Windows launcher for Smart Food AI V10_10. Keeps the API key in user-scoped DPAPI."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import webbrowser
from getpass import getpass


class Blob(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(data, protect):
    if os.name != 'nt':
        raise RuntimeError('Windows is required for DPAPI.')
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    func = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    # Second argument is an optional description (or output description pointer).
    func.argtypes = [ctypes.POINTER(Blob), wintypes.LPCWSTR if protect else ctypes.c_void_p,
                     ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                     wintypes.DWORD, ctypes.POINTER(Blob)]
    func.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    src = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    dst = Blob()
    if not func(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        kernel.LocalFree(ctypes.cast(dst.pbData, ctypes.c_void_p))


def key_path():
    root = os.environ.get('LOCALAPPDATA')
    if not root:
        raise RuntimeError('LOCALAPPDATA is not available.')
    return Path(root) / 'SmartFoodAI_Public' / 'gemini_key.dpapi'


def valid_key(key):
    return bool(re.fullmatch(r'(?:AQ\.|AIza)[A-Za-z0-9_.-]{15,200}', key))


def load_or_setup(path, replace=False):
    if path.exists() and not replace:
        try:
            key = dpapi(path.read_bytes(), False).decode('utf-8')
            if not valid_key(key):
                raise ValueError('invalid saved key')
        except (OSError, UnicodeError, ValueError):
            print('Saved key cannot be read. Use the reset launcher option.')
            raise SystemExit(1) from None
        print('Saved Gemini key loaded securely. No copying required.')
        return key
    print('First setup / key replacement: obtain your own key from https://aistudio.google.com/apikey')
    key = getpass('Gemini API key (hidden input): ').strip()
    if not valid_key(key):
        raise SystemExit('Key format not recognized. Please try again.')
    encrypted = dpapi(key.encode('utf-8'), True)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temp = Path(f.name)
            f.write(encrypted)
        os.replace(temp, path)
    finally:
        if temp is not None and temp.exists():
            temp.unlink()
    print('Gemini key encrypted and saved for this Windows user. API validity is checked on generation.')
    return key


def open_browser(url):
    paths = [Path(os.environ.get(name, '')) / 'Google/Chrome/Application/chrome.exe'
             for name in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA') if os.environ.get(name)]
    for path in paths:
        if path.is_file():
            try:
                subprocess.Popen([str(path), url])
                return
            except OSError:
                pass
    webbrowser.open(url)


def main():
    if os.name != 'nt':
        raise SystemExit('This launcher is for Windows.')
    import server_ai_v10_10 as app
    if not (app.BASE / 'index_ble_v10_09.html').is_file():
        raise SystemExit('Missing index_ble_v10_09.html. Keep the launcher beside the V10_09 webpage.')
    args = sys.argv[1:]
    if args not in ([], ['--reset-key']):
        raise SystemExit('Usage: py smart_food_start_v10_10.py [--reset-key]')
    try:
        server = app.ThreadingHTTPServer(('127.0.0.1', app.PORT), app.Handler)
    except OSError:
        raise SystemExit('Port 8001 is busy. Stop the previous server with Ctrl+C, then restart.') from None
    try:
        app.API_KEY = load_or_setup(key_path(), replace=bool(args))
        print('Smart Food AI V10_10 - ready. Ctrl+C to stop.', flush=True)
        print('Open in Chrome: ' + app.ORIGIN, flush=True)
        try:
            open_browser(app.ORIGIN)
        except OSError:
            print('Open the address above manually.')
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        app.API_KEY = ''


if __name__ == '__main__':
    main()
