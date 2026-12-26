"""Natasha's embedding of Russian words."""

import threading

_embedding = None
_lock = threading.Lock()


def embedding():
    """Returns the embedding, loaded on first use. Its files ship inside
    the natasha package. It takes about 100 MB of memory, so every model
    that is built on it uses this one copy."""

    global _embedding
    with _lock:
        if _embedding is None:
            from natasha import NewsEmbedding

            _embedding = NewsEmbedding()
    return _embedding
