import logging
import os
from typing import Optional

from fastembed import TextEmbedding
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from src.ingestion.pdf_parser import Chunk

logger = logging.getLogger(__name__)

COLLECTION_NAME = "gicouncil_yearbooks"
EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
VECTOR_DIM = 384


class Embedder:
    """
    Embeds Chunk objects locally via fastembed (BAAI/bge-base-en-v1.5)
    and upserts them into Qdrant. No external API or cost required.

    The model (~130 MB) is downloaded once to the fastembed cache dir
    and reused on subsequent runs.
    """

    def __init__(
        self,
        qdrant_host: Optional[str] = None,
        qdrant_port: Optional[int] = None,
        batch_size: int = 32,
    ):
        self.batch_size = batch_size
        self._model: Optional[TextEmbedding] = None

        # Qdrant Cloud uses url + api_key; local dev uses host + port
        qdrant_url = os.environ.get("QDRANT_URL")
        qdrant_api_key = os.environ.get("QDRANT_API_KEY")
        if qdrant_url:
            # Qdrant Cloud only listens on port 443 (HTTPS).
            # The client defaults to 6333, so we must override it explicitly.
            self.qdrant = QdrantClient(
                url=qdrant_url,
                api_key=qdrant_api_key,
                port=443,
                https=True,
            )
        else:
            self.qdrant = QdrantClient(
                host=qdrant_host or os.environ.get("QDRANT_HOST", "localhost"),
                port=int(qdrant_port or os.environ.get("QDRANT_PORT", 6333)),
            )
        self._ensure_collection()

    # ------------------------------------------------------------------
    # Collection management
    # ------------------------------------------------------------------

    def _ensure_collection(self) -> None:
        existing = {c.name for c in self.qdrant.get_collections().collections}

        if COLLECTION_NAME in existing:
            info = self.qdrant.get_collection(COLLECTION_NAME)
            existing_dim = info.config.params.vectors.size
            if existing_dim != VECTOR_DIM:
                logger.warning(
                    f"Collection '{COLLECTION_NAME}' has dim={existing_dim}, "
                    f"expected {VECTOR_DIM}. Recreating."
                )
                self.qdrant.delete_collection(COLLECTION_NAME)
            else:
                return

        self.qdrant.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(size=VECTOR_DIM, distance=Distance.COSINE),
        )
        logger.info(f"Created Qdrant collection '{COLLECTION_NAME}' (dim={VECTOR_DIM})")
        # Create payload indexes so filtered searches work
        from qdrant_client.models import PayloadSchemaType
        self.qdrant.create_payload_index(COLLECTION_NAME, "year", PayloadSchemaType.KEYWORD)
        self.qdrant.create_payload_index(COLLECTION_NAME, "section", PayloadSchemaType.KEYWORD)

    # ------------------------------------------------------------------
    # Embedding — lazy model load
    # ------------------------------------------------------------------

    def _get_model(self) -> TextEmbedding:
        if self._model is None:
            logger.info(f"Loading fastembed model '{EMBEDDING_MODEL}' (first run downloads ~60 MB)…")
            self._model = TextEmbedding(EMBEDDING_MODEL)
            logger.info("Model ready.")
        return self._model

    def _embed_texts(self, texts: list[str]) -> list[list[float]]:
        model = self._get_model()
        return [emb.tolist() for emb in model.embed(texts)]

    # ------------------------------------------------------------------
    # Upsert
    # ------------------------------------------------------------------

    def embed_and_store(self, chunks: list[Chunk], source_file: str) -> int:
        """Embed all chunks and upsert into Qdrant. Returns points upserted."""
        if not chunks:
            return 0

        total = 0
        for i in range(0, len(chunks), self.batch_size):
            batch = chunks[i : i + self.batch_size]
            embeddings = self._embed_texts([c.text for c in batch])

            points = [
                PointStruct(
                    id=self._chunk_id(source_file, c.chunk_index),
                    vector=embedding,
                    payload={
                        "text": c.text,
                        "source_file": c.source_file,
                        "page_num": c.page_num,
                        "year": c.year,
                        "section": c.section,
                        "content_type": c.content_type,
                        "chunk_index": c.chunk_index,
                    },
                )
                for c, embedding in zip(batch, embeddings)
            ]

            self.qdrant.upsert(collection_name=COLLECTION_NAME, points=points)
            total += len(points)
            logger.info(f"  Upserted batch {i // self.batch_size + 1}: {len(points)} points")

        return total

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        top_k: int = 10,
        year_filter: Optional[str] = None,
        section_filter: Optional[str] = None,
    ) -> list[dict]:
        """Embed query and retrieve top_k nearest chunks from Qdrant."""
        query_vector = self._embed_texts([query])[0]

        must_conditions = []
        if year_filter:
            from qdrant_client.models import FieldCondition, MatchValue
            must_conditions.append(FieldCondition(key="year", match=MatchValue(value=year_filter)))
        if section_filter:
            from qdrant_client.models import FieldCondition, MatchValue
            must_conditions.append(FieldCondition(key="section", match=MatchValue(value=section_filter)))

        query_filter = None
        if must_conditions:
            from qdrant_client.models import Filter
            query_filter = Filter(must=must_conditions)

        try:
            results = self.qdrant.search(
                collection_name=COLLECTION_NAME,
                query_vector=query_vector,
                limit=top_k,
                query_filter=query_filter,
                with_payload=True,
            )
        except Exception as e:
            if "Index required" in str(e) and query_filter is not None:
                # Payload index missing — fall back to unfiltered search
                logger.warning(f"Payload index missing, falling back to unfiltered search: {e}")
                results = self.qdrant.search(
                    collection_name=COLLECTION_NAME,
                    query_vector=query_vector,
                    limit=top_k,
                    with_payload=True,
                )
            else:
                raise

        return [
            {
                "score": r.score,
                "text": r.payload["text"],
                "source_file": r.payload["source_file"],
                "page_num": r.payload["page_num"],
                "year": r.payload.get("year"),
                "section": r.payload.get("section"),
                "content_type": r.payload.get("content_type"),
            }
            for r in results
        ]

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _chunk_id(source_file: str, chunk_index: int) -> int:
        return abs(hash(f"{source_file}:{chunk_index}")) % (2**53)
