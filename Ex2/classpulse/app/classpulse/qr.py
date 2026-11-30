"""QR code generator written for ClassPulse (standard library only).

The check-in QR is drawn from this module, so the main feature never depends on an outside website.
Scope: byte mode, error-correction level M, versions 1-10 (up to 213 bytes - plenty for a link).
It follows the public QR Code standard (ISO/IEC 18004):
  text -> bits -> data codewords -> Reed-Solomon error correction -> module matrix -> best mask.
"QR Code" is a registered trademark of DENSO WAVE INCORPORATED.
"""
from .errors import AppError

# For level M, per version: (error-correction codewords per block, [(number of blocks, data codewords per block), ...])
_BLOCKS = {
    1: (10, [(1, 16)]),
    2: (16, [(1, 28)]),
    3: (26, [(1, 44)]),
    4: (18, [(2, 32)]),
    5: (24, [(2, 43)]),
    6: (16, [(4, 27)]),
    7: (18, [(4, 31)]),
    8: (22, [(2, 38), (2, 39)]),
    9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]),
}
# Centre coordinates of the small alignment squares (versions 2+).
_ALIGNMENT = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}

# ---------- arithmetic in the Galois field GF(256), used by Reed-Solomon ----------
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _multiply(a, b):
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _error_correction(data, count):
    """Reed-Solomon: the remainder of data(x) * x^count divided by the generator polynomial."""
    generator = [1]  # (x - a^0)(x - a^1)...(x - a^(count-1)), highest power first
    for i in range(count):
        longer = generator + [0]
        for j in range(len(generator)):
            longer[j + 1] ^= _multiply(generator[j], _EXP[i])
        generator = longer
    remainder = [0] * count
    for byte in data:
        factor = byte ^ remainder[0]
        remainder = remainder[1:] + [0]
        for j in range(count):
            remainder[j] ^= _multiply(generator[j + 1], factor)
    return remainder


# ---------- step 1: text -> codewords ----------
def _capacity(version):
    return sum(blocks * size for blocks, size in _BLOCKS[version][1])


def _choose_version(length):
    for version in sorted(_BLOCKS):
        count_bits = 8 if version < 10 else 16
        if (4 + count_bits + 8 * length + 7) // 8 <= _capacity(version):
            return version
    raise AppError("הטקסט ל-QR ארוך מדי")


def _codewords(data, version):
    bits = [0, 1, 0, 0]  # mode indicator: bytes
    count_bits = 8 if version < 10 else 16
    bits += [(len(data) >> i) & 1 for i in range(count_bits - 1, -1, -1)]
    for byte in data:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    capacity = _capacity(version) * 8
    bits += [0] * min(4, capacity - len(bits))  # terminator
    bits += [0] * (-len(bits) % 8)  # fill the last byte
    words = [int("".join(map(str, bits[i : i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = [0xEC, 0x11]
    while len(words) < capacity // 8:
        words.append(pad[0])
        pad.reverse()

    # split into blocks, add error correction to each, then interleave
    ec_count, groups = _BLOCKS[version]
    blocks, start = [], 0
    for number, size in groups:
        for _ in range(number):
            blocks.append(words[start : start + size])
            start += size
    ec_blocks = [_error_correction(block, ec_count) for block in blocks]
    result = []
    for i in range(max(len(b) for b in blocks)):
        result += [b[i] for b in blocks if i < len(b)]
    for i in range(ec_count):
        result += [b[i] for b in ec_blocks]
    return result


# ---------- step 2: codewords -> matrix ----------
def _bch(value, bits, polynomial):
    """Remainder used to protect the format and version information."""
    remainder = value << bits
    top = polynomial.bit_length() - 1
    for shift in range(remainder.bit_length() - 1, top - 1, -1):
        if remainder >> shift & 1:
            remainder ^= polynomial << (shift - top)
    return remainder


class _Matrix:
    def __init__(self, version):
        self.version = version
        self.size = 17 + 4 * version
        self.dark = [[False] * self.size for _ in range(self.size)]
        self.fixed = [[False] * self.size for _ in range(self.size)]  # function patterns: not data, not masked
        self._function_patterns()

    def _set(self, x, y, dark):
        self.dark[y][x] = bool(dark)
        self.fixed[y][x] = True

    def _function_patterns(self):
        size = self.size
        for i in range(size):  # timing lines
            self._set(6, i, i % 2 == 0)
            self._set(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):  # the three big corner squares + white border
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < size and 0 <= y < size:
                        distance = max(abs(dx), abs(dy))
                        self._set(x, y, distance not in (2, 4))
        centres = _ALIGNMENT[self.version]
        for cy in centres:  # small alignment squares, except where a corner square already is
            for cx in centres:
                if (cx, cy) in ((6, 6), (6, centres[-1]), (centres[-1], 6)):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self._set(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)
        self.write_format(0)  # reserves the cells; the real value is written once the mask is chosen
        if self.version >= 7:
            bits = self.version << 12 | _bch(self.version, 12, 0x1F25)
            for i in range(18):
                a, b = size - 11 + i % 3, i // 3
                self._set(a, b, bits >> i & 1)
                self._set(b, a, bits >> i & 1)

    def write_format(self, mask):
        """Error-correction level (M = 0) and mask number, stored twice around the corner squares."""
        data = 0 << 3 | mask
        bits = (data << 10 | _bch(data, 10, 0x537)) ^ 0x5412
        bit = lambda i: bits >> i & 1
        size = self.size
        for i in range(6):
            self._set(8, i, bit(i))
        self._set(8, 7, bit(6))
        self._set(8, 8, bit(7))
        self._set(7, 8, bit(8))
        for i in range(9, 15):
            self._set(14 - i, 8, bit(i))
        for i in range(8):
            self._set(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self._set(8, size - 15 + i, bit(i))
        self._set(8, size - 8, True)  # the "dark module"

    def place(self, codewords):
        """Writes the data bits in the standard zigzag, two columns at a time, from the bottom right."""
        bits = [(word >> i) & 1 for word in codewords for i in range(7, -1, -1)]
        index = 0
        right = self.size - 1
        while right >= 1:
            if right == 6:  # the vertical timing line is skipped
                right = 5
            upward = ((right + 1) & 2) == 0
            for step in range(self.size):
                y = self.size - 1 - step if upward else step
                for x in (right, right - 1):
                    if not self.fixed[y][x]:
                        self.dark[y][x] = index < len(bits) and bits[index] == 1
                        index += 1
            right -= 2

    def apply_mask(self, mask):
        """Flips data cells in a regular pattern (doing it twice undoes it)."""
        rule = _MASKS[mask]
        for y in range(self.size):
            for x in range(self.size):
                if not self.fixed[y][x] and rule(x, y):
                    self.dark[y][x] = not self.dark[y][x]

    def penalty(self):
        """The standard's score for how hard a pattern is to scan. Lower is better."""
        size, dark = self.size, self.dark
        lines = dark + [[dark[y][x] for y in range(size)] for x in range(size)]  # all rows, then all columns
        score = 0
        finder = [True, False, True, True, True, False, True]
        for line in lines:
            run = 1
            for i in range(1, size + 1):  # rule 1: five or more cells of one colour in a row
                if i < size and line[i] == line[i - 1]:
                    run += 1
                else:
                    if run >= 5:
                        score += run - 2
                    run = 1
            padded = [False] * 4 + line + [False] * 4  # outside the symbol counts as light
            for i in range(size - 6):  # rule 3: something that looks like a corner square
                if line[i : i + 7] == finder and (not any(padded[i : i + 4]) or not any(padded[i + 11 : i + 15])):
                    score += 40
        for y in range(size - 1):  # rule 2: 2x2 blocks of one colour
            for x in range(size - 1):
                if dark[y][x] == dark[y][x + 1] == dark[y + 1][x] == dark[y + 1][x + 1]:
                    score += 3
        share = sum(map(sum, dark)) * 100 / (size * size)  # rule 4: far from half dark, half light
        return score + int(abs(share - 50) // 5) * 10


_MASKS = [
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
]


def qr_matrix(text, mask=None):
    """Returns the QR code of `text` as a list of strings of '1' (dark) and '0' (light).

    `mask` (0-7) forces one mask pattern; by default the easiest one to scan is chosen.
    """
    data = str(text or "").encode("utf-8")
    if not data:
        raise AppError("הטקסט ל-QR ריק")
    version = _choose_version(len(data))
    matrix = _Matrix(version)
    matrix.place(_codewords(data, version))
    if mask is None:
        scores = []
        for candidate in range(8):  # try all eight masks and keep the easiest one to scan
            matrix.apply_mask(candidate)
            matrix.write_format(candidate)
            scores.append(matrix.penalty())
            matrix.apply_mask(candidate)  # undo
        mask = scores.index(min(scores))
    matrix.apply_mask(mask)
    matrix.write_format(mask)
    return ["".join("1" if cell else "0" for cell in row) for row in matrix.dark]
