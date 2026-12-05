"""
Wraps sentence-transformers so the rest of the codebase never touches
the model directly. Swappable later without touching other modules.
"""
import numpy as np
from sentence_transformers import SentenceTransformer

from config import EMBEDDING_MODEL_NAME

_model = None  # lazy-loaded singleton, loading a transformer model is slow


def _get_model():
    global _model
    if _model is None:
        _model = SentenceTransformer(EMBEDDING_MODEL_NAME)
    return _model


def embed(text: str) -> np.ndarray:
    """Returns a normalized embedding vector for a piece of text."""
    model = _get_model()
    vec = model.encode(text, normalize_embeddings=True)
    return vec


def cosine_similarity(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    # vectors are already normalized, so this is just a dot product
    return float(np.dot(vec_a, vec_b))


def to_blob(vec: np.ndarray) -> bytes:
    return vec.astype(np.float32).tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)
