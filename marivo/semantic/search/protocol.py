"""Shape and ranking helpers independent of the model runtime."""

from collections.abc import Iterable


def valid_embedding_shape(shape: tuple[int, ...], rows: int) -> bool:
    """Check the correspondence between index rows and encoded vectors."""
    return len(shape) == 2 and shape[0] == rows and shape[1] > 0


def rank_similarity(
    scores: Iterable[tuple[str, float]],
) -> tuple[tuple[str, float], ...]:
    """Order similarity scores by descending value with stable identity ties."""
    return tuple(sorted(scores, key=lambda item: (-item[1], item[0])))
