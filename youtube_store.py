import re

import faiss
import numpy as np

from rag import embedding_model
from youtube_handler import format_timestamp


class YouTubeStore:

    def __init__(self, model=None):
        self.model = model if model is not None else embedding_model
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

    def split_segments(self, segments, chunk_size=180, overlap=30):
        """Chunk transcript segments while preserving start/end timestamps."""
        words = []
        for segment in segments or []:
            text = str(segment.get("text", "")).strip()
            if not text:
                continue

            seg_start = max(0.0, float(segment.get("start", 0.0) or 0.0))
            seg_duration = max(0.0, float(segment.get("duration", 0.0) or 0.0))
            seg_end = seg_start + seg_duration

            for word in text.split():
                words.append((word, seg_start, seg_end))

        if not words:
            return []

        chunks = []
        step = max(1, chunk_size - overlap)
        start = 0

        while start < len(words):
            end = min(len(words), start + chunk_size)
            window = words[start:end]
            chunk_text = " ".join(item[0] for item in window).strip()

            if chunk_text:
                chunk_start = window[0][1]
                chunk_end = window[-1][2]
                chunks.append({
                    "text": chunk_text,
                    "start_time": round(chunk_start, 2),
                    "end_time": round(chunk_end, 2),
                    "timestamp": format_timestamp(chunk_start),
                })

            if end >= len(words):
                break
            start += step

        return chunks

    def rebuild_index(self):
        """Rebuild the FAISS index from all currently stored chunks."""
        if not self.chunks:
            self.index = None
            return

        all_texts = [item["text"] for item in self.chunks]
        all_embeddings = self.model.encode(
            all_texts,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False
        )
        all_embeddings = np.asarray(all_embeddings, dtype="float32")

        self.index = faiss.IndexFlatIP(all_embeddings.shape[1])
        self.index.add(all_embeddings)

    def add_transcript(self, transcript, video_id, segments=None, title=None, rebuild=True):
        """Add or replace one video's transcript in the store.

        Accepts optional timestamped segments and video title while remaining
        backward compatible with add_transcript(transcript, video_id).
        """
        video_title = title or f"YouTube Lecture ({video_id})"
        timestamped_chunks = self.split_segments(segments) if segments else []

        if timestamped_chunks:
            new_chunks = [
                {
                    "video_id": video_id,
                    "title": video_title,
                    "text": item["text"],
                    "start_time": item["start_time"],
                    "end_time": item["end_time"],
                    "timestamp": item["timestamp"],
                }
                for item in timestamped_chunks
            ]
        else:
            if not (transcript or "").strip():
                raise ValueError("Transcript is empty.")
            plain_chunks = self.split_text(transcript)
            new_chunks = [
                {
                    "video_id": video_id,
                    "title": video_title,
                    "text": chunk,
                    "start_time": None,
                    "end_time": None,
                    "timestamp": None,
                }
                for chunk in plain_chunks
            ]

        self.chunks = [
            item for item in self.chunks
            if item["video_id"] != video_id
        ]
        self.chunks.extend(new_chunks)

        if rebuild:
            self.rebuild_index()

        return len(new_chunks)

    def remove_video(self, video_id):
        """Remove one video's chunks and rebuild the FAISS index."""
        self.chunks = [
            item for item in self.chunks
            if item["video_id"] != video_id
        ]
        self.rebuild_index()

    def search(self, question, top_k=4):
        if self.index is None or not self.chunks:
            return []

        query_embedding = self.model.encode(
            [question],
            convert_to_numpy=True,
            normalize_embeddings=True
        )
        query_embedding = np.asarray(query_embedding, dtype="float32")

        k = min(top_k, len(self.chunks))
        scores, indices = self.index.search(query_embedding, k)

        results = []
        for score, chunk_index in zip(scores[0], indices[0]):
            if chunk_index < 0:
                continue

            chunk = self.chunks[chunk_index]
            results.append({
                "video_id": chunk["video_id"],
                "title": chunk.get("title"),
                "text": chunk["text"],
                "start_time": chunk.get("start_time"),
                "end_time": chunk.get("end_time"),
                "timestamp": chunk.get("timestamp"),
                "score": float(score)
            })

        return results

    def _keyword_score(self, question, text):
        q_words = set(re.findall(r"\b[a-zA-Z0-9.]+\b", question.lower()))
        t_words = set(re.findall(r"\b[a-zA-Z0-9.]+\b", text.lower()))
        if not q_words:
            return 0.0
        return len(q_words.intersection(t_words)) / len(q_words)

    def search_videos(self, question, allowed_video_ids, top_k=4):
        """Search only transcript chunks belonging to the given video IDs."""
        allowed = {str(vid) for vid in (allowed_video_ids or []) if vid}
        if not allowed or not self.chunks:
            return []

        scoped_chunks = [
            chunk for chunk in self.chunks
            if str(chunk.get("video_id", "")) in allowed
        ]
        if not scoped_chunks:
            return []

        query_embedding = self.model.encode(
            [question],
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False
        )
        query_embedding = np.asarray(query_embedding, dtype="float32")[0]

        chunk_embeddings = self.model.encode(
            [chunk["text"] for chunk in scoped_chunks],
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False
        )
        chunk_embeddings = np.asarray(chunk_embeddings, dtype="float32")
        semantic_scores = chunk_embeddings @ query_embedding

        ranked_results = []
        for chunk, sem_score in zip(scoped_chunks, semantic_scores):
            semantic_score = float(sem_score)
            keyword = self._keyword_score(question, chunk["text"])
            combined_score = 0.75 * semantic_score + 0.25 * keyword

            ranked_results.append({
                "video_id": chunk["video_id"],
                "title": chunk.get("title"),
                "text": chunk["text"],
                "start_time": chunk.get("start_time"),
                "end_time": chunk.get("end_time"),
                "timestamp": chunk.get("timestamp"),
                "score": float(combined_score),
                "semantic_score": semantic_score,
                "keyword_score": float(keyword),
            })

        ranked_results.sort(key=lambda item: item["score"], reverse=True)
        return ranked_results[:top_k]

    def sample_videos(self, allowed_video_ids, max_chunks=8):
        """Return evenly spaced chunks across the allowed videos (intro to end).

        Useful for overview questions or cross-lingual transcripts (e.g., an
        English question against a Hindi auto-generated transcript) where an
        English-only embedding model cannot reliably rank chunks.
        """
        allowed = {str(vid) for vid in (allowed_video_ids or []) if vid}
        if not allowed or not self.chunks or max_chunks <= 0:
            return []

        scoped_chunks = [
            chunk for chunk in self.chunks
            if str(chunk.get("video_id", "")) in allowed
        ]
        if not scoped_chunks:
            return []

        if len(scoped_chunks) <= max_chunks:
            selected = scoped_chunks
        else:
            step = (len(scoped_chunks) - 1) / (max_chunks - 1)
            indices = sorted({round(i * step) for i in range(max_chunks)})
            selected = [scoped_chunks[i] for i in indices]

        return [
            {
                "video_id": chunk["video_id"],
                "title": chunk.get("title"),
                "text": chunk["text"],
                "start_time": chunk.get("start_time"),
                "end_time": chunk.get("end_time"),
                "timestamp": chunk.get("timestamp"),
                "score": 1.0,
                "semantic_score": 0.0,
                "keyword_score": 0.0,
            }
            for chunk in selected
        ]
