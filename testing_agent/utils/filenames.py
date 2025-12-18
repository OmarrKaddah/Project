import re


_WINDOWS_BAD_CHARS = re.compile(r'[<>:"/\\\\|?*\\x00-\\x1F]+')
_WHITESPACE = re.compile(r"\\s+")
_DUPES = re.compile(r"_+")


def safe_filename(value: object, *, max_len: int = 60) -> str:
    s = str(value) if value is not None else ""
    s = s.strip()
    s = _WINDOWS_BAD_CHARS.sub("_", s)
    s = _WHITESPACE.sub("_", s)
    s = _DUPES.sub("_", s).strip("._ ")
    if not s:
        s = "item"
    if max_len and len(s) > max_len:
        s = s[:max_len].rstrip("._ ")
        if not s:
            s = "item"
    return s

