"""
Document ingestion tool for multi-format medical documents.

This module acts as an agentic preprocessing router:
- Detects file type
- Routes to the right extraction method
- Returns cleaned text for downstream RAG chunking
"""

from pathlib import Path
from typing import List
import csv
import re
import pytesseract

pytesseract.pytesseract.tesseract_cmd = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

from langchain_community.document_loaders import PyPDFLoader

from logger import logger

_OCR_LOW_QUALITY_SENTINEL = "OCR quality low, please upload clearer image"

try:
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps
    OCR_AVAILABLE = True
except ImportError:
    OCR_AVAILABLE = False

try:
    from pdf2image import convert_from_path
    PDF_OCR_AVAILABLE = True
except ImportError:
    PDF_OCR_AVAILABLE = False

try:
    from docx import Document as DocxDocument
    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False

try:
    import pandas as pd
    PANDAS_AVAILABLE = True
except ImportError:
    PANDAS_AVAILABLE = False


def _clean_text(text: str) -> str:
    if not text:
        return ""

    def _normalize_numeric_artifacts(line: str) -> str:
        # Apply OCR fixes only in numeric contexts so normal words are not over-corrected.
        pattern = re.compile(r"(?<!\w)[0-9OlISB\.,:/\-]+(?!\w)")

        def replace_token(match: re.Match) -> str:
            token = match.group(0)
            if not any(ch.isdigit() for ch in token):
                return token
            fixed = token.replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1").replace("S", "5").replace("B", "8")
            return fixed

        return pattern.sub(replace_token, line)

    normalized_lines: List[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        line = re.sub(r"[ \t]{2,}", " ", line)
        line = _normalize_numeric_artifacts(line)
        normalized_lines.append(line)

    return "\n".join(normalized_lines).strip()


def _preprocess_image_for_ocr(image: "Image.Image") -> List["Image.Image"]:
    # Force OCR-friendly preprocessing: grayscale, contrast, resize 2x, threshold.
    gray = ImageOps.grayscale(image)
    resized = gray.resize((gray.width * 2, gray.height * 2), Image.Resampling.LANCZOS)
    high_contrast = ImageEnhance.Contrast(resized).enhance(2.2)
    sharpened = high_contrast.filter(ImageFilter.UnsharpMask(radius=1.6, percent=170, threshold=2))

    # Binary threshold variant often improves lab-table and print scan extraction.
    thresholded = sharpened.point(lambda p: 255 if p > 165 else 0)

    return [sharpened, thresholded]


def _ocr_quality_score(text: str) -> float:
    stripped = text.strip()
    if not stripped:
        return 0.0
    alnum = sum(ch.isalnum() for ch in stripped)
    useful_lines = [ln for ln in stripped.splitlines() if any(c.isalnum() for c in ln)]
    return (alnum / max(len(stripped), 1)) + (0.03 * min(len(useful_lines), 25))


def _is_low_confidence_text(text: str) -> bool:
    stripped = text.strip()
    if len(stripped) < 35:
        return True
    symbol_ratio = sum((not c.isalnum()) and (not c.isspace()) for c in stripped) / max(len(stripped), 1)
    alpha_num_ratio = sum(c.isalnum() for c in stripped) / max(len(stripped), 1)
    return symbol_ratio > 0.38 or alpha_num_ratio < 0.35


def _extract_pdf_text(file_path: str) -> str:
    loader = PyPDFLoader(file_path)
    documents = loader.load()
    return _clean_text("\n\n".join(doc.page_content for doc in documents))


def _run_ocr_on_image(image: "Image.Image") -> str:
    # OCR path for scanned reports/prescriptions/screenshots.
    variants = _preprocess_image_for_ocr(image)

    # psm 6: block/table-like text, psm 11: sparse text regions.
    configs = [
        r"--oem 3 --psm 6 -c preserve_interword_spaces=1",
        r"--oem 3 --psm 11 -c preserve_interword_spaces=1",
    ]

    best_text = ""
    best_score = -1.0
    for variant in variants:
        for config in configs:
            raw_text = pytesseract.image_to_string(variant, config=config)
            cleaned = _clean_text(raw_text)
            score = _ocr_quality_score(cleaned)
            if score > best_score:
                best_score = score
                best_text = cleaned

    # Preserve line boundaries for table-like reports.
    lines = [line for line in best_text.splitlines() if line.strip()]
    table_like = []
    for line in lines:
        # Convert broad spacing into separators for report rows.
        if re.search(r"\S\s{2,}\S", line):
            line = re.sub(r"\s{2,}", " | ", line.strip())
        table_like.append(line)

    final_text = "\n".join(table_like).strip()

    if _is_low_confidence_text(final_text):
        return _OCR_LOW_QUALITY_SENTINEL

    return final_text


def _extract_image_ocr(file_path: str) -> str:
    if not OCR_AVAILABLE:
        raise RuntimeError(
            "OCR dependencies are missing. Install pillow and pytesseract, and ensure Tesseract is installed on the host."
        )

    image = Image.open(file_path).convert("RGB")
    final_text = _run_ocr_on_image(image)
    if final_text == _OCR_LOW_QUALITY_SENTINEL:
        logger.warning(f"Low OCR confidence for image: {Path(file_path).name}")
    return final_text


def _extract_pdf_ocr(file_path: str) -> str:
    if not OCR_AVAILABLE or not PDF_OCR_AVAILABLE:
        raise RuntimeError(
            "PDF OCR dependencies are missing. Install pdf2image, pillow, pytesseract, and ensure Poppler is available."
        )

    pages = convert_from_path(file_path)
    if not pages:
        return ""

    page_texts = []
    for page in pages:
        page_text = _run_ocr_on_image(page)
        if page_text and page_text != _OCR_LOW_QUALITY_SENTINEL:
            page_texts.append(page_text)
    return _clean_text("\n\n".join(page_texts))


def _extract_docx(file_path: str) -> str:
    if not DOCX_AVAILABLE:
        raise RuntimeError("DOCX dependency missing. Install python-docx.")

    doc = DocxDocument(file_path)
    parts: List[str] = []

    for paragraph in doc.paragraphs:
        if paragraph.text and paragraph.text.strip():
            parts.append(paragraph.text.strip())

    # Include table content when present (common in medical reports)
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text and cell.text.strip()]
            if cells:
                parts.append(" | ".join(cells))

    return _clean_text("\n".join(parts))


def _extract_txt(file_path: str) -> str:
    # UTF-8 with fallback for text exports from mixed systems
    encodings = ["utf-8", "utf-8-sig", "latin-1"]
    last_error = None
    for encoding in encodings:
        try:
            with open(file_path, "r", encoding=encoding) as handle:
                return _clean_text(handle.read())
        except UnicodeDecodeError as err:
            last_error = err
    raise UnicodeDecodeError(
        "txt",
        b"",
        0,
        1,
        f"Could not decode text file using supported encodings. Last error: {last_error}",
    )


def _extract_csv(file_path: str) -> str:
    if PANDAS_AVAILABLE:
        frame = pd.read_csv(file_path)
        rows = []
        for _, row in frame.iterrows():
            entries = [f"{col}: {row[col]}" for col in frame.columns]
            rows.append(", ".join(entries))
        return _clean_text("\n".join(rows))

    # Fallback if pandas is unavailable
    rows = []
    with open(file_path, "r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            entries = [f"{key}: {value}" for key, value in row.items()]
            rows.append(", ".join(entries))
    return _clean_text("\n".join(rows))


def extract_text_from_file(file_path: str, file_type: str) -> str:
    """
    Extract clean text from supported medical document formats.

    Supported:
    - PDF
    - JPG/JPEG/PNG (OCR)
    - DOCX
    - TXT
    - CSV
    """
    ext = file_type.lower().strip().lstrip(".")
    path = str(Path(file_path))

    logger.info(f"Document ingestion routing: {path} ({ext})")

    if ext == "pdf":
        text = _extract_pdf_text(path)
        if text:
            return text
        logger.info(f"OCR running for file: {file_path}")
        ocr_text = _extract_pdf_ocr(path)
        logger.info(f"Extracted text length: {len(ocr_text)}")
        if len(ocr_text) == 0:
            logger.warning(f"OCR returned empty text for file: {file_path}")
        return ocr_text
    if ext in {"jpg", "jpeg", "png"}:
        logger.info(f"OCR running for file: {file_path}")
        text = _extract_image_ocr(path)
        logger.info(f"Extracted text length: {len(text)}")
        if len(text) == 0:
            logger.warning(f"OCR returned empty text for file: {file_path}")
        return text
    if ext == "docx":
        return _extract_docx(path)
    if ext == "txt":
        return _extract_txt(path)
    if ext == "csv":
        return _extract_csv(path)

    raise ValueError(f"Unsupported file type: {file_type}")


def extract_address_from_report(text: str) -> str:
    if not text:
        return ""
    match = re.search(
        r"(?:address|addr|location)[:\s]+([A-Za-z0-9\s,\.\-]{10,80})",
        text,
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else ""

