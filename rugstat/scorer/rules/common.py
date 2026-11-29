def clamp(x: float) -> float:
    return min(1.0, max(0.0, x))


def lin(x: float, a: float, b: float) -> float:
    """a -> 0, b -> 1, clamped."""
    if b == a:
        return 1.0 if x >= b else 0.0
    return clamp((x - a) / (b - a))
