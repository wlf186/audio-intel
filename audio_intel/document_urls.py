"""Visible web addresses in document source and lossless spoken equivalents."""
import re

_ADDRESS = re.compile(
    r"(?<![\w@./-])(?:https?://|www\.|(?:[a-z0-9-]+\.)+(?:com|org|net|edu|gov|io|co\.uk|com\.cn)\b)"
    r"[a-z0-9./:?&=%_+#~@!$*'()-]*", re.I | re.ASCII)
_WRAP = re.compile(r"(?i)\bh\s*t\s*t\s*p\s*s?\s*:\s*/\s*/(?=[a-z0-9])")
_SYMBOLS = dict(zip(":/?.=&_-#%+~@!$*'()", (
    "colon", "slash", "question mark", "dot", "equals", "ampersand", "underscore", "hyphen",
    "hash", "percent", "plus", "tilde", "at", "exclamation mark", "dollar", "asterisk",
    "apostrophe", "left parenthesis", "right parenthesis")))
_ALPHABET = "alfa bravo charlie delta echo foxtrot golf hotel india juliett kilo lima mike november oscar papa quebec romeo sierra tango uniform victor whiskey x-ray yankee zulu".split()
_DIGITS = "zero one two three four five six seven eight nine".split()


def addresses(text: str, *, pdf: bool = False):
    omitted = set()
    if pdf:
        for match in _WRAP.finditer(text):
            if '\n' in match.group():
                omitted.update(i for i in range(*match.span()) if text[i].isspace())
        for match in re.finditer(r"(?im)(?:https?://|www\.)[^\s<>]*[/=?&#]([ \t]*\n[ \t]*)(?=[a-z0-9_%~-])", text):
            omitted.update(range(*match.span(1)))
    offsets = [i for i in range(len(text)) if i not in omitted] if omitted else range(len(text))
    value = ''.join(text[i] for i in offsets) if omitted else text
    for match in _ADDRESS.finditer(value):
        address = match.group().rstrip(".,;:!?'")
        while address.endswith(')') and address.count(')') > address.count('('):
            address = address[:-1]
        if address:
            yield offsets[match.start()], offsets[match.start()+len(address)-1]+1, address


def spoken_urls(text: str) -> str:
    parts = []
    cursor = 0
    for start, end, address in addresses(text):
        parts.append(text[cursor:start])
        letters = []
        opaque = False
        for char in address:
            if char == '=':
                opaque = True
            if char in _SYMBOLS:
                word = _SYMBOLS[char]
            elif char in '0123456789':
                word = _DIGITS[int(char)]
            else:
                word = _ALPHABET[ord(char.lower())-97] if opaque and char.isascii() and char.isalpha() else char.lower()
                if char.isupper():
                    word = 'capital ' + word
            letters.append(word)
        parts.append(' '.join(letters))
        cursor = end
    return ''.join(parts) + text[cursor:]
