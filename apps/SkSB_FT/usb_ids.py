"""USB vendor/product ids as a step table or a devices file writes them.

    '1027:24577'      decimal
    '0403:6001'       hex, because 0403 does not read as a decimal number
    '0x0403:0x6001'   hex, explicitly
    ':24577'          any vendor
    '1027:'           any product
    ':'               any device

The base is chosen for the pair, not for each half: '0403:6001' has to mean
0x0403/0x6001, or the station looks for a device that does not exist.
"""


def is_pair(text) -> bool:
    """True for '<vid>:<pid>' - exactly one colon. A VISA resource is not one."""
    return (text or "").strip().count(":") == 1


def parse(text):
    """(vid, pid) from '<vid>:<pid>', with None for an empty half."""
    text = (text or "").strip()
    if not is_pair(text):
        raise ValueError(f"'{text}' is not a <vid>:<pid> pair")
    vid_text, _, pid_text = text.partition(":")
    return parse_pair(vid_text.strip(), pid_text.strip())


def parse_pair(vid_text, pid_text):
    """(vid, pid) from the two halves, with None for an empty one."""
    if not vid_text and not pid_text:
        return None, None
    if not vid_text:
        return None, _number(pid_text)
    if not pid_text:
        return _number(vid_text), None
    for base in (0, 16):
        try:
            return int(vid_text, base), int(pid_text, base)
        except ValueError:
            continue
    raise ValueError(f"'{vid_text}:{pid_text}' is not a pair of numbers")


def _number(text):
    for base in (0, 16):
        try:
            return int(text, base)
        except ValueError:
            continue
    raise ValueError(f"'{text}' is not a number")
