"""Conservative checks for incomplete code in a worker's original answer."""
import re


_QUOTE = re.compile(r" {0,3}> ?")
# Markdown list padding is one to four spaces. With five or more, only
# the first belongs to the marker. The rest can start indented literal code.
_ITEM = re.compile(r" {0,3}(?:[-+*]|[0-9]{1,9}[.)])(?: {1,4}(?! )| |$)")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_CUT_SIGNATURE = re.compile(r"^[ \t]+[A-Za-z_][^(){};,]*,[^(){};]+\)\s*\{")


def _content_start(line, containers, in_fence):
    """Track list continuation widths and quote markers (None), outermost first."""
    pos = 0
    for index, width in enumerate(containers):
        if width is None:
            quote = _QUOTE.match(line, pos)
            if quote:
                pos = quote.end()
                continue
        elif line.startswith(" " * width, pos):
            pos += width
            continue
        if in_fence:
            return None  # A marker outside this container cannot close its fence.
        del containers[index:]
        break

    # Inside a fence, any additional list/quote markers are literal code.
    while not in_fence:
        quote = _QUOTE.match(line, pos)
        if quote:
            containers.append(None)
            pos = quote.end()
            continue
        item = _ITEM.match(line, pos)
        if not item:
            break
        width = item.end() - pos
        if item.end() == len(line):
            # An empty item's padding is one space, regardless of trailing whitespace.
            width = len(item[0].rstrip(" ")) + 1
        containers.append(width)
        pos = item.end()
    return pos


def looks_truncated(text):
    """Flag an open fence or a C-family signature starting mid-parameter.

    This is a content heuristic. Only a provider can confirm a token-limit stop.
    """
    if not isinstance(text, str):
        return False
    containers = []
    fence = None
    first = False
    for raw in text.splitlines():
        line = raw.expandtabs(4)
        if not line.strip(" "):
            first = False
            continue
        pos = _content_start(line, containers, fence is not None)
        if pos is None:
            first = False
            continue
        marker = _FENCE.match(line, pos)
        if fence is None:
            if marker and not (marker[1][0] == "`" and "`" in marker[2]):
                fence = marker[1]
                first = True
        elif marker and marker[1].startswith(fence) and not marker[2].strip(" "):
            fence = None
        elif first:
            # Indentation alone is valid. Look for a comma and a dangling ')'.
            if _CUT_SIGNATURE.match(line[pos:]):
                return True
            first = False
    return fence is not None
