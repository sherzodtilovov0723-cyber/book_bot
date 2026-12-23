from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from aiogram import Bot
from pypdf import PdfReader

logger = logging.getLogger(__name__)

MAX_DOCUMENT_BYTES = 150 * 1024 * 1024
BOT_API_MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_EXTRACTED_CHARACTERS = 100_000
MAX_DOCX_XML_BYTES = 25 * 1024 * 1024
MAX_PDF_PAGES = 250
DJVU_TIMEOUT_SECONDS = 45

_MIME_SUFFIXES = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "image/vnd.djvu": ".djvu",
    "image/vnd.djvu+multipage": ".djvu",
}
_SUPPORTED_SUFFIXES = {".pdf", ".docx", ".djvu", ".djv"}
_WORD_NAMESPACE = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocumentExtractorUnavailable(RuntimeError):
    """Raised when the selected document format needs an unavailable utility."""


def document_suffix(file_name: str | None, mime_type: str | None = None) -> str:
    suffix = Path(file_name or "").suffix.casefold()
    if suffix:
        return suffix
    return _MIME_SUFFIXES.get((mime_type or "").casefold(), "")


def is_supported_document(file_name: str | None, mime_type: str | None = None) -> bool:
    return document_suffix(file_name, mime_type) in _SUPPORTED_SUFFIXES


def _extract_pdf(path: Path) -> str:
    reader = PdfReader(path, strict=False)
    pages: list[str] = []
    char_count = 0
    for page in reader.pages[:MAX_PDF_PAGES]:
        text = page.extract_text() or ""
        if text:
            remaining = MAX_EXTRACTED_CHARACTERS - char_count
            pages.append(text[:remaining])
            char_count += min(len(text), remaining)
        if char_count >= MAX_EXTRACTED_CHARACTERS:
            break
    return "\n".join(pages)


def _extract_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        try:
            document_info = archive.getinfo("word/document.xml")
        except KeyError as error:
            raise ValueError("DOCX file is missing word/document.xml") from error
        if document_info.file_size > MAX_DOCX_XML_BYTES:
            raise ValueError("DOCX document XML exceeds the extraction limit.")
        document_xml = archive.read(document_info)

    root = ElementTree.fromstring(document_xml)
    paragraphs: list[str] = []
    char_count = 0
    for paragraph in root.iter(f"{_WORD_NAMESPACE}p"):
        text = "".join(
            node.text or "" for node in paragraph.iter(f"{_WORD_NAMESPACE}t")
        )
        if not text:
            continue
        remaining = MAX_EXTRACTED_CHARACTERS - char_count
        paragraphs.append(text[:remaining])
        char_count += min(len(text), remaining)
        if char_count >= MAX_EXTRACTED_CHARACTERS:
            break
    return "\n".join(paragraphs)


def _extract_djvu(path: Path) -> str:
    executable = shutil.which("djvutxt")
    if executable is None:
        raise DocumentExtractorUnavailable(
            "DJVU extraction requires DjVuLibre's djvutxt executable."
        )
    result = subprocess.run(
        [executable, str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=DJVU_TIMEOUT_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.strip()[:500]
        raise RuntimeError(f"djvutxt failed with exit code {result.returncode}: {detail}")
    return result.stdout[:MAX_EXTRACTED_CHARACTERS]


def extract_document_text(path: Path, file_name: str | None, mime_type: str | None = None) -> str:
    """Extract embedded text from PDF, DOCX, or DJVU documents without OCR."""
    if path.stat().st_size > MAX_DOCUMENT_BYTES:
        raise ValueError(
            f"Document exceeds the {MAX_DOCUMENT_BYTES}-byte extraction limit."
        )

    suffix = document_suffix(file_name or path.name, mime_type)
    if suffix == ".pdf":
        return _extract_pdf(path)
    if suffix == ".docx":
        return _extract_docx(path)
    if suffix in {".djvu", ".djv"}:
        return _extract_djvu(path)
    raise ValueError(f"Unsupported document format: {suffix or 'unknown'}")


async def extract_bot_document_text(
    bot: Bot,
    file_id: str,
    file_name: str | None,
    mime_type: str | None,
    file_size: int | None,
) -> tuple[str | None, str]:
    if not is_supported_document(file_name, mime_type):
        return None, "unsupported_format"
    if file_size is not None and file_size > BOT_API_MAX_DOCUMENT_BYTES:
        logger.warning(
            "Document is too large for Bot API text extraction: size=%s limit=%s",
            file_size,
            BOT_API_MAX_DOCUMENT_BYTES,
        )
        return None, "too_large_for_bot_api"

    suffix = document_suffix(file_name, mime_type)
    with TemporaryDirectory(prefix="book-bot-document-") as directory:
        path = Path(directory) / f"download{suffix}"
        await bot.download(file_id, destination=path)
        if path.stat().st_size > BOT_API_MAX_DOCUMENT_BYTES:
            logger.warning(
                "Downloaded document exceeds Bot API extraction limit: size=%s limit=%s",
                path.stat().st_size,
                BOT_API_MAX_DOCUMENT_BYTES,
            )
            return None, "too_large_for_bot_api"
        try:
            extracted = await asyncio.to_thread(
                extract_document_text,
                path,
                file_name,
                mime_type,
            )
        except DocumentExtractorUnavailable as error:
            logger.warning("Document extractor unavailable: %s", error)
            return None, "extractor_unavailable"

    if not extracted.strip():
        logger.info("Document has no embedded text; OCR is not enabled.")
        return None, "no_text"
    return extracted, "extracted"
