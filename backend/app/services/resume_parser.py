
import zipfile
from io import BytesIO

from docx import Document
from pypdf import PdfReader

# A small DOCX can expand into gigabytes of XML (a "zip bomb"). The upload size
# limit does not protect memory, so the archive is expanded under a budget
# before python-docx is allowed to read it.
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_DOCX_ENTRIES = 2000

# A pathological PDF can declare a huge page tree and make text extraction run
# for minutes. A resume never needs this many pages.
MAX_PDF_PAGES = 40


class ResumeParsingError(ValueError):
    """Raised when a resume cannot be parsed safely."""


def _assert_safe_docx_archive(file_content: bytes) -> None:
    """Reject archives that expand past the parsing budget."""

    try:
        with zipfile.ZipFile(BytesIO(file_content)) as archive:
            entries = archive.infolist()

            if len(entries) > MAX_DOCX_ENTRIES:
                raise ResumeParsingError(
                    "DOCX resume contains too many embedded parts"
                )

            expanded = 0

            for entry in entries:
                if entry.is_dir():
                    continue

                # Count real bytes rather than the size declared in the
                # archive header, which the uploader controls.
                with archive.open(entry) as member:
                    while True:
                        chunk = member.read(1024 * 1024)

                        if not chunk:
                            break

                        expanded += len(chunk)

                        if expanded > MAX_DOCX_UNCOMPRESSED_BYTES:
                            raise ResumeParsingError(
                                "DOCX resume expands beyond the supported size"
                            )

    except (
        zipfile.BadZipFile,
        RuntimeError,
        NotImplementedError,
        OSError,
    ) as exc:
        # Encrypted or unsupported archives are refused the same way as
        # corrupt ones instead of surfacing as a server error.
        raise ResumeParsingError(
            "Unable to read the DOCX resume"
        ) from exc


def extract_pdf_text(file_content: bytes) -> str:
    try:
        reader = PdfReader(
            BytesIO(file_content),
            strict=True,
        )

        if reader.is_encrypted:
            raise ResumeParsingError(
                "Password-protected PDFs are not supported"
            )

        if len(reader.pages) > MAX_PDF_PAGES:
            raise ResumeParsingError(
                f"PDF resume must be {MAX_PDF_PAGES} pages or fewer"
            )

        pages = []

        for page in reader.pages:
            page_text = page.extract_text() or ""

            if page_text.strip():
                pages.append(page_text.strip())

        return "\n\n".join(pages)

    except ResumeParsingError:
        raise

    except Exception as exc:
        raise ResumeParsingError(
            "Unable to read the PDF resume"
        ) from exc


def extract_docx_text(file_content: bytes) -> str:
    _assert_safe_docx_archive(file_content)

    try:
        document = Document(BytesIO(file_content))
        content = []

        for paragraph in document.paragraphs:
            text = paragraph.text.strip()

            if text:
                content.append(text)

        for table in document.tables:
            for row in table.rows:
                cell_values = [
                    cell.text.strip()
                    for cell in row.cells
                ]

                line = " | ".join(
                    value for value in cell_values if value
                )

                if line:
                    content.append(line)

        return "\n".join(content)

    except Exception as exc:
        raise ResumeParsingError(
            "Unable to read the DOCX resume"
        ) from exc


def extract_resume_text(
    file_content: bytes,
    file_type: str,
) -> str:
    if file_type == "pdf":
        text = extract_pdf_text(file_content)

    elif file_type == "docx":
        text = extract_docx_text(file_content)

    else:
        raise ResumeParsingError(
            "Unsupported resume file type"
        )

    cleaned_text = text.strip()

    if not cleaned_text:
        raise ResumeParsingError(
            "No extractable text found in resume"
        )

    return cleaned_text