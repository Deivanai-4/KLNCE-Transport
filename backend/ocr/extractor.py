"""
Shared OCR errors and the one-job-at-a-time guard. The OCR engine is ocr.table_ocr (Tesseract).
"""

import threading
from contextlib import contextmanager

_ocr_execution_semaphore = threading.Semaphore(1)


class OcrConcurrencyBusyError(RuntimeError):
    """Raised when another OCR job is already running in this worker."""


class OcrEngineUnavailableError(RuntimeError):
    """Raised when no server OCR engine could process the uploaded document."""


@contextmanager
def ocr_execution_slot():
    """Allow at most one OCR operation to execute at a time."""
    acquired = _ocr_execution_semaphore.acquire(blocking=False)
    if not acquired:
        raise OcrConcurrencyBusyError(
            "Another timetable OCR extraction is already in progress. Please wait a moment and try again."
        )
    try:
        yield
    finally:
        _ocr_execution_semaphore.release()
