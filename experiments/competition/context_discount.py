"""Controlled discounted-count alternative to the first-stage byte model.

Everything except symbol weights matches context.process: observed count c is
assigned weight 2*c-1; escape weight is the number of distinct eligible symbols.
The frame has exactly the same length as the baseline context frame.
"""
from .context import Encoder, Decoder
from .vendor.entropy import encode_uvarint as uv, decode_uvarint as read_uv


def process(data, count, order, decoding=False):
    if not 0 <= order <= 6 or not 0 <= count <= 1048576:
        raise ValueError('Discounted context limits')
    if not count:
        if decoding and data:
            raise ValueError('Empty context payload')
        return b''
    engine = Decoder(data) if decoding else Encoder()
    out = bytearray()
    tables = {}
    history = bytearray()
    for pos in range(count):
        if pos % 65536 == 0:
            tables = {}
            history = bytearray()
        symbol = None if decoding else data[pos]
        excluded = set()
        for k in range(min(order, len(history)), -1, -1):
            key = bytes(history[-k:]) if k else b''
            table = tables.get(key)
            if not table:
                continue
            items = [(s, 2*c-1) for s, c in table.items() if s not in excluded]
            if not items:
                continue
            total = sum(c for s, c in items)
            denominator = total + len(items)
            target = engine.slot(denominator) if decoding else None
            low = 0
            found = False
            for s, c in items:
                if (target is not None and low <= target < low+c) or (not decoding and s == symbol):
                    engine.interval(low, low+c, denominator)
                    symbol = s
                    found = True
                    break
                low += c
            if found:
                break
            engine.interval(total, denominator, denominator)
            excluded.update(table)
        else:
            available = [s for s in range(256) if s not in excluded]
            slot = engine.slot(len(available)) if decoding else available.index(symbol)
            if not 0 <= slot < len(available):
                raise ValueError('Uniform context slot')
            symbol = available[slot]
            engine.interval(slot, slot+1, len(available))
        for k in range(min(order, len(history)), -1, -1):
            key = bytes(history[-k:]) if k else b''
            table = tables.setdefault(key, {})
            table[symbol] = table.get(symbol, 0)+1
            if table[symbol] >= 128:
                for s in table:
                    table[s] = (table[s]+1)//2
        history.append(symbol)
        if len(history) > order:
            del history[0]
        if decoding:
            out.append(symbol)
    if decoding:
        engine.finish()
        return bytes(out)
    return engine.finish()


def encode(data, order=3, native=False):
    if type(data) != bytes or len(data) > 1048576:
        raise ValueError('Input must be bytes up to 1 MiB')
    n = len(data)
    z = b'\x82' + uv(n) + uv(n) + bytes([order, 1, 0]) + process(data, n, order)
    return z if native or len(z) < n+1 else b'\0'+data


def decode(data):
    if not data or data[0] != 130:
        raise ValueError('Discounted context frame')
    n, pos = read_uv(data, 1)
    m, pos = read_uv(data, pos)
    if n != m or pos+3 > len(data) or data[pos+1:pos+3] != b'\x01\x00':
        raise ValueError('Discounted context descriptor')
    return process(data[pos+3:], n, data[pos], True)
