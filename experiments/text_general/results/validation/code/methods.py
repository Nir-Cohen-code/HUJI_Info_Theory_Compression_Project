"""Small, explicit lossless codec matrix for inputs of at most 1 MiB.

Every output starts with one method byte, included in measured compressed size.
That byte selects all fixed decoder settings below; decoding never uses a source
filename, the original bytes, or a separately supplied parameter. These wrappers
benchmark established implementations; they are not handwritten implementations
of the underlying compression algorithms.
"""

import bz2
import lzma
import platform
import zlib

import brotli


MAX_BYTES = 1 << 20

# Tags are part of this experiment's file format. Keep them stable between runs.
METHOD_SPECS = {
    "store": {
        "tag": 0,
        "description": "Uncompressed bytes with the common method tag.",
        "parameters": {},
        "hypothesis": "A raw fallback bounds expansion to one byte.",
        "complexity": "One branch; no compression model.",
    },
    "deflate6": {
        "tag": 1,
        "description": "Raw DEFLATE: LZ77 matches and Huffman coding.",
        "parameters": {"level": 6, "wbits": -15},
        "hypothesis": "An explainable, fast general-purpose baseline.",
        "complexity": "LZ77 match parsing plus Huffman coding.",
    },
    "deflate9": {
        "tag": 2,
        "description": "Raw DEFLATE with a larger match-search effort.",
        "parameters": {"level": 9, "wbits": -15},
        "hypothesis": "Measure whether more search improves level 6 enough to matter.",
        "complexity": "Same model as deflate6; more encoder search.",
    },
    "bzip2_9": {
        "tag": 3,
        "description": "bzip2: BWT, move-to-front/run-length transforms, Huffman coding.",
        "parameters": {"compresslevel": 9},
        "hypothesis": "A different text model may beat LZ-based methods.",
        "complexity": "Several reversible transforms plus entropy coding.",
    },
    "lzma2_fast": {
        "tag": 4,
        "description": "Raw LZMA2 with preset 3 and a 1 MiB dictionary.",
        "parameters": {"preset": 3, "dict_size": MAX_BYTES},
        "hypothesis": "Measure the size/speed cost of faster match parsing.",
        "complexity": "LZ matching, context models, and range coding.",
    },
    "lzma2": {
        "tag": 5,
        "description": "Raw LZMA2 with preset 6 and a 1 MiB dictionary.",
        "parameters": {"preset": 6, "dict_size": MAX_BYTES},
        "hypothesis": "Strong general compression without a dictionary larger than any input.",
        "complexity": "LZ matching, context models, and range coding.",
    },
    "lzma2_dict8m": {
        "tag": 6,
        "description": "Raw LZMA2 preset 6 with an 8 MiB dictionary.",
        "parameters": {"preset": 6, "dict_size": 8 * MAX_BYTES},
        "hypothesis": "An oversized dictionary should offer no useful extra history here.",
        "complexity": "Same algorithm as lzma2; larger memory setting.",
    },
    "xz_lzma2": {
        "tag": 7,
        "description": "The same 1 MiB LZMA2 settings inside an XZ container.",
        "parameters": {"preset": 6, "dict_size": MAX_BYTES, "check": "CRC64"},
        "hypothesis": "Isolate the byte cost of XZ framing, indexing, and checksum.",
        "complexity": "Same compression as lzma2 plus container metadata.",
    },
    "brotli5": {
        "tag": 8,
        "description": "Brotli at quality 5 with a 1 MiB window.",
        "parameters": {"quality": 5, "lgwin": 20, "mode": "GENERIC"},
        "hypothesis": "Brotli's context coding and built-in dictionary may help text quickly.",
        "complexity": "LZ parsing, context-based Huffman coding, and a static dictionary.",
    },
    "brotli9": {
        "tag": 9,
        "description": "Brotli at quality 9 with a 1 MiB window.",
        "parameters": {"quality": 9, "lgwin": 20, "mode": "GENERIC"},
        "hypothesis": "Measure additional search against quality 5.",
        "complexity": "Same format/model as brotli5; more encoder search.",
    },
    "brotli11": {
        "tag": 10,
        "description": "Brotli at quality 11 with a 1 MiB window.",
        "parameters": {"quality": 11, "lgwin": 20, "mode": "GENERIC"},
        "hypothesis": "Measure maximum search against its encoder-time cost.",
        "complexity": "Same format family; most expensive encoder search.",
    },
    "delta1_lzma2": {
        "tag": 11,
        "description": "Byte delta at distance 1, then the baseline raw LZMA2.",
        "parameters": {"preset": 6, "dict_size": MAX_BYTES, "delta_distance": 1},
        "hypothesis": "Test whether neighboring-byte prediction helps; text need not be smooth.",
        "complexity": "One reversible subtraction stage before the LZMA2 model.",
    },
    "delta4_lzma2": {
        "tag": 12,
        "description": "Byte delta at distance 4, then the baseline raw LZMA2.",
        "parameters": {"preset": 6, "dict_size": MAX_BYTES, "delta_distance": 4},
        "hypothesis": "Test four-byte-stride correlation on general binary controls.",
        "complexity": "One reversible subtraction stage before the LZMA2 model.",
    },
}

TAG_TO_METHOD = {spec["tag"]: name for name, spec in METHOD_SPECS.items()}


def _filters(parameters):
    filters = []
    if "delta_distance" in parameters:
        filters.append({"id": lzma.FILTER_DELTA, "dist": parameters["delta_distance"]})
    filters.append({"id": lzma.FILTER_LZMA2, "preset": parameters["preset"],
                    "dict_size": parameters["dict_size"]})
    return filters


def _check_input(data):
    if not isinstance(data, bytes):
        raise TypeError("Input must be bytes")
    if len(data) > MAX_BYTES:
        raise ValueError("Input exceeds the assignment's 1 MiB limit")


def encode(name, data):
    """Encode with exactly one method, including its one-byte method tag."""
    _check_input(data)
    if name not in METHOD_SPECS:
        raise ValueError(f"Unknown method: {name}")
    spec = METHOD_SPECS[name]
    parameters = spec["parameters"]
    if name == "store":
        payload = data
    elif name.startswith("deflate"):
        compressor = zlib.compressobj(level=parameters["level"], wbits=-15)
        payload = compressor.compress(data) + compressor.flush()
    elif name == "bzip2_9":
        payload = bz2.compress(data, compresslevel=9)
    elif name.startswith("brotli"):
        payload = brotli.compress(data, quality=parameters["quality"],
                                  lgwin=20, mode=brotli.MODE_GENERIC)
    elif name == "xz_lzma2":
        payload = lzma.compress(data, format=lzma.FORMAT_XZ,
                                check=lzma.CHECK_CRC64, filters=_filters(parameters))
    else:
        payload = lzma.compress(data, format=lzma.FORMAT_RAW, filters=_filters(parameters))
    return bytes([spec["tag"]]) + payload


def choose_method(encoded):
    """Read the method name from the stored tag, without source-file knowledge."""
    if not isinstance(encoded, bytes):
        raise TypeError("Encoded input must be bytes")
    if not encoded or encoded[0] not in TAG_TO_METHOD:
        raise ValueError("Missing or unknown method tag")
    return TAG_TO_METHOD[encoded[0]]


def decode(encoded):
    """Decode using only encoded bytes and the fixed method table above."""
    name = choose_method(encoded)
    payload = encoded[1:]
    parameters = METHOD_SPECS[name]["parameters"]
    if name == "store":
        data = payload
    elif name.startswith("deflate"):
        data = zlib.decompress(payload, wbits=-15)
    elif name == "bzip2_9":
        data = bz2.decompress(payload)
    elif name.startswith("brotli"):
        data = brotli.decompress(payload)
    elif name == "xz_lzma2":
        data = lzma.decompress(payload, format=lzma.FORMAT_XZ)
    else:
        data = lzma.decompress(payload, format=lzma.FORMAT_RAW, filters=_filters(parameters))
    if len(data) > MAX_BYTES:
        raise ValueError("Decoded input exceeds the assignment's 1 MiB limit")
    return data


def encode_portfolio(data, members):
    """Try the stated methods; return the shortest complete stream.

    The chosen stream already carries its decoder tag, so selection needs no
    additional header. Ties choose the first member. Include 'store' explicitly
    when testing a raw fallback; individual methods never add one implicitly.
    """
    _check_input(data)
    best = None
    for name in members:
        candidate = encode(name, data)
        if best is None or len(candidate) < len(best):
            best = candidate
    if best is None:
        raise ValueError("Portfolio must have at least one member")
    return best


def versions():
    """Versions directly exposed by the Python bindings used in these runs."""
    return {
        "python": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "brotli": brotli.__version__,
        "zlib_compile": zlib.ZLIB_VERSION,
        "zlib_runtime": zlib.ZLIB_RUNTIME_VERSION,
        "stdlib_backend_note": "Python does not expose bz2/liblzma versions here; record bzip2/xz tool versions separately.",
    }
