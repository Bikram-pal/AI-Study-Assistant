
import faiss
import numpy as np

from rag import embedding_model


class YouTubeStore:

    def __init__(self):
        self.model = embedding_model
        self.chunks = []
        self.index = None

    def split_text(self, text, chunk_size=180, overlap=30):
        words = text.split()
        chunks = []
        start = 0

        while start < len(words):
            end = start + chunk_size
            chunk = " ".join(words[start:end])

            if chunk.strip():
                chunks.append(chunk)

            start += chunk_size - overlap

        return chunks

    def add_transcript(self, transcript, video_id):
        if not transcript.strip():
            raise ValueError("Transcript is empty.")

        chunks = self.split_text(transcript)

        embeddings = self.model.encode(
            chunks,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False
        )

        embeddings = np.asarray(embeddings, dtype="float32")

        self.chunks = [
            item for item in self.chunks
            if item["video_id"] != video_id
        ]

        for chunk in chunks:
            self.chunks.append({
                "video_id": video_id,
                "text": chunk
            })

        all_texts = [item["text"] for item in self.chunks]

        all_embeddings = self.model.encode(
            all_texts,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False
        )

        all_embeddings = np.asarray(
            all_embeddings,
            dtype="float32"
        )

        self.index = faiss.IndexFlatIP(
            all_embeddings.shape[1]
        )

        self.index.add(all_embeddings)

        return len(chunks)

    def search(self, question, top_k=4):
        if self.index is None or not self.chunks:
            return []

        query_embedding = self.model.encode(
            [question],
            convert_to_numpy=True,
            normalize_embeddings=True
        )

        query_embedding = np.asarray(
            query_embedding,
            dtype="float32"
        )

        k = min(top_k, len(self.chunks))

        scores, indices = self.index.search(
            query_embedding,
            k
        )

        results = []

        for score, chunk_index in zip(scores[0], indices[0]):
            if chunk_index < 0:
                continue

            results.append({
                "video_id": self.chunks[chunk_index]["video_id"],
                "text": self.chunks[chunk_index]["text"],
                "score": float(score)
            })

        return results
