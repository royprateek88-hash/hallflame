"""Direct system controls: volume, media, Settings pages, folders, desktop, lock, screenshots, brightness.

Each one is a single fast call (no UI walking), so voice requests like "volume 40", "next song",
"Bluetooth settings kholo" finish in milliseconds instead of going through the planner.
Results are short and truthful; failures start with "error:".
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import HRESULT, POINTER, c_float, c_int, c_uint
from ctypes import wintypes

from hallflame.executor import win32

# ---------- volume: Core Audio (IAudioEndpointVolume) via comtypes, media keys as the fallback ----------

_endpoint_cls = None


def _audio_interfaces():
    """Define the two Core Audio COM interfaces we need (comtypes ships with uiautomation; no pycaw)."""
    global _endpoint_cls
    if _endpoint_cls:
        return _endpoint_cls
    from comtypes import COMMETHOD, GUID, IUnknown

    class IAudioEndpointVolume(IUnknown):
        _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
        _methods_ = [
            COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], ctypes.c_void_p)),
            COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], ctypes.c_void_p)),
            COMMETHOD([], HRESULT, "GetChannelCount", (["out"], POINTER(c_uint))),
            COMMETHOD([], HRESULT, "SetMasterVolumeLevel", (["in"], c_float), (["in"], POINTER(GUID))),
            COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], c_float), (["in"], POINTER(GUID))),
            COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out"], POINTER(c_float))),
            COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], POINTER(c_float))),
            COMMETHOD([], HRESULT, "SetChannelVolumeLevel", (["in"], c_uint), (["in"], c_float),
                      (["in"], POINTER(GUID))),
            COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar", (["in"], c_uint), (["in"], c_float),
                      (["in"], POINTER(GUID))),
            COMMETHOD([], HRESULT, "GetChannelVolumeLevel", (["in"], c_uint), (["out"], POINTER(c_float))),
            COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar", (["in"], c_uint), (["out"], POINTER(c_float))),
            COMMETHOD([], HRESULT, "SetMute", (["in"], wintypes.BOOL), (["in"], POINTER(GUID))),
            COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(wintypes.BOOL))),
        ]

    class IMMDevice(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID)), (["in"], wintypes.DWORD),
                               (["in"], ctypes.c_void_p), (["out"], POINTER(POINTER(IUnknown))))]

    class IMMDeviceEnumerator(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [
            COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], c_int), (["in"], wintypes.DWORD),
                      (["out"], POINTER(ctypes.c_void_p))),
            COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], c_int), (["in"], c_int),
                      (["out"], POINTER(POINTER(IMMDevice)))),
        ]

    _endpoint_cls = (IMMDeviceEnumerator, IAudioEndpointVolume)
    return _endpoint_cls


def _endpoint():
    """The default speakers' volume control (fetched each call, ~2 ms: the default device can change)."""
    import comtypes

    try:
        comtypes.CoInitialize()
    except OSError:
        pass  # already initialised in another apartment mode: fine for this object
    enum_cls, vol_cls = _audio_interfaces()
    enum = comtypes.CoCreateInstance(comtypes.GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), enum_cls,
                                     comtypes.CLSCTX_ALL)
    device = enum.GetDefaultAudioEndpoint(0, 1)  # eRender, eMultimedia
    return device.Activate(vol_cls._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(vol_cls)


def _volume_text(vol) -> str:
    pct = round(vol.GetMasterVolumeLevelScalar() * 100)
    return f"volume {pct}%" + (", muted" if vol.GetMute() else "")


def _clamp(n, lo=0, hi=100) -> int:
    return max(lo, min(hi, int(n)))


def volume_get() -> str:
    try:
        return _volume_text(_endpoint())
    except Exception as exc:
        return f"error: couldn't read the volume ({exc})"


def volume_set(percent: int) -> str:
    pct = _clamp(percent)
    try:
        vol = _endpoint()
        vol.SetMasterVolumeLevelScalar(pct / 100, None)
        if pct > 0 and vol.GetMute():
            vol.SetMute(False, None)  # "volume 40" means the user wants to hear it
        return _volume_text(vol)
    except Exception:
        # Volume keys step 2% each: 50 downs reach 0, then go up.
        win32.tap(0xAE, 50)
        win32.tap(0xAF, pct // 2)
        return f"volume about {pct}% (set with the volume keys)"


def _volume_step(delta: int) -> str:
    try:
        vol = _endpoint()
        now = vol.GetMasterVolumeLevelScalar() * 100
        vol.SetMasterVolumeLevelScalar(_clamp(round(now) + delta) / 100, None)
        if delta > 0 and vol.GetMute():
            vol.SetMute(False, None)
        return _volume_text(vol)
    except Exception:
        win32.tap(0xAF if delta > 0 else 0xAE, max(1, abs(delta) // 2))
        return f"pressed volume {'up' if delta > 0 else 'down'} {max(1, abs(delta) // 2)} times (about {abs(delta)}%)"


def volume_up(amount: int = 10) -> str:
    return _volume_step(_clamp(amount or 10, 1, 100))


def volume_down(amount: int = 10) -> str:
    return _volume_step(-_clamp(amount or 10, 1, 100))


def _set_mute(on: bool) -> str:
    try:
        vol = _endpoint()
        vol.SetMute(bool(on), None)
        return ("muted" if on else "unmuted") + f" ({_volume_text(vol)})"
    except Exception:
        win32.tap(0xAD)  # the mute key toggles: we can't know which state it ended in
        return "toggled mute with the mute key"


def volume_mute() -> str:
    return _set_mute(True)


def volume_unmute() -> str:
    return _set_mute(False)


# ---------- media keys (whatever app is playing: Spotify, YouTube in a browser, …) ----------

def _media(vk: int, what: str) -> str:
    win32.tap(vk)
    return f"sent {what} to the media player"


def media_play_pause() -> str:
    return _media(0xB3, "play/pause")


def media_next() -> str:
    return _media(0xB0, "next track")


def media_previous() -> str:
    return _media(0xB1, "previous track")


def media_stop() -> str:
    return _media(0xB2, "stop")


# ---------- Settings pages and folders ----------

SETTINGS_PAGES = {
    "home": "ms-settings:", "settings": "ms-settings:",
    "display": "ms-settings:display", "brightness": "ms-settings:display", "night light": "ms-settings:nightlight",
    "sound": "ms-settings:sound", "volume mixer": "ms-settings:apps-volume",
    "bluetooth": "ms-settings:bluetooth", "devices": "ms-settings:bluetooth", "printers": "ms-settings:printers",
    "mouse": "ms-settings:mousetouchpad", "touchpad": "ms-settings:devices-touchpad",
    "wifi": "ms-settings:network-wifi", "network": "ms-settings:network-status",
    "airplane mode": "ms-settings:network-airplanemode", "vpn": "ms-settings:network-vpn",
    "mobile hotspot": "ms-settings:network-mobilehotspot",
    "notifications": "ms-settings:notifications", "focus": "ms-settings:quiethours",
    "battery": "ms-settings:batterysaver", "power": "ms-settings:powersleep", "storage": "ms-settings:storagesense",
    "windows update": "ms-settings:windowsupdate", "apps": "ms-settings:appsfeatures",
    "default apps": "ms-settings:defaultapps", "startup apps": "ms-settings:startupapps",
    "personalization": "ms-settings:personalization", "background": "ms-settings:personalization-background",
    "colors": "ms-settings:colors", "dark mode": "ms-settings:colors", "themes": "ms-settings:themes",
    "lock screen": "ms-settings:lockscreen", "taskbar": "ms-settings:taskbar",
    "language": "ms-settings:regionlanguage", "keyboard": "ms-settings:typing",
    "date and time": "ms-settings:dateandtime", "accounts": "ms-settings:yourinfo",
    "privacy": "ms-settings:privacy", "microphone": "ms-settings:privacy-microphone",
    "camera": "ms-settings:privacy-webcam", "multitasking": "ms-settings:multitasking",
    "accessibility": "ms-settings:easeofaccess", "about": "ms-settings:about",
}
_PAGE_ALIASES = {"wi-fi": "wifi", "wi fi": "wifi", "wireless": "wifi", "internet": "network", "audio": "sound",
                 "update": "windows update", "updates": "windows update", "time": "date and time",
                 "dark theme": "dark mode", "theme": "themes", "wallpaper": "background", "do not disturb": "focus",
                 "hotspot": "mobile hotspot", "airplane": "airplane mode", "flight mode": "airplane mode",
                 "night mode": "night light", "battery saver": "battery", "sleep": "power", "screen": "display",
                 "startup": "startup apps", "installed apps": "apps", "region": "language", "webcam": "camera",
                 "mic": "microphone", "system": "about", "speakers": "sound"}


def _norm(name: str) -> str:
    s = " ".join(str(name or "").lower().replace("-", " ").replace("_", " ").replace("&", " and ").split())
    s = s.removesuffix(" settings").removesuffix(" page").removeprefix("settings ").strip()
    return _PAGE_ALIASES.get(s, s.replace("wi fi", "wifi"))


def open_settings(page: str = "") -> str:
    key = _norm(page) or "home"
    uri = SETTINGS_PAGES.get(key)
    if uri is None:
        return f"error: no Settings page called '{page}'. Pages: {', '.join(sorted(SETTINGS_PAGES))}"
    try:
        win32.shell_open(uri)
    except OSError as exc:
        return f"error: Windows couldn't open Settings: {exc.strerror or exc}"
    return "opened Settings" + ("" if key in ("home", "settings") else f" at the {key} page")


FOLDERS = {"downloads": "shell:Downloads", "documents": "shell:Personal", "desktop": "shell:Desktop",
           "pictures": "shell:My Pictures", "music": "shell:My Music", "videos": "shell:My Video",
           "home": "shell:UsersFilesFolder", "recycle bin": "shell:RecycleBinFolder",
           "screenshots": "shell:Screenshots", "this pc": "shell:MyComputerFolder"}
_FOLDER_ALIASES = {"download": "downloads", "document": "documents", "my documents": "documents",
                   "photos": "pictures", "picture": "pictures", "video": "videos", "trash": "recycle bin",
                   "bin": "recycle bin", "my computer": "this pc", "computer": "this pc", "user": "home"}


def open_folder(name: str) -> str:
    key = " ".join(str(name or "").lower().removesuffix(" folder").split())
    key = _FOLDER_ALIASES.get(key, key)
    target = FOLDERS.get(key)
    if target is None:
        return f"error: no folder called '{name}'. Folders: {', '.join(FOLDERS)}"
    try:
        win32.shell_open(target)
    except OSError as exc:
        return f"error: Windows couldn't open {key}: {exc.strerror or exc}"
    return f"opened the {key} folder"


# ---------- desktop, lock, sleep ----------

def show_desktop() -> str:
    """Win+D: shows the desktop, or brings the windows back if it's already showing."""
    was_desktop = win32.desktop_in_front()
    win32.press_combo("win+d")
    for _ in range(6):  # ~0.3 s for the shell to switch
        time.sleep(0.05)
        if win32.desktop_in_front() != was_desktop:
            break
    if win32.desktop_in_front():
        return "showing the desktop"
    return "brought the windows back" if was_desktop else "pressed Win+D (show desktop)"


def lock_pc() -> str:
    return "locked the PC" if win32.lock_workstation() else "error: Windows refused to lock the PC"


def sleep_pc() -> str:
    # Slightly delayed, so the reply can be spoken first; SetSuspendState blocks until the PC wakes.
    powrprof = ctypes.WinDLL("powrprof")
    threading.Timer(1.5, lambda: powrprof.SetSuspendState(False, False, False)).start()
    return "putting the PC to sleep"


# ---------- screenshots ----------

class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


_FOLDERID_PICTURES = _GUID(0x33E28130, 0x4E1E, 0x4676, (ctypes.c_ubyte * 8)(0x83, 0x5A, 0x98, 0x39, 0x5C, 0x3B, 0xC3, 0xBB))


def pictures_dir() -> str:
    """The user's Pictures folder (follows OneDrive / moved-folder redirection)."""
    path = ctypes.c_wchar_p()
    shell32 = ctypes.windll.shell32
    if shell32.SHGetKnownFolderPath(ctypes.byref(_FOLDERID_PICTURES), 0, None, ctypes.byref(path)) == 0:
        try:
            return path.value
        finally:
            ctypes.windll.ole32.CoTaskMemFree(path)
    return os.path.join(os.path.expanduser("~"), "Pictures")


def screenshot() -> str:
    """Save the whole screen (every monitor) to Pictures\\Screenshots."""
    from PIL import ImageGrab

    from hallflame.perception.screen import make_dpi_aware

    make_dpi_aware()
    folder = os.path.join(pictures_dir(), "Screenshots")
    try:
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, time.strftime("Screenshot %Y-%m-%d %H%M%S.png"))
        ImageGrab.grab(all_screens=True).save(path, optimize=False, compress_level=1)
    except Exception as exc:
        return f"error: couldn't save a screenshot ({exc})"
    return f"saved a screenshot to {path}"


def screen_snip() -> str:
    try:
        win32.shell_open("ms-screenclip:")
    except OSError as exc:
        return f"error: couldn't open the snipping tool: {exc.strerror or exc}"
    return "opened the snipping tool; the user can now drag to select an area"


# ---------- brightness: WMI (built-in laptop panels; external monitors don't support it) ----------

def _wmi():
    import comtypes
    import comtypes.client

    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    return comtypes.client.CoGetObject("winmgmts:{impersonationLevel=impersonate}!\\\\.\\root\\wmi")


def _brightness_now(svc) -> int | None:
    for obj in svc.ExecQuery("SELECT CurrentBrightness FROM WmiMonitorBrightness"):
        return int(obj.Properties_("CurrentBrightness").Value)
    return None


def brightness_get() -> str:
    try:
        now = _brightness_now(_wmi())
    except Exception:
        now = None
    return f"brightness {now}%" if now is not None else "error: this display's brightness can't be read (external monitor?)"


def brightness_set(percent: int) -> str:
    pct = _clamp(percent)
    try:
        svc = _wmi()
        methods = list(svc.ExecQuery("SELECT * FROM WmiMonitorBrightnessMethods"))
        if not methods:
            return "error: this display doesn't support brightness control (external monitor?)"
        for m in methods:  # SWbem methods need ExecMethod_ (late-bound calls don't reach them)
            args = m.Methods_("WmiSetBrightness").InParameters.SpawnInstance_()
            args.Properties_.Item("Timeout").Value = 1
            args.Properties_.Item("Brightness").Value = pct
            m.ExecMethod_("WmiSetBrightness", args)
        now = _brightness_now(svc)
    except Exception as exc:
        return f"error: couldn't change the brightness ({exc})"
    return f"brightness {now if now is not None else pct}%"


def _brightness_step(delta: int) -> str:
    try:
        now = _brightness_now(_wmi())
    except Exception:
        now = None
    if now is None:
        return "error: this display doesn't support brightness control (external monitor?)"
    return brightness_set(_clamp(now + delta))


def brightness_up(amount: int = 10) -> str:
    return _brightness_step(_clamp(amount or 10, 1, 100))


def brightness_down(amount: int = 10) -> str:
    return _brightness_step(-_clamp(amount or 10, 1, 100))


# ---------- the tool list (voice + planner declarations and dispatch are built from this) ----------

def _t(name: str, description: str, fn, params: dict | None = None, required: list[str] | None = None,
       risky: str = "") -> dict:
    tool = {"name": name, "description": description, "parameters": params or {}, "required": required or [],
            "fn": fn}
    if risky:  # read by safety/gate.py: ask the user first
        tool["risky"] = risky
    return tool


SYSTEM_TOOLS: list[dict] = [
    _t("volume_get", "Read the speaker volume and whether it's muted.", volume_get),
    _t("volume_set", "Set the speaker volume to a percentage (0-100). Unmutes if muted.", volume_set,
       {"percent": "INTEGER"}, ["percent"]),
    _t("volume_up", "Turn the volume up by `amount` percentage points (default 10).", volume_up,
       {"amount": "INTEGER"}),
    _t("volume_down", "Turn the volume down by `amount` percentage points (default 10).", volume_down,
       {"amount": "INTEGER"}),
    _t("volume_mute", "Mute the speakers.", volume_mute),
    _t("volume_unmute", "Unmute the speakers.", volume_unmute),
    _t("media_play_pause", "Play or pause whatever media is playing (Spotify, YouTube, …).", media_play_pause),
    _t("media_next", "Skip to the next song/track.", media_next),
    _t("media_previous", "Go back to the previous song/track.", media_previous),
    _t("media_stop", "Stop media playback.", media_stop),
    _t("open_settings", "Open a Windows Settings page: " + ", ".join(sorted(SETTINGS_PAGES))
       + ". Use this for Wi-Fi/Bluetooth/airplane mode requests too (the user toggles it there).",
       open_settings, {"page": "STRING"}, ["page"]),
    _t("open_folder", "Open a standard folder in File Explorer: " + ", ".join(FOLDERS) + ".", open_folder,
       {"name": "STRING"}, ["name"]),
    _t("show_desktop", "Show the desktop (Win+D); again brings the windows back.", show_desktop),
    _t("lock_pc", "Lock the PC (the user must sign in again).", lock_pc, risky="lock the PC"),
    _t("sleep_pc", "Put the PC to sleep.", sleep_pc, risky="put the PC to sleep"),
    _t("screenshot", "Save a screenshot of the whole screen to Pictures\\Screenshots.", screenshot),
    _t("screen_snip", "Open the snipping tool so the user can capture part of the screen.", screen_snip),
    _t("brightness_get", "Read the laptop screen brightness.", brightness_get),
    _t("brightness_set", "Set the laptop screen brightness (0-100).", brightness_set,
       {"percent": "INTEGER"}, ["percent"]),
    _t("brightness_up", "Raise the laptop screen brightness by `amount` points (default 10).", brightness_up,
       {"amount": "INTEGER"}),
    _t("brightness_down", "Lower the laptop screen brightness by `amount` points (default 10).", brightness_down,
       {"amount": "INTEGER"}),
]
BY_NAME = {t["name"]: t for t in SYSTEM_TOOLS}
RISKY = {"lock_pc", "sleep_pc"}  # need the user's go-ahead (they end the session / lock the user out)
