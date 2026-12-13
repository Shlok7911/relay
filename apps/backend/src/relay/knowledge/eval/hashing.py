"""Deterministic bag-of-words embeddings for evaluation.

These vectors are not a substitute for the OpenAI embedding model. They make
retrieval tests repeatable when no API key is available. Token hashes are
SHA-256, so the vectors do not change between processes.
"""

import hashlib
import math
import re
from collections.abc import Sequence

_TOKEN = re.compile(r"[a-z0-9]+")


class HashEmbedder:
    provider = "hash"
    model = "relay-eval-hash-v1"
    dimensions = 1536
    version = "hash-v1"

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return hash_vector(text, self.dimensions)


def hash_vector(text: str, dimensions: int = 1536) -> list[float]:
    vector = [0.0] * dimensions
    for token in _TOKEN.findall(text.lower()):
        digest = hashlib.sha256(token.encode()).digest()
        bucket = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[bucket] += sign
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0.0:
        vector[0] = 1.0
        return vector
    return [value / norm for value in vector]
