"""
PDF to Image converter utility using pdf2image.
Converts schedule PDFs one page at a time with bounded DPI and page count.
"""

import gc
import os
import tempfile
import uuid
from typing import Iterator, List

DEFAULT_PDF_DPI = 150
MAX_PDF_PAGES = 5


class PdfPageLimitError(ValueError):
    """Raised when an uploaded PDF exceeds MAX_PDF_PAGES."""


def iter_pdf_page_images(
    pdf_path: str,
    output_dir: str = None,
    dpi: int = DEFAULT_PDF_DPI,
    max_pages: int = MAX_PDF_PAGES,
) -> Iterator[str]:
    """
    Yields one temporary PNG file path at a time for each PDF page, cleaning up
    every temporary page file as soon as the caller moves to the next page.
    """
    if not os.path.exists(pdf_path):
        raise FileNotFoundError(f"PDF file not found at: {pdf_path}")

    if output_dir is None:
        output_dir = tempfile.gettempdir()
    os.makedirs(output_dir, exist_ok=True)

    try:
        from pdf2image import convert_from_path
    except ImportError as exc:
        raise RuntimeError(
            "pdf2image library is required to process PDF schedules. Install poppler and pdf2image."
        ) from exc

    poppler_path = os.environ.get('POPPLER_PATH', '').strip() or None
    poppler_kwargs = {'poppler_path': poppler_path} if poppler_path else {}

    try:
        from pdf2image import pdfinfo_from_path
        info = pdfinfo_from_path(pdf_path, **poppler_kwargs)
        total_pages = int(info.get("Pages", 0)) if isinstance(info, dict) else 0
    except Exception:
        total_pages = 0

    if total_pages > max_pages:
        raise PdfPageLimitError(
            f"PDF has {total_pages} pages; maximum supported for OCR is {max_pages} pages."
        )

    base_name = os.path.splitext(os.path.basename(pdf_path))[0]
    run_id = uuid.uuid4().hex[:8]
    page_limit = total_pages if total_pages > 0 else max_pages + 1

    for page_num in range(1, page_limit + 1):
        try:
            pages = convert_from_path(
                pdf_path,
                dpi=dpi,
                first_page=page_num,
                last_page=page_num,
                **poppler_kwargs,
            )
        except PdfPageLimitError:
            raise
        except Exception as exc:
            # With a known page count, a failed page must not give a partial timetable.
            if page_num == 1 or total_pages > 0:
                raise RuntimeError(f"Failed to convert PDF page {page_num}: {exc}") from exc
            break

        if not pages:
            break

        if page_num > max_pages:
            for p in pages:
                try:
                    p.close()
                except Exception:
                    pass
            del pages
            raise PdfPageLimitError(
                f"PDF exceeds maximum supported limit of {max_pages} pages for OCR."
            )

        out_file = os.path.join(output_dir, f"{base_name}_{run_id}_page_{page_num}.png")
        try:
            page = pages[0]
            try:
                page.save(out_file, 'PNG')
            finally:
                try:
                    page.close()
                except Exception:
                    pass
            del pages
            gc.collect()
            yield out_file
        finally:
            if os.path.exists(out_file):
                try:
                    os.remove(out_file)
                except OSError:
                    pass
            gc.collect()


def pdf_to_images(
    pdf_path: str,
    output_dir: str = None,
    dpi: int = DEFAULT_PDF_DPI,
    max_pages: int = MAX_PDF_PAGES,
) -> List[str]:
    """
    Converts each page of a PDF file into a PNG image one page at a time.
    Caller is responsible for removing the returned temporary PNG files.
    """
    if not os.path.exists(pdf_path):
        raise FileNotFoundError(f"PDF file not found at: {pdf_path}")

    if output_dir is None:
        output_dir = tempfile.gettempdir()
    os.makedirs(output_dir, exist_ok=True)

    try:
        from pdf2image import convert_from_path
    except ImportError as exc:
        raise RuntimeError(
            "pdf2image library is required to process PDF schedules. Install poppler and pdf2image."
        ) from exc

    poppler_path = os.environ.get('POPPLER_PATH', '').strip() or None
    poppler_kwargs = {'poppler_path': poppler_path} if poppler_path else {}

    try:
        from pdf2image import pdfinfo_from_path
        info = pdfinfo_from_path(pdf_path, **poppler_kwargs)
        total_pages = int(info.get("Pages", 0)) if isinstance(info, dict) else 0
    except Exception:
        total_pages = 0

    if total_pages > max_pages:
        raise PdfPageLimitError(
            f"PDF has {total_pages} pages; maximum supported for OCR is {max_pages} pages."
        )

    base_name = os.path.splitext(os.path.basename(pdf_path))[0]
    run_id = uuid.uuid4().hex[:8]
    image_paths: List[str] = []
    page_limit = total_pages if total_pages > 0 else max_pages + 1

    try:
        for page_num in range(1, page_limit + 1):
            try:
                pages = convert_from_path(
                    pdf_path,
                    dpi=dpi,
                    first_page=page_num,
                    last_page=page_num,
                    **poppler_kwargs,
                )
            except Exception as exc:
                if page_num == 1:
                    raise RuntimeError(f"Failed to convert PDF to images: {exc}") from exc
                break

            if not pages:
                break

            if page_num > max_pages:
                for p in pages:
                    try:
                        p.close()
                    except Exception:
                        pass
                del pages
                raise PdfPageLimitError(
                    f"PDF exceeds maximum supported limit of {max_pages} pages for OCR."
                )

            out_file = os.path.join(output_dir, f"{base_name}_{run_id}_page_{page_num}.png")
            page = pages[0]
            try:
                page.save(out_file, 'PNG')
            finally:
                try:
                    page.close()
                except Exception:
                    pass
            del pages
            gc.collect()
            image_paths.append(out_file)

        return image_paths
    except Exception:
        for p in image_paths:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        raise

