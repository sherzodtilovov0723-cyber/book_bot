import zipfile
from pathlib import Path

from database.models import RawContent
from services.classification.classifier import classify_raw_content
from services.document_text import (
    DocumentExtractorUnavailable,
    extract_document_text,
    is_supported_document,
)


def test_docx_text_is_extracted_from_document_xml(tmp_path: Path):
    path = tmp_path / "mechanics.docx"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'
        "Механика материалов"
        "</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)

    assert extract_document_text(path, "mechanics.docx") == "Механика материалов"


def test_pdf_extraction_and_supported_formats(tmp_path: Path, monkeypatch):
    import services.document_text as document_text

    class FakePage:
        def extract_text(self) -> str:
            return "Fluid mechanics textbook"

    class FakeReader:
        def __init__(self, _path: Path, strict: bool = False):
            self.pages = [FakePage()]

    path = tmp_path / "mechanics.pdf"
    path.write_bytes(b"fake pdf")
    monkeypatch.setattr(document_text, "PdfReader", FakeReader)

    assert extract_document_text(path, "mechanics.pdf") == "Fluid mechanics textbook"
    assert is_supported_document("book.DJVU")
    assert is_supported_document(None, "application/pdf")
    assert not is_supported_document("book.doc")


def test_djvu_reports_missing_extractor(tmp_path: Path, monkeypatch):
    import services.document_text as document_text

    path = tmp_path / "book.djvu"
    path.write_bytes(b"djvu")
    monkeypatch.setattr(document_text.shutil, "which", lambda _name: None)

    try:
        extract_document_text(path, "book.djvu")
    except DocumentExtractorUnavailable as error:
        assert "djvutxt" in str(error)
    else:
        raise AssertionError("Missing DjVuLibre executable should be reported.")


def test_extracted_document_text_drives_classification():
    raw = RawContent(
        title="scan.pdf",
        text="",
        description=None,
        media_metadata={"file_name": "scan.pdf"},
    )

    classify_raw_content(raw, "Сопротивление материалов. Учебник.")

    assert raw.language_code == "ru"
    assert raw.subject_category == "Strength of Materials"
    assert raw.is_classified is True

