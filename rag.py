
import re
import os
import json
import hashlib
import pymupdf
import faiss
import numpy as np
import pytesseract

from PIL import Image, ImageOps, ImageEnhance, ImageFilter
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

    def _ocr_quality_score(self, text):
        """Estimate OCR readability without discarding technical notation."""
        if not text or not text.strip():
            return -1.0

        cleaned = text.strip()
        visible = [char for char in cleaned if not char.isspace()]
        if not visible:
            return -1.0

        letters = sum(char.isalpha() for char in visible)
        digits = sum(char.isdigit() for char in visible)
        useful_symbols = sum(char in ".,:;!?()[]{}+-=<>→←/\\\\%_'\\" for char in visible)
        replacement = cleaned.count("\\ufffd")
        words = re.findall(r"[A-Za-z]{2,}", cleaned)

        # Reward readable words and meaningful technical symbols; penalize
        # replacement characters and pages dominated by random punctuation.
        return (
            (letters / len(visible)) * 5.0
            + min(len(words), 120) * 0.025
            + min(digits, 80) * 0.008
            + (useful_symbols / len(visible)) * 0.5
            - replacement * 2.0
        )

    def extract_ocr_text(self, page):
        """OCR a page using cleaned image variants and several layout modes."""
        try:
            pix = page.get_pixmap(
                matrix=pymupdf.Matrix(4, 4),
                alpha=False
            )
            original = Image.open(BytesIO(pix.tobytes("png"))).convert("L")

            # Prepare separate versions: enhanced grayscale and a denoised,
            # high-contrast binary image. Keeping both helps with mixed scans.
            enhanced = ImageOps.autocontrast(original)
            enhanced = enhanced.filter(ImageFilter.MedianFilter(size=3))
            enhanced = ImageEnhance.Contrast(enhanced).enhance(1.35)
            enhanced = ImageEnhance.Sharpness(enhanced).enhance(1.6)

            thresholded = enhanced.point(
                lambda pixel: 255 if pixel > 175 else 0,
                mode="1"
            ).convert("L")

            candidates = []
            for image_variant in (enhanced, thresholded):
                for page_mode in (3, 4, 6):
                    try:
                        text = pytesseract.image_to_string(
                            image_variant,
                            config=f"--oem 3 --psm {page_mode}"
                        ).strip()
                        if text:
                            candidates.append(
                                (self._ocr_quality_score(text), text)
                            )
                    except Exception as error:
                        print(
                            f"OCR mode {page_mode} failed on page "
                            f"{page.number + 1}: {error}"
                        )

            if not candidates:
                return ""

            candidates.sort(key=lambda item: item[0], reverse=True)
            best_text = candidates[0][1]
            print(
                f"OCR selected the clearest of {len(candidates)} "
                f"preprocessing/layout results for page {page.number + 1}."
            )
            return best_text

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

    def add_pdf(self, pdf_data, filename, document_id=None, cache_path=None):
        """Add a PDF to FAISS, reusing verified extracted page text when available."""
        pdf_hash = hashlib.sha256(pdf_data).hexdigest()
        page_texts = None
        cache_file = os.fspath(cache_path) if cache_path else None

        # Reuse cached extraction only when its fingerprint and format match.
        if cache_file and os.path.isfile(cache_file):
            try:
                with open(cache_file, "r", encoding="utf-8") as cache:
                    cached = json.load(cache)
                if (
                    cached.get("version") == 3
                    and cached.get("sha256") == pdf_hash
                    and isinstance(cached.get("pages"), list)
                ):
                    page_texts = cached["pages"]
                    print(f"Using saved text cache for {filename}; OCR skipped.")
            except (OSError, ValueError, TypeError) as error:
                print(f"PDF text cache ignored for {filename}: {type(error).__name__}")

        # Cache miss: extract text/OCR once and save the processed page text.
        if page_texts is None:
            document = pymupdf.open(stream=pdf_data, filetype="pdf")
            page_texts = []
            try:
                for page_number, page in enumerate(document, start=1):
                    page_text = page.get_text().strip()
                    if self.needs_ocr(page_text):
                        print(f"Running OCR on {filename}, page {page_number}...")
                        ocr_text = self.extract_ocr_text(page)
                        # Keep native PDF text unless OCR is measurably clearer.
                        # This prevents good embedded text from being replaced
                        # by noisier OCR output merely because a topic matched.
                        if ocr_text and (
                            not page_text
                            or self._ocr_quality_score(ocr_text)
                            > self._ocr_quality_score(page_text) + 0.15
                        ):
                            page_text = ocr_text

                    if re.search(r"\b8\.6\b", page_text):
                        page_text = self.normalize_dependencies(page_text)
                    page_texts.append(page_text)
            finally:
                document.close()

            if cache_file:
                temporary_cache = cache_file + ".tmp"
                try:
                    os.makedirs(os.path.dirname(os.path.abspath(cache_file)), exist_ok=True)
                    with open(temporary_cache, "w", encoding="utf-8") as cache:
                        json.dump(
                            {"version": 3, "sha256": pdf_hash, "pages": page_texts},
                            cache,
                            ensure_ascii=False
                        )
                    os.replace(temporary_cache, cache_file)
                    print(f"Saved extracted-text cache for {filename}.")
                except OSError as error:
                    print(f"Could not save PDF text cache for {filename}: {type(error).__name__}")
                    try:
                        if os.path.exists(temporary_cache):
                            os.remove(temporary_cache)
                    except OSError:
                        pass

        new_chunks = []
        for page_number, page_text in enumerate(page_texts, start=1):
            if not isinstance(page_text, str) or not page_text.strip():
                continue
            for chunk in self.split_text(page_text):
                new_chunks.append({
                    "filename": filename,
                    "document_id": document_id,
                    "page": page_number,
                    "text": chunk
                })

        if not new_chunks:
            raise ValueError("No readable text found in this PDF.")

        texts = [item["text"] for item in new_chunks]
        embeddings = self.model.encode(
            texts,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False
        )
        embeddings = np.asarray(embeddings, dtype="float32")

        if self.index is None:
            self.index = faiss.IndexFlatIP(embeddings.shape[1])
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

    def extract_closure_target(self, question):
        """Return the requested attribute set for an attribute-closure question."""
        if not re.search(r"\bclosure\b|\bclosed\b", question, re.IGNORECASE) and not re.search(r"\b[A-Z](?:\s*,\s*[A-Z])*\s*\+", question):
            return None

        # Prefer an explicitly named set/attribute after wording such as
        # "closure of A" or "attribute closure of {A, B}".
        phrase = re.search(
            r"\bclosure\s+of\s+(?:the\s+)?(?:attribute\s+set\s+)?"
            r"(\{\s*[A-Z](?:\s*,\s*[A-Z])*\s*\}|[A-Z](?:\s*,\s*[A-Z])*)",
            question,
            re.IGNORECASE
        )
        candidate = phrase.group(1) if phrase else None

        if candidate is None:
            notation = re.search(
                r"(\{\s*[A-Z](?:\s*,\s*[A-Z])*\s*\}|[A-Z])\s*\+",
                question
            )
            candidate = notation.group(1) if notation else None

        if candidate is None:
            return None

        attributes = re.findall(r"[A-Z]", candidate.upper())
        return tuple(sorted(set(attributes))) if attributes else None

    def closure_target_score(self, target, text):
        """Score whether a passage discusses the exact requested closure set."""
        if not target:
            return 0.0

        normalized = re.sub(r"\s+", " ", text.upper())
        target_text = r"\s*,\s*".join(re.escape(item) for item in target)
        target_set = r"(?:\{\s*" + target_text + r"\s*\}|\b" + "".join(target) + r"\b)"

        patterns = [
            r"\bCLOSURE\s+OF\s+" + target_set,
            r"\b" + re.escape("".join(target)) + r"\s*\+"
        ]
        if any(re.search(pattern, normalized) for pattern in patterns):
            return 1.0

        # A clearly stated different closure target is negative evidence.
        other_targets = re.findall(
            r"\bCLOSURE\s+OF\s+(\{\s*[A-Z](?:\s*,\s*[A-Z])*\s*\}|[A-Z](?:\s*,\s*[A-Z])*)",
            normalized
        )
        for other in other_targets:
            other_attributes = tuple(sorted(set(re.findall(r"[A-Z]", other))))
            if other_attributes and other_attributes != target:
                return -1.0
        return 0.0

    def search(self, question, top_k=5):
        if self.index is None or not self.chunks:
            return []

        query_embedding = self.model.encode(
            [question],
            convert_to_numpy=True,
            normalize_embeddings=True
        )
        query_embedding = np.asarray(query_embedding, dtype="float32")

        candidate_count = min(max(top_k * 5, 20), len(self.chunks))
        scores, indices = self.index.search(query_embedding, candidate_count)

        semantic_results = {}
        for score, chunk_index in zip(scores[0], indices[0]):
            if chunk_index >= 0:
                semantic_results[int(chunk_index)] = float(score)

        exercise_match = re.search(
            r"\b(?:exercise|ex\.?)\s*(\d+\.\d+)\b",
            question,
            re.IGNORECASE
        )
        if not exercise_match:
            exercise_match = re.search(r"\b(\d+\.\d+)\b", question)
        exercise_number = exercise_match.group(1) if exercise_match else None

        exact_indices = set()
        if exercise_number:
            pattern = re.compile(
                r"(?<!\d)(?:exercise\s*)?" + re.escape(exercise_number) + r"(?!\d)",
                re.IGNORECASE
            )
            for i, chunk in enumerate(self.chunks):
                if pattern.search(chunk["text"]):
                    exact_indices.add(i)

        closure_target = self.extract_closure_target(question)
        candidate_indices = set(semantic_results) | exact_indices
        ranked_results = []

        for chunk_index in candidate_indices:
            chunk = self.chunks[chunk_index]
            semantic_score = semantic_results.get(chunk_index, 0.0)
            keyword = self.keyword_score(question, chunk["text"])
            exercise_score = 1.0 if chunk_index in exact_indices else 0.0
            closure_score = self.closure_target_score(closure_target, chunk["text"])

            combined_score = (
                0.55 * semantic_score
                + 0.20 * keyword
                + 0.15 * exercise_score
                + 0.35 * closure_score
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
                "exercise_match": bool(exercise_score),
                "closure_target": list(closure_target) if closure_target else None,
                "closure_target_score": float(closure_score)
            })

        ranked_results.sort(key=lambda item: item["score"], reverse=True)
        return ranked_results[:top_k]

    def search_documents(self, question, allowed_document_ids, top_k=5):
        """Search only chunks belonging to the given document IDs."""
        allowed = {str(doc_id) for doc_id in (allowed_document_ids or []) if doc_id}
        if not allowed or not self.chunks:
            return []

        scoped_chunks = [
            chunk for chunk in self.chunks
            if str(chunk.get("document_id", "")) in allowed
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

        exercise_match = re.search(
            r"\b(?:exercise|ex\.?)\s*(\d+\.\d+)\b",
            question,
            re.IGNORECASE
        )
        if not exercise_match:
            exercise_match = re.search(r"\b(\d+\.\d+)\b", question)
        exercise_number = exercise_match.group(1) if exercise_match else None
        exercise_pattern = (
            re.compile(
                r"(?<!\d)(?:exercise\s*)?" + re.escape(exercise_number) + r"(?!\d)",
                re.IGNORECASE
            )
            if exercise_number
            else None
        )

        closure_target = self.extract_closure_target(question)
        ranked_results = []

        for chunk, sem_score in zip(scoped_chunks, semantic_scores):
            semantic_score = float(sem_score)
            keyword = self.keyword_score(question, chunk["text"])
            exercise_score = (
                1.0
                if exercise_pattern and exercise_pattern.search(chunk["text"])
                else 0.0
            )
            closure_score = self.closure_target_score(closure_target, chunk["text"])

            combined_score = (
                0.55 * semantic_score
                + 0.20 * keyword
                + 0.15 * exercise_score
                + 0.35 * closure_score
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
                "semantic_score": semantic_score,
                "keyword_score": float(keyword),
                "exercise_match": bool(exercise_score),
            })

        ranked_results.sort(key=lambda item: item["score"], reverse=True)
        return ranked_results[:top_k]


embedding_model = SentenceTransformer(
    "sentence-transformers/all-MiniLM-L6-v2"
)


def create_document_store():
    return DocumentStore(embedding_model)
