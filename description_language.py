"""Recognize English prose locally, independently of the recording language."""
import ctypes as c
from functools import lru_cache
import re
import sys


class _Range(c.Structure):
    _fields_ = [("location", c.c_long), ("length", c.c_long)]


@lru_cache(maxsize=1)
def _foundation():
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr = c.c_void_p
    cf.CFStringCreateWithCString.argtypes = [ptr, c.c_char_p, c.c_uint32]
    cf.CFStringCreateWithCString.restype = ptr
    cf.CFStringTokenizerCopyBestStringLanguage.argtypes = [ptr, _Range]
    cf.CFStringTokenizerCopyBestStringLanguage.restype = ptr
    cf.CFStringGetCString.argtypes = [ptr, c.c_char_p, c.c_long, c.c_uint32]
    cf.CFStringGetCString.restype = c.c_bool
    cf.CFRelease.argtypes = [ptr]
    cf.CFRelease.restype = None
    return cf


def english(value):
    if not value or "\0" in value or not re.search("[a-zA-Z]", value):
        return False
    if sys.platform != "darwin":
        # Standalone terminal installs without CoreFoundation.
        return bool(re.search(r"\b(the|and|with|their|from|into|his|her|they|she|who|when|"
                              r"through|must|find|about|home|read by|longer|this)\b", value, re.I))
    cf = _foundation()
    utf8 = 0x08000100
    string = cf.CFStringCreateWithCString(None, value.encode(), utf8)
    if not string:
        return False
    try:
        span = _Range(0, len(value.encode("utf-16-le")) // 2)
        language = cf.CFStringTokenizerCopyBestStringLanguage(string, span)
    finally:
        cf.CFRelease(string)
    if not language:
        return False
    try:
        code = c.create_string_buffer(32)
        return cf.CFStringGetCString(language, code, len(code), utf8) and code.value == b"en"
    finally:
        cf.CFRelease(language)
