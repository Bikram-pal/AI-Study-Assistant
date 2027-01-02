
import re
import os
import pymupdf
import faiss
import numpy as np
import pytesseract

from PIL import Image
from io import BytesIO
from sentence_transformers import SentenceTransformer


# Tesseract configuration
TESSERACT_PATH = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

if os.path.exists(TESSERACT_PATH):
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_PATH


class DocumentStore:
    def __init__(self, model):
        self.model = model
        self.chunks = []
        self.index = None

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

    def needs_ocr(self, text):
        if not text or len(text.strip()) < 80:
            return True

        cleaned = text.strip()

        if "\ufffd" in cleaned:
            return True

        letters = sum(char.isalpha() for char in cleaned)
        visible = sum(not char.isspace() for char in cleaned)

        if visible and letters / visible < 0.35:
            return True

        important_terms = [
            "candidate key",
            "candidate keys",
            "functional dependency",
            "functional dependencies"
        ]

        lower_text = cleaned.lower()

        return any(term in lower_text for term in important_terms)

    def extract_ocr_text(self, page):
        try:
            pix = page.get_pixmap(
                matrix=pymupdf.Matrix(3, 3),
                alpha=False
            )

            image = Image.open(
                BytesIO(pix.tobytes("png"))
            )

            return pytesseract.image_to_string(
                image,
                config="--psm 6"
            ).strip()

        except Exception as error:
            print(
                f"OCR failed on page {page.number + 1}: {error}"
            )
            return ""

    def normalize_dependencies(self, text):
        """
        Repair common OCR mistakes in functional dependency
        notation, only inside exercise 8.6.
        """

        lines = text.splitlines()
        normalized = []

        in_exercise = False

        for line in lines:
            stripped = line.strip()

            if re.search(r"\b8\.6\b", stripped):
                in_exercise = True

            if in_exercise and re.search(r"\b8\.7\b", stripped):
                in_exercise = False

            if in_exercise:
                # Normalize common OCR arrow substitutions.
                line = re.sub(
                    r"([A-Z])\s*[-–—>+]+\s*([A-Z]+)",
                    r"\1 → \2",
                    line
                )

                # Repair OCR where the arrow disappeared entirely.
                # Examples: EA -> E → A, BD -> B → D.
                compact = stripped.replace(" ", "")

                if re.fullmatch(r"[A-Z]{2}", compact):
                    line = (
                        compact[0]
                        + " → "
                        + compact[1]
                    )

                # Repair forms such as CD-E.
                line = re.sub(
                    r"\b([A-Z]{2,3})\s*[-–—]\s*([A-Z])\b",
                    r"\1 → \2",
                    line
                )

            normalized.append(line)

        return "\n".join(normalized)

    def add_pdf(self, pdf_data, filename, document_id=None):
        document = pymupdf.open(
            stream=pdf_data,
            filetype="pdf"
        )

        new_chunks = []

        try:
            for page_number, page in enumerate(
                document,
                start=1
            ):
                page_text = page.get_text().strip()

                if self.needs_ocr(page_text):
                    print(
                        f"Running OCR on {filename}, "
                        f"page {page_number}..."
                    )

                    ocr_text = self.extract_ocr_text(page)

                    # Prefer OCR for exercise pages when useful.
                    if ocr_text:
                        if (
                            re.search(
                                r"candidate keys|functional dependencies|8\.6",
                                page_text,
                                re.IGNORECASE
                            )
                            or len(ocr_text) > len(page_text)
                        ):
                            page_text = ocr_text

                # Repair dependency notation on exercise pages.
                if re.search(
                    r"\b8\.6\b",
                    page_text
                ):
                    page_text = self.normalize_dependencies(
                        page_text
                    )

                if not page_text:
                    continue

                for chunk in self.split_text(page_text):
                    new_chunks.append({
                        "filename": filename,
                        "document_id": document_id,
                        "page": page_number,
                        "text": chunk
                    })

        finally:
            document.close()

        if not new_chunks:
            raise ValueError(
                "No readable text found in this PDF."
            )

        texts = [
            item["text"] for item in new_chunks
        ]

        embeddings = self.model.encode(
            texts,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False
        )

        embeddings = np.asarray(
            embeddings,
            dtype="float32"
        )

        if self.index is None:
            self.index = faiss.IndexFlatIP(
                embeddings.shape[1]
            )

        self.index.add(embeddings)
        self.chunks.extend(new_chunks)

        return len(new_chunks)

    def remove_pdf(self, document_id):
        self.chunks = [
            chunk for chunk in self.chunks
            if chunk.get("document_id") != document_id
        ]

        if not self.chunks:
            self.index = None
            return

        texts = [
            chunk["text"] for chunk in self.chunks
        ]

        embeddings = self.model.encode(
            texts,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False
        )

        embeddings = np.asarray(
            embeddings,
            dtype="float32"
        )

        self.index = faiss.IndexFlatIP(
            embeddings.shape[1]
        )

        self.index.add(embeddings)

    def keyword_score(self, question, text):
        question_words = set(
            re.findall(
                r"\b[a-zA-Z0-9.]+\b",
                question.lower()
            )
        )

        text_words = set(
            re.findall(
                r"\b[a-zA-Z0-9.]+\b",
                text.lower()
            )
        )

        if not question_words:
            return 0.0

        return (
            len(question_words.intersection(text_words))
            / len(question_words)
        )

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

        candidate_count = min(
            max(top_k * 5, 20),
            len(self.chunks)
        )

        scores, indices = self.index.search(
            query_embedding,
            candidate_count
        )

        semantic_results = {}

        for score, chunk_index in zip(
            scores[0],
            indices[0]
        ):
            if chunk_index >= 0:
                semantic_results[int(chunk_index)] = float(score)

        exercise_match = re.search(
            r"\b(?:exercise|ex\.?)\s*(\d+\.\d+)\b",
            question,
            re.IGNORECASE
        )

        if not exercise_match:
            exercise_match = re.search(
                r"\b(\d+\.\d+)\b",
                question
            )

        exercise_number = (
            exercise_match.group(1)
            if exercise_match else None
        )

        exact_indices = set()

        if exercise_number:
            pattern = re.compile(
                r"(?<!\d)(?:exercise\s*)?"
                + re.escape(exercise_number)
                + r"(?!\d)",
                re.IGNORECASE
            )

            for i, chunk in enumerate(self.chunks):
                if pattern.search(chunk["text"]):
                    exact_indices.add(i)

        candidate_indices = (
            set(semantic_results) | exact_indices
        )

        ranked_results = []

        for chunk_index in candidate_indices:
            chunk = self.chunks[chunk_index]

            semantic_score = semantic_results.get(
                chunk_index,
                0.0
            )

            keyword = self.keyword_score(
                question,
                chunk["text"]
            )

            exercise_score = (
                1.0 if chunk_index in exact_indices else 0.0
            )

            combined_score = (
                0.60 * semantic_score
                + 0.20 * keyword
                + 0.20 * exercise_score
            )

            if exercise_score:
                combined_score += 0.50

            ranked_results.append({
                "filename": chunk["filename"],
                "document_id": chunk.get("document_id"),
                "page": chunk["page"],
                "page_number": chunk["page"],
                "text": chunk["text"],
                "score": float(combined_score),
                "semantic_score": float(semantic_score),
                "keyword_score": float(keyword),
                "exercise_match": bool(exercise_score)
            })

        ranked_results.sort(
            key=lambda item: item["score"],
            reverse=True
        )

        return ranked_results[:top_k]


embedding_model = SentenceTransformer(
    "sentence-transformers/all-MiniLM-L6-v2"
)


def create_document_store():
    return DocumentStore(embedding_model)
