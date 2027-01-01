
import pymupdf
import faiss
import numpy as np

from sentence_transformers import SentenceTransformer


class DocumentStore:

    def __init__(self):
        print("Loading embedding model...")

        self.model = SentenceTransformer(
            "sentence-transformers/all-MiniLM-L6-v2"
        )

        self.chunks = []
        self.index = None

        print("Embedding model ready!")

    
    def split_text(self, text, chunk_size=250, overlap=40):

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


       

    def add_pdf(self, pdf_data, filename):

        document = pymupdf.open(
            stream=pdf_data,
            filetype="pdf"
        )

        text = "\n".join(
            page.get_text()
            for page in document
        )

        document.close()

        if not text.strip():
            raise ValueError(
                "No readable text found in this PDF."
            )

        chunks = self.split_text(text)

        embeddings = self.model.encode(
            chunks,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False
        )

        embeddings = np.asarray(
            embeddings,
            dtype="float32"
        )

        if self.index is None:

            dimension = embeddings.shape[1]

            self.index = faiss.IndexFlatIP(dimension)

        self.index.add(embeddings)

        for chunk in chunks:
            self.chunks.append({
                "filename": filename,
                "text": chunk
            })

        return len(chunks)

    def search(self, question, top_k=5):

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

        for score, index in zip(scores[0], indices[0]):

            if index < 0:
                continue

            results.append({
                "filename": self.chunks[index]["filename"],
                "text": self.chunks[index]["text"],
                "score": float(score)
            })

        return results


# One shared document store for this prototype.
document_store = DocumentStore()
