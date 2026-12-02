"""Rough token estimation. Deliberately conservative; no tokenizer dependency."""

def est(text: str) -> int:
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)
