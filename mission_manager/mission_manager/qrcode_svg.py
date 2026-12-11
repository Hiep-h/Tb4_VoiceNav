"""A small QR code encoder (byte mode, error correction M, versions 1-6) -> SVG.

The web page must show each order's QR code on a phone in the lab's LAN, possibly
without Internet: no JavaScript library from a CDN and no extra pip package, so the
server draws it. Up to 106 bytes ("TB4:<delivery_id>:<pin>" is ~40).

    svg = qrcode_svg.svg('TB4:order-x-001:4829', scale=6)
"""

# ECC level M: version -> (error correction codewords per block, [(blocks, data codewords)])
_BLOCKS = {
    1: (10, [(1, 16)]),
    2: (16, [(1, 28)]),
    3: (26, [(1, 44)]),
    4: (18, [(2, 32)]),
    5: (24, [(2, 43)]),
    6: (16, [(4, 27)]),
}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34]}
_ECL_M = 0b00

# GF(256) with the QR polynomial x^8 + x^4 + x^3 + x^2 + 1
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


def _gmul(a, b):
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(n):
    g = [1]
    for i in range(n):
        nxt = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            nxt[j] ^= c
            nxt[j + 1] ^= _gmul(c, _EXP[i])
        g = nxt
    return g


def _rs_remainder(data, n):
    gen = _rs_generator(n)
    rem = list(data) + [0] * n
    for i in range(len(data)):
        coef = rem[i]
        if coef:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gmul(gen[j], coef)
    return rem[len(data):]


def _version_for(nbytes):
    for v, (_, groups) in _BLOCKS.items():
        capacity = sum(b * d for b, d in groups)
        # mode (4 bits) + length (8 bits) + data
        if 4 + 8 + 8 * nbytes <= 8 * capacity:
            return v
    raise ValueError(f'QR: tối đa 106 byte, chuỗi dài {nbytes} byte')


def _codewords(data, version):
    ec_len, groups = _BLOCKS[version]
    capacity = sum(b * d for b, d in groups)
    bits = [0, 1, 0, 0]                                   # byte mode
    bits += [(len(data) >> i) & 1 for i in range(7, -1, -1)]
    for byte in data:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, 8 * capacity - len(bits))        # terminator
    bits += [0] * (-len(bits) % 8)
    words = [int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    while len(words) < capacity:
        words.append(pad[(len(words) - len(bits) // 8) % 2])
    blocks, pos = [], 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(words[pos:pos + size])
            pos += size
    ecs = [_rs_remainder(b, ec_len) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):          # interleave data, then ec
        out += [b[i] for b in blocks if i < len(b)]
    for i in range(ec_len):
        out += [e[i] for e in ecs]
    return out


def _format_bits(mask):
    data = (_ECL_M << 3) | mask
    rem = data << 10
    for i in range(14, 9, -1):
        if rem & (1 << i):
            rem ^= 0x537 << (i - 10)
    return ((data << 10) | rem) ^ 0x5412


_MASKS = [
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
]


def _base(version):
    n = 17 + 4 * version
    m = [[None] * n for _ in range(n)]

    def finder(r0, c0):
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = r0 + r, c0 + c
                if 0 <= rr < n and 0 <= cc < n:
                    on = (0 <= r <= 6 and c in (0, 6)) or (0 <= c <= 6 and r in (0, 6)) or \
                        (2 <= r <= 4 and 2 <= c <= 4)
                    m[rr][cc] = on
    finder(0, 0)
    finder(0, n - 7)
    finder(n - 7, 0)
    for i in range(8, n - 8):                             # timing
        m[6][i] = m[i][6] = i % 2 == 0
    pos = _ALIGN[version]
    for r in pos:
        for c in pos:
            if m[r][c] is not None:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    m[r + dr][c + dc] = max(abs(dr), abs(dc)) != 1
    m[n - 8][8] = True                                    # dark module
    for i in range(9):                                    # reserve format areas
        if m[8][i] is None:
            m[8][i] = False
        if m[i][8] is None:
            m[i][8] = False
    for i in range(8):
        if m[8][n - 1 - i] is None:
            m[8][n - 1 - i] = False
        if m[n - 1 - i][8] is None:
            m[n - 1 - i][8] = False
    return m


def _place(base, words):
    n = len(base)
    m = [row[:] for row in base]
    free = [[base[r][c] is None for c in range(n)] for r in range(n)]
    bits = [(w >> i) & 1 for w in words for i in range(7, -1, -1)]
    k, col, up = 0, n - 1, True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(n - 1, -1, -1) if up else range(n)
        for r in rows:
            for c in (col, col - 1):
                if free[r][c]:
                    m[r][c] = bool(bits[k]) if k < len(bits) else False
                    k += 1
        up = not up
        col -= 2
    return m, free


def _apply(m, free, mask):
    n = len(m)
    out = [row[:] for row in m]
    for r in range(n):
        for c in range(n):
            if free[r][c] and _MASKS[mask](r, c):
                out[r][c] = not out[r][c]
    f = _format_bits(mask)

    def bit(i):
        return bool((f >> i) & 1)
    for i in range(6):                                    # around the top-left finder
        out[i][8] = bit(i)
    out[7][8] = bit(6)
    out[8][8] = bit(7)
    out[8][7] = bit(8)
    for i in range(9, 15):
        out[8][14 - i] = bit(i)
    for i in range(8):                                    # top-right and bottom-left
        out[8][n - 1 - i] = bit(i)
    for i in range(8, 15):
        out[n - 15 + i][8] = bit(i)
    return out


def _penalty(m):
    n = len(m)
    score = 0
    for lines in (m, [list(col) for col in zip(*m)]):
        for line in lines:
            run, prev = 0, None
            for v in line:
                run = run + 1 if v == prev else 1
                prev = v
                if run == 5:
                    score += 3
                elif run > 5:
                    score += 1
            s = ''.join('1' if v else '0' for v in line)
            score += 40 * (s.count('10111010000') + s.count('00001011101'))
    for r in range(n - 1):
        for c in range(n - 1):
            if m[r][c] == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1]:
                score += 3
    dark = sum(v for row in m for v in row)
    score += 10 * (abs(dark * 20 - n * n * 10) // (n * n))
    return score


def matrix(text):
    """Modules (True = dark) of the QR code for text (UTF-8)."""
    data = text.encode('utf-8')
    version = _version_for(len(data))
    placed, free = _place(_base(version), _codewords(data, version))
    best = min(range(8), key=lambda k: _penalty(_apply(placed, free, k)))
    return _apply(placed, free, best)


def svg(text, scale=6, border=4):
    """SVG of the QR code, black on white, quiet zone of border modules."""
    m = matrix(text)
    n = len(m) + 2 * border
    rects = ''.join(f'M{c + border},{r + border}h1v1h-1z'
                    for r, row in enumerate(m) for c, v in enumerate(row) if v)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" '
            f'width="{n * scale}" height="{n * scale}" shape-rendering="crispEdges">'
            f'<rect width="{n}" height="{n}" fill="#fff"/>'
            f'<path d="{rects}" fill="#000"/></svg>')
