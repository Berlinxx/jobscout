import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path


class ResumeParseError(Exception):
    pass


SUPPORTED_EXTENSIONS = (".txt", ".docx", ".pdf")


def _normalize_text(text: str, max_chars: int) -> str:
    normalized = re.sub(r"\s+", " ", str(text or "")).strip()
    limit = max(0, int(max_chars))
    if len(normalized) <= limit:
        return normalized
    return normalized[:limit].rstrip()


def _read_txt(path: Path) -> str:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ResumeParseError(f"Could not read resume file: {exc}") from None
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _read_docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            xml_bytes = archive.read("word/document.xml")
    except (OSError, zipfile.BadZipFile, KeyError) as exc:
        raise ResumeParseError(f"Could not read DOCX resume: {exc}") from None
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ResumeParseError(f"Could not parse DOCX resume: {exc}") from None

    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs = []
    for paragraph in root.iter(f"{namespace}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{namespace}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{namespace}tab":
                parts.append("\t")
            elif node.tag == f"{namespace}br":
                parts.append("\n")
        text = "".join(parts).strip()
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def _read_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ResumeParseError(
            "PDF parsing requires the 'pypdf' package. Install it or paste resume text."
        ) from None
    try:
        reader = PdfReader(str(path))
        pages = []
        for page in reader.pages:
            pages.append(page.extract_text() or "")
    except Exception as exc:
        raise ResumeParseError(f"Could not read PDF resume: {exc}") from None
    text = "\n".join(pages)
    if not re.sub(r"\s+", "", text):
        raise ResumeParseError(
            "PDF contains no extractable text (it may be a scanned or image-only "
            "PDF). Paste your resume text instead."
        )
    return text


def extract_resume_text(file_path, max_chars: int = 8000) -> str:
    path = Path(file_path)
    extension = path.suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ResumeParseError(
            "Unsupported resume file type. Use .txt, .docx, or .pdf."
        )
    if not path.is_file():
        raise ResumeParseError(f"Resume file not found: {path.name}")

    if extension == ".txt":
        raw_text = _read_txt(path)
    elif extension == ".docx":
        raw_text = _read_docx(path)
    else:
        raw_text = _read_pdf(path)

    if not re.sub(r"\s+", "", raw_text):
        raise ResumeParseError(
            "No readable text found in the resume file. Paste your resume text instead."
        )
    return _normalize_text(raw_text, max_chars)
