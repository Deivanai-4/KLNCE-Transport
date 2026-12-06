"""
Local OCR check for real timetables. No database, network or Flask app is used.

    python ocr_local_test.py timetable.jpg --trip incoming
"""

import argparse
import json
import time

from ocr.pdf_converter import iter_pdf_page_images
from ocr.row_parser import parse_rows
from ocr.table_ocr import read_timetable


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file')
    parser.add_argument('--trip', choices=['incoming', 'outgoing'], default='incoming')
    args = parser.parse_args()
    started = time.monotonic()
    if args.file.lower().endswith('.pdf'):
        rows = [row for page in iter_pdf_page_images(args.file, dpi=220) for row in read_timetable(page)]
    else:
        rows = read_timetable(args.file)
    routes = parse_rows(rows, args.trip, 'both')
    print(json.dumps(routes, ensure_ascii=False, indent=2))
    print(f'{len(routes)} routes in {time.monotonic() - started:.1f} s')


if __name__ == '__main__':
    main()
