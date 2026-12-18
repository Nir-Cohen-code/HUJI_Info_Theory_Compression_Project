"""One-bit switches; all-zero configuration reproduces the original cm-all body."""
OPTIONS = {
 'no_text_transform': 'Remove token and capitalization transforms together',
 'no_tokens': 'Remove token replacement while preserving the selected capitalization code',
 'no_capitals': 'Remove capitalization conversion while preserving selected token codes',
 'no_markup_tokens': 'Remove selected markup/punctuation tokens only',
 'no_word_tokens': 'Remove selected whole-word tokens only',
 'no_suffix_tokens': 'Remove selected suffix tokens only',
 'token_reverse_order': 'Choose and apply tokens shortest-first instead of longest-first',
 'token_no_count_threshold': 'Allow tokens occurring once instead of requiring four occurrences',
 'force_text_detection': 'Bypass the printable-ASCII detector; treat every input as text',
 'no_priming': 'Remove all primer replay',
 'no_wiki_primer': 'Remove only the fixed text/XML primer',
 'no_header_primer': 'Remove only the fixed MAT header primer',
 'no_primer_transform': 'Replay primer bytes without the input-selected text transform',
 'no_primer_counter_updates': 'Skip probability-counter learning during primer replay',
 'no_primer_weight_updates': 'Skip mixer-weight learning during primer replay',
 'no_primer_apm_updates': 'Skip calibration learning during primer replay',
 'no_primer_match_updates': 'Skip match-confidence learning during primer replay',
 'reset_primer_history': 'Reset byte/word/match history after priming, retaining learned probability tables',
 'no_byte_contexts': 'Remove order-1 through order-6 experts, retaining order zero and other enabled experts',
 **{'no_order'+str(i): 'Remove only the order-'+str(i)+' probability expert' for i in range(7)},
 'no_text_contexts': 'Remove all three text-context experts',
 'no_current_word': 'Remove current-word expert',
 'no_word_pair': 'Remove current/previous-word expert',
 'no_punctuation': 'Remove punctuation plus order-2 expert',
 'case_sensitive_words': 'Keep case in word hashes instead of folding letters to lowercase',
 'no_partial_byte_context': 'Keep bit position, but remove previously seen current-byte bits from expert table lookup',
 'separate_model_banks': 'Partition the same total table memory into 16 model-specific banks',
 'no_counter_learning': 'Freeze expert counters at their initial half-probability',
 'constant_counter_rate': 'Replace count-dependent learning with the rate at the usual count cap',
 'no_counter_cap': 'Allow hit counts to reach their packed-field maximum rather than cap at 30',
 'no_match': 'Remove match predictor and its history/search maintenance',
 'match_global_confidence': 'Use one confidence estimate instead of one per match length',
 'match_fixed_confidence': 'Freeze match confidence at its initial half-probability',
 'match_no_continuation': 'Search anew at each byte instead of continuing a matched sequence',
 'match_first_occurrence': 'Retain the first previous occurrence instead of the most recent',
 'match_no_prefix_gate': 'Remove explicit agreement check against bits already decoded in the current byte',
 'match_no_bit_cancel': 'Do not cancel the byte prediction immediately after an incorrect bit',
 'no_weight_learning': 'Keep the original initial mixer weights fixed',
 'mixer_equal_logodds': 'Replace learned weights with the normalized equal mean of expert log-odds',
 'mixer_probability_mean': 'Replace logistic mixing with the arithmetic mean of expert probabilities',
 'mixer_global_weights': 'Use one weight vector instead of context-indexed vectors',
 'mixer_no_match_context': 'Remove match-active flag from the weight-vector context',
 'mixer_no_prefix_context': 'Remove current-byte prefix from the weight-vector context',
 'mixer_sign_gradient': 'Replace gradient magnitude from log-odds by its sign',
 'no_apm': 'Remove adaptive probability calibration and use the mixer output',
 'no_apm_learning': 'Freeze calibration at its identity initialization',
 'apm_global_context': 'Use one calibration context instead of previous-byte contexts',
 'apm_nearest_bucket': 'Use nearest calibration bucket instead of interpolating two buckets',
 'apm_only': 'Use calibrated probability alone instead of blending it with mixer output',
 'apm_flat_initialization': 'Initialize every calibration entry at half-probability instead of identity',
 'apm_update_both': 'Update both interpolation buckets with their interpolation weights',
 'no_arithmetic': 'Store the transformed bits directly while still running the same predictors',
 'coder_exact_multiply': 'Multiply full interval width before probability scaling instead of truncating width first',
 'coder_four_byte_finish': 'Flush four final interval bytes instead of the original one-byte finish',
 'probability_eight_bits': 'Quantize final probabilities to 8-bit resolution instead of 12-bit',
 'least_significant_bit_first': 'Code each byte least-significant-bit first, mirroring prediction and reconstruction',
}
NAMES = tuple(OPTIONS)
BITS = {name: 1 << i for i, name in enumerate(NAMES)}
MAGIC = b'CMI1'
OPTION_BYTES = 8
assert len(NAMES) <= OPTION_BYTES * 8


def mask(disable=()):
    if not isinstance(disable, (list, tuple)) or len(set(disable)) != len(disable):
        raise ValueError('Switch list must contain unique names')
    value = 0
    for name in disable:
        value |= BITS[name]
    return value


def active(value):
    if value < 0 or value >> len(NAMES):
        raise ValueError('Unknown configuration bits')
    return {name for name in NAMES if value & BITS[name]}
