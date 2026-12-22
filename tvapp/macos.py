"""macOS process naming for the unbundled desktop launch."""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

APP_NAME = "Tsugi Media"
APP_BUNDLE_ID = "org.tsugi.media"
LAUNCH_GUARD = "TSUGI_MEDIA_LAUNCHED"


def python_app_stub() -> Path | None:
    """The Python.app Mach-O stub for this interpreter, if it has one."""
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    candidates = [
        Path(sys.base_prefix) / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python",
        Path("/Library/Frameworks/Python.framework/Versions")
        / version
        / "Resources"
        / "Python.app"
        / "Contents"
        / "MacOS"
        / "Python",
        Path("/opt/homebrew/Frameworks/Python.framework/Versions")
        / version
        / "Resources"
        / "Python.app"
        / "Contents"
        / "MacOS"
        / "Python",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def launcher_app_dir(home: Path | None = None) -> Path:
    root = home if home is not None else Path.home() / ".tsugi-media"
    return root / f"{APP_NAME}.app"


def macos_bundle_path() -> str | None:
    """Path of NSBundle.mainBundle, used to see whether the launcher is active."""
    if sys.platform != "darwin":
        return None
    try:
        libobjc = ctypes.util.find_library("objc")
        libfoundation = ctypes.util.find_library("Foundation")
        if not libobjc or not libfoundation:
            return None
        objc = ctypes.cdll.LoadLibrary(libobjc)
        ctypes.cdll.LoadLibrary(libfoundation)
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]

        def send(receiver, selector, *args, argtypes=()):
            fn = ctypes.cast(
                objc.objc_msgSend,
                ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, *argtypes),
            )
            return fn(receiver, objc.sel_registerName(selector), *args)

        bundle = send(objc.objc_getClass(b"NSBundle"), b"mainBundle")
        if not bundle:
            return None
        path = send(bundle, b"bundlePath")
        if not path:
            return None
        utf8 = send(path, b"UTF8String")
        if not utf8:
            return None
        return ctypes.cast(utf8, ctypes.c_char_p).value.decode("utf-8")
    except Exception:
        return None


def running_in_tsugi_bundle() -> bool:
    if os.environ.get(LAUNCH_GUARD) == "1":
        return True
    path = macos_bundle_path() or ""
    return path.endswith(f"{APP_NAME}.app") or f"{APP_NAME}.app/" in path


def ensure_macos_launcher(home: Path | None = None) -> Path | None:
    """Create a thin Tsugi Media.app that owns the Dock name and icon."""
    if sys.platform != "darwin":
        return None
    stub = python_app_stub()
    if stub is None:
        return None
    app = launcher_app_dir(home)
    macos_dir = app / "Contents" / "MacOS"
    resources = app / "Contents" / "Resources"
    executable = macos_dir / APP_NAME
    plist = app / "Contents" / "Info.plist"
    icon_src = Path(__file__).resolve().parent / "icons" / "tsugi-media.icns"
    try:
        macos_dir.mkdir(parents=True, exist_ok=True)
        resources.mkdir(parents=True, exist_ok=True)
        if not executable.is_file() or executable.stat().st_mtime < stub.stat().st_mtime:
            shutil.copy2(stub, executable)
            executable.chmod(0o755)
        if icon_src.is_file():
            shutil.copy2(icon_src, resources / "tsugi-media.icns")
        plist.write_text(
            "\n".join(
                [
                    '<?xml version="1.0" encoding="UTF-8"?>',
                    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                    '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
                    '<plist version="1.0">',
                    "<dict>",
                    "  <key>CFBundleName</key>",
                    f"  <string>{APP_NAME}</string>",
                    "  <key>CFBundleDisplayName</key>",
                    f"  <string>{APP_NAME}</string>",
                    "  <key>CFBundleIdentifier</key>",
                    f"  <string>{APP_BUNDLE_ID}</string>",
                    "  <key>CFBundleExecutable</key>",
                    f"  <string>{APP_NAME}</string>",
                    "  <key>CFBundleIconFile</key>",
                    "  <string>tsugi-media.icns</string>",
                    "  <key>CFBundlePackageType</key>",
                    "  <string>APPL</string>",
                    "  <key>CFBundleVersion</key>",
                    "  <string>1.0</string>",
                    "  <key>NSHighResolutionCapable</key>",
                    "  <true/>",
                    "</dict>",
                    "</plist>",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        subprocess.run(
            ["codesign", "--force", "-s", "-", str(executable)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["codesign", "--force", "--deep", "-s", "-", str(app)],
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return executable if executable.is_file() else None


def relaunch_macos_launcher() -> None:
    """Restart inside Tsugi Media.app so the Dock tooltip is not Python.

    A window started with python belongs to Python.app. The menu bar can be
    renamed in process, but the Dock reads the bundle that owns the Mach-O.
    """
    if sys.platform != "darwin" or getattr(sys, "frozen", False):
        return
    if running_in_tsugi_bundle():
        return
    executable = ensure_macos_launcher()
    if executable is None:
        return
    os.environ[LAUNCH_GUARD] = "1"
    os.environ["__PYVENV_LAUNCHER__"] = sys.executable
    os.execv(str(executable), [str(executable), *sys.argv])


def name_macos_application(name: str = APP_NAME) -> bool:
    """Show this name in the macOS application menu instead of Python.

    A window started with python belongs to Python.app, so the menu bar
    reads Python unless CFBundleName is changed before QApplication starts.
    """
    if sys.platform != "darwin":
        return False
    try:
        libobjc = ctypes.util.find_library("objc")
        libfoundation = ctypes.util.find_library("Foundation")
        if not libobjc or not libfoundation:
            return False
        objc = ctypes.cdll.LoadLibrary(libobjc)
        ctypes.cdll.LoadLibrary(libfoundation)
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        objc.object_getClassName.restype = ctypes.c_char_p
        objc.object_getClassName.argtypes = [ctypes.c_void_p]

        def send(receiver, selector, *args, argtypes=()):
            fn = ctypes.cast(
                objc.objc_msgSend,
                ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, *argtypes),
            )
            return fn(receiver, objc.sel_registerName(selector), *args)

        def to_nsstring(text: str):
            encoded = text.encode("utf-8")
            return send(
                objc.objc_getClass(b"NSString"),
                b"stringWithUTF8String:",
                encoded,
                argtypes=(ctypes.c_char_p,),
            )

        bundle = send(objc.objc_getClass(b"NSBundle"), b"mainBundle")
        if not bundle:
            return False
        info = send(bundle, b"localizedInfoDictionary") or send(bundle, b"infoDictionary")
        if not info:
            return False
        class_name = objc.object_getClassName(info) or b""
        if class_name not in (b"__NSDictionaryM", b"NSMutableDictionary"):
            return False
        value = to_nsstring(name)
        if not value:
            return False
        for key_name in ("CFBundleName", "CFBundleDisplayName"):
            key = to_nsstring(key_name)
            if not key:
                return False
            send(info, b"setObject:forKey:", value, key, argtypes=(ctypes.c_void_p, ctypes.c_void_p))
        return True
    except Exception:
        return False


def set_macos_dock_icon(path: str) -> bool:
    """Show this image in the Dock when the window is launched with Python."""
    if sys.platform != "darwin":
        return False
    try:
        libobjc = ctypes.util.find_library("objc")
        libfoundation = ctypes.util.find_library("Foundation")
        libappkit = ctypes.util.find_library("AppKit")
        if not libobjc or not libfoundation or not libappkit:
            return False
        objc = ctypes.cdll.LoadLibrary(libobjc)
        ctypes.cdll.LoadLibrary(libfoundation)
        ctypes.cdll.LoadLibrary(libappkit)
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]

        def send(receiver, selector, *args, argtypes=()):
            fn = ctypes.cast(
                objc.objc_msgSend,
                ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, *argtypes),
            )
            return fn(receiver, objc.sel_registerName(selector), *args)

        def to_nsstring(text: str):
            encoded = text.encode("utf-8")
            return send(
                objc.objc_getClass(b"NSString"),
                b"stringWithUTF8String:",
                encoded,
                argtypes=(ctypes.c_char_p,),
            )

        app = send(objc.objc_getClass(b"NSApplication"), b"sharedApplication")
        if not app:
            return False
        image = send(objc.objc_getClass(b"NSImage"), b"alloc")
        file_name = to_nsstring(path)
        if not image or not file_name:
            return False
        image = send(image, b"initWithContentsOfFile:", file_name, argtypes=(ctypes.c_void_p,))
        if not image:
            return False
        send(app, b"setApplicationIconImage:", image, argtypes=(ctypes.c_void_p,))
        return True
    except Exception:
        return False


def macos_bundle_name() -> str | None:
    """Current CFBundleName, used to check the menu-bar rename."""
    if sys.platform != "darwin":
        return None
    try:
        libobjc = ctypes.util.find_library("objc")
        libfoundation = ctypes.util.find_library("Foundation")
        if not libobjc or not libfoundation:
            return None
        objc = ctypes.cdll.LoadLibrary(libobjc)
        ctypes.cdll.LoadLibrary(libfoundation)
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]

        def send(receiver, selector, *args, argtypes=()):
            fn = ctypes.cast(
                objc.objc_msgSend,
                ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, *argtypes),
            )
            return fn(receiver, objc.sel_registerName(selector), *args)

        bundle = send(objc.objc_getClass(b"NSBundle"), b"mainBundle")
        if not bundle:
            return None
        key = send(
            objc.objc_getClass(b"NSString"),
            b"stringWithUTF8String:",
            b"CFBundleName",
            argtypes=(ctypes.c_char_p,),
        )
        value = send(bundle, b"objectForInfoDictionaryKey:", key, argtypes=(ctypes.c_void_p,))
        if not value:
            return None
        utf8 = send(value, b"UTF8String")
        if not utf8:
            return None
        return ctypes.cast(utf8, ctypes.c_char_p).value.decode("utf-8")
    except Exception:
        return None
