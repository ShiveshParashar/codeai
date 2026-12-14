_model = None


def get_embedding_model():
    """all-MiniLM-L6-v2 via ChromaDB's bundled ONNX runtime (no PyTorch, ~200 MB RAM)."""
    global _model

    if _model is None:
        try:
            from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2
        except ImportError:
            raise RuntimeError(
                "chromadb/onnxruntime is not installed. Semantic indexing is unavailable."
            )

        _model = ONNXMiniLM_L6_V2()

    return _model


def generate_embedding(text: str):
    return generate_embeddings([text])[0]


def generate_embeddings(texts: list[str]):
    model = get_embedding_model()
    # The ONNX model returns L2-normalised vectors, same as the previous setup.
    return [[float(x) for x in v] for v in model(list(texts))]
