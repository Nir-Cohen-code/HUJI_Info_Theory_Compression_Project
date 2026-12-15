"""Predeclared entropy/layout comparisons and final-component removals."""
from dataclasses import replace
from stream_codec import Config, METHODS
from layouts import stream_specs

INITIAL = {"legacy_selected": Config(legacy=True)}
QUESTIONS = {"legacy_selected": "Unchanged previous selected codec and complete framing."}
for layout in ("combined", "split", "sequence"):
    for coder in ("huffman", "arithmetic", "rans"):
        name = f"{layout}_{coder}"
        INITIAL[name] = Config(layout=layout, coder=coder)
        QUESTIONS[name] = "Same LZ parse; vary layout and main-stream entropy coder; raw low bits and RLE model headers."
for coder in ("arithmetic", "rans"):
    for stream in ("token", "literal", "dist_slot"):
        name = f"combined_only_{stream}_{coder}"
        INITIAL[name] = Config(overrides=((stream, coder),))
        QUESTIONS[name] = f"Replace only {stream} Huffman coding with {coder}; other fields unchanged."
for method in ("adaptive0", "adaptive16"):
    name = "combined_rans_literal_" + method
    INITIAL[name] = Config(coder="rans", overrides=(("literal", method),))
    QUESTIONS[name] = "Keep the rANS token/distance streams; use an implicit adaptive literal model, with/without previous-symbol context."
for coder in ("arithmetic", "rans"):
    name = "sequence_all_" + coder
    INITIAL[name] = Config(layout="sequence", coder=coder, low_coder=coder)
    QUESTIONS[name] = "Code literal-run and distance low bits as well as the main sequence fields; compare to sequence with raw low bits."


def complexity(config):
    """Explicit engineering preference, not a proof of algorithmic simplicity."""
    if config.legacy:
        return (1, 0, 3)
    overrides = dict(config.overrides)
    methods = [overrides.get(s["name"], config.low_coder if s["kind"] == "bits" else config.coder)
               for s in stream_specs(config.layout, low_bits=config.low_bits)]
    used = set(methods) - {"raw", "auto"}
    if "auto" in methods:
        used |= set(config.auto_methods) - {"raw"}
    if config.header_huffman:
        used.add("huffman")
    adaptive_models = int("adaptive0" in used or "adaptive16" in used) + int("adaptive16" in used)
    if "adaptive0" in used or "adaptive16" in used:
        used -= {"adaptive0", "adaptive16"}
        used.add("arithmetic")
    mechanisms = (1 + int(config.layout != "combined") + int(config.low_bits == "position")
                  + int(config.model_style != "rle") + int(config.header_huffman)
                  + int("auto" in methods) + adaptive_models)
    return len(used), mechanisms, sum(m != "raw" for m in methods)


def select_variant(registry, scores):
    best = min(score["ratio"] for score in scores.values())
    eligible = [name for name, score in scores.items() if score["ratio"] <= best * 1.01]
    return min(eligible, key=lambda name: (complexity(registry[name]),
                                          scores[name]["primary_encode_ms_sum"], name))


def explore_variants(config):
    if config.legacy:
        # The stream experiment remains informative even if the first stage
        # cannot yet beat the old complete codec.
        config = Config(coder="rans")
    result = {
        "model_gamma": replace(config, model_style="gamma"),
        "header_huffman": replace(config, header_huffman=True),
        "model_gamma_header_huffman": replace(config, model_style="gamma", header_huffman=True),
        "low_flat_arithmetic": replace(config, low_bits="flat", low_coder="arithmetic"),
        "low_flat_rans": replace(config, low_bits="flat", low_coder="rans"),
        "low_position_raw": replace(config, low_bits="position", low_coder="raw"),
        "low_position_arithmetic": replace(config, low_bits="position", low_coder="arithmetic"),
        "low_position_rans": replace(config, low_bits="position", low_coder="rans"),
        "per_stream_auto": replace(config, coder="auto", low_coder="auto", overrides=()),
    }
    return result


def direct_variants(config):
    if config.legacy:
        return {"stream_framing_control": Config()}
    result = {"legacy_reference": Config(legacy=True)}
    # Replace each individual modeled component with fixed-width bits. All
    # other settings, including the parse, remain unchanged.
    overrides = dict(config.overrides)
    specs = stream_specs(config.layout, low_bits=config.low_bits)
    for spec in specs:
        name = spec["name"]
        method = overrides.get(name, config.low_coder if spec["kind"] == "bits" else config.coder)
        if method != "raw" and spec["kind"] != "bits":
            edited = {**overrides, name: "raw"}
            result["raw_" + name] = replace(config, overrides=tuple(sorted(edited.items())))
    if config.low_coder != "raw":
        result["raw_low_bits"] = replace(config, low_coder="raw")
        for family in ("dist_low", "run_low"):
            names = [s["name"] for s in specs if s["name"] == family or s["name"].startswith(family + "_b")]
            if names:
                edited = {**overrides, **{name: "raw" for name in names}}
                result["raw_" + family] = replace(config, overrides=tuple(sorted(edited.items())))
    if config.low_bits == "position":
        result["flat_low_bits"] = replace(config, low_bits="flat")
    if config.model_style != "rle":
        result["rle_models"] = replace(config, model_style="rle")
    if config.header_huffman:
        result["raw_header"] = replace(config, header_huffman=False)
    if config.layout != "combined":
        result["combined_layout"] = replace(config, layout="combined", overrides=())
    if "auto" in (config.coder, config.low_coder):
        for method in config.auto_methods:
            if method != "raw":
                result["auto_without_" + method] = replace(
                    config, auto_methods=tuple(m for m in config.auto_methods if m != method))
    elif config.coder != "huffman":
        result["huffman_main"] = replace(config, coder="huffman")
    for stream, method in config.overrides:
        if method in {"adaptive0", "adaptive16"}:
            if config.coder != "arithmetic":
                result["one_arithmetic_engine"] = replace(config, coder="arithmetic")
            restored = {**overrides, stream: config.coder}
            result["static_" + stream] = replace(config, overrides=tuple(sorted(restored.items())))
            if method == "adaptive16":
                restored[stream] = "adaptive0"
                result["without_literal_context"] = replace(config, overrides=tuple(sorted(restored.items())))
    return result
