"""
Measure OCR accuracy, time and memory against a hand-typed answer file. No database or network.

    python ocr_evaluate.py timetable.jpg truth.csv --trip incoming

truth.csv columns: bus_code,time,stops   (stops separated by commas, one row per bus)
"""

import argparse
import csv
import resource
import time
import unicodedata

from ocr.pdf_converter import iter_pdf_page_images
from ocr.row_parser import parse_rows, parse_time, split_stops
from ocr.table_ocr import read_pages


def _same(value):
    return ''.join(unicodedata.normalize('NFC', value).split()).replace('‌', '').casefold()


def score(routes, truth, trip):
    """Compare parsed routes with truth rows, in order."""
    result = {'routes_found': len(routes), 'routes_expected': len(truth), 'codes': 0, 'times': 0,
              'stops': 0, 'stops_total': 0, 'wrong_fields': 0, 'wrong_without_flag': 0}
    for route, expected in zip(routes, truth):
        flags = route['review_flags']
        code_ok = route['bus_code'] == expected['bus_code'].strip().upper()
        time_ok = route['departure_time'] == parse_time(expected['time'], trip)[0]
        wanted = [_same(s) for s in split_stops(expected['stops'])]
        found = [_same(s) for s in route['stops']]
        result['codes'] += code_ok
        result['times'] += time_ok
        result['stops'] += sum(min(found.count(s), wanted.count(s)) for s in set(wanted))
        result['stops_total'] += len(wanted)
        for ok, words in ((code_ok, ('code',)), (time_ok, ('time',)), (found == wanted, ('route', 'stop'))):
            if not ok:
                result['wrong_fields'] += 1
                result['wrong_without_flag'] += not any(w in f for f in flags for w in words)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('file')
    parser.add_argument('truth')
    parser.add_argument('--trip', choices=['incoming', 'outgoing'], default='incoming')
    args = parser.parse_args()
    with open(args.truth, encoding='utf-8-sig', newline='') as handle:
        truth = list(csv.DictReader(handle))
    started = time.monotonic()
    if args.file.lower().endswith('.pdf'):
        rows = read_pages(iter_pdf_page_images(args.file, dpi=220))
    else:
        rows = read_pages([args.file])
    wall = time.monotonic() - started
    routes = parse_rows(rows, args.trip, 'engineering')
    r = score(routes, truth, args.trip)
    me, children = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    print(f"routes {r['routes_found']}/{r['routes_expected']}  codes {r['codes']}  times {r['times']}  "
          f"stops {r['stops']}/{r['stops_total']}  wrong fields {r['wrong_fields']} "
          f"(without a flag: {r['wrong_without_flag']})")
    cpu = me.ru_utime + me.ru_stime + children.ru_utime + children.ru_stime
    print(f"time {wall:.1f} s  CPU {cpu:.1f} s  peak memory: Python {me.ru_maxrss // 1024} MB, "
          f"largest child process {children.ru_maxrss // 1024} MB")


if __name__ == '__main__':
    main()
