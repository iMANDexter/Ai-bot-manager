from __future__ import annotations

_enc = None
_enc_load_failed = False


def _get_encoder():
    global _enc, _enc_load_failed
    if _enc is not None or _enc_load_failed:
        return _enc
    try:
        import tiktoken

        _enc = tiktoken.get_encoding("cl100k_base")
    except Exception:
        # No network access to fetch the BPE file, or tiktoken unavailable —
        # fall back to a length-based estimate everywhere this is used.
        _enc_load_failed = True
    return _enc


def estimate_tokens(text: str) -> int:
    """Rough token estimate. Good enough for quota pre-checks; real usage comes from provider responses."""
    if not text:
        return 0
    enc = _get_encoder()
    if enc is None:
        return max(1, len(text) // 4)
    try:
        return len(enc.encode(text))
    except Exception:
        return max(1, len(text) // 4)
