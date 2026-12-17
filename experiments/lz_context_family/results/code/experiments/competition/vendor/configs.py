"""Fixed, interpretable configurations; decoder-independent knobs stay here."""
from dataclasses import asdict, dataclass, replace


@dataclass(frozen=True)
class Config:
    store: bool = False
    lz: bool = True
    entropy: bool = True
    context: bool = False
    lazy: bool = False
    compact: bool = True
    window: int = 32768
    chain_limit: int = 32
    min_match: int = 3
    max_match: int = 258

    def dictionary(self):
        return asdict(self)


BASE = Config()
CONFIGS = {
    "store": Config(store=True, lz=False, entropy=False, compact=False),
    "huff_only": replace(BASE, lz=False),
    "huff_boundary": replace(BASE, lz=False, context=True),
    "lz_fixed": replace(BASE, entropy=False, compact=False),
    "lz_fixed_lazy": replace(BASE, entropy=False, compact=False, lazy=True),
    "lz_huff": BASE,
    "lz_huff_lazy": replace(BASE, lazy=True),
    "lz_huff_boundary": replace(BASE, context=True),
    "lz_huff_boundary_lazy": replace(BASE, context=True, lazy=True),
    "lz_huff_dense": replace(BASE, compact=False),
    "lz_huff_chain8": replace(BASE, chain_limit=8),
    "lz_huff_chain128": replace(BASE, chain_limit=128),
    "lz_huff_window8k": replace(BASE, window=8192),
    "lz_huff_window128k": replace(BASE, window=131072),
    "lz_huff_window1m": replace(BASE, window=1048576),
    "lz_huff_min4": replace(BASE, min_match=4),
}

QUESTIONS = {
    "store": "Uncompressed control and one-byte expansion bound.",
    "huff_only": "How much does a byte-frequency model achieve without matches?",
    "huff_boundary": "Does a two-model word-boundary context help without LZ?",
    "lz_fixed": "What does repeated-substring matching achieve without entropy coding?",
    "lz_fixed_lazy": "Does one-byte lookahead help under fixed token costs?",
    "lz_huff": "Does coding observed token frequencies improve the same greedy LZ parse?",
    "lz_huff_lazy": "Does one-byte lookahead help when tokens have Huffman costs?",
    "lz_huff_boundary": "Do remaining literals benefit from two boundary contexts?",
    "lz_huff_boundary_lazy": "Test the lazy/context interaction, not just isolated effects.",
    "lz_huff_dense": "Is compact transmission of code lengths worth its decoder rule?",
    "lz_huff_chain8": "Can shallow matching retain quality with less encoder work?",
    "lz_huff_chain128": "Does deeper matching earn its extra search time?",
    "lz_huff_window8k": "How much is lost with a smaller history?",
    "lz_huff_window128k": "Do longer-distance references improve bounded inputs?",
    "lz_huff_window1m": "Does full permitted history help the 1 MiB stress cases?",
    "lz_huff_min4": "Do three-byte matches cost more bits than they save?",
}


def config_key(config):
    """Normalize encoder settings irrelevant to this configuration."""
    values = config.dictionary()
    if config.store:
        return ("store",)
    if not config.lz:
        for name in ("lazy", "window", "chain_limit", "min_match", "max_match"):
            values.pop(name)
    if not config.entropy:
        values.pop("context")
        values.pop("compact")
    return tuple(sorted(values.items()))


def simplicity(config):
    """Predeclared preference among scores within 1%: mechanisms, then search."""
    mechanisms = int(config.lz) + int(config.entropy)
    mechanisms += int(config.lz and config.lazy)
    mechanisms += int(config.entropy and config.context)
    mechanisms += int(config.entropy and config.compact)
    return (mechanisms, config.chain_limit if config.lz else 0,
            config.window if config.lz else 0, config.min_match)


def knockouts(config):
    """Direct comparisons at the selected settings, with dependencies explicit."""
    result = {}
    if config.lz:
        if config.entropy:
            result["without_lz"] = replace(config, lz=False, lazy=False)
        else:
            result["without_lz"] = CONFIGS["store"]
        if config.lazy:
            result["without_lazy"] = replace(config, lazy=False)
        if config.chain_limit > 8:
            result["shallower_search"] = replace(config, chain_limit=8)
        if config.window > 8192:
            result["smaller_window"] = replace(config, window=8192)
    if config.entropy:
        result["without_entropy_package"] = (
            replace(config, entropy=False, context=False, compact=False)
            if config.lz else CONFIGS["store"])
        if config.context:
            result["without_boundary_context"] = replace(config, context=False)
        if config.compact:
            result["without_compact_header"] = replace(config, compact=False)
    return result
