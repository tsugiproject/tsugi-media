"""macOS process naming for the unbundled desktop launch."""

from __future__ import annotations

import ctypes
import ctypes.util
import sys

APP_NAME = "Tsugi Media"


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
