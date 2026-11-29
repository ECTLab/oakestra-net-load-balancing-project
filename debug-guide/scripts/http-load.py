#!/usr/bin/env python3
"""Bounded, paced HTTP GET load for debugging, using only the standard library."""
import argparse
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import csv
import json
import math
from pathlib import Path
import time
import urllib.error
import urllib.request

def percentile(values, p):
    if not values: return None
    return sorted(values)[max(0, math.ceil(p * len(values)) - 1)]

def request(url, timeout):
    begin = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            code = response.status
            size = 0
            while chunk := response.read(65536): size += len(chunk)
        error = ''
    except urllib.error.HTTPError as exc:
        code, size, error = exc.code, 0, 'HTTPError'
    except Exception as exc:
        code, size, error = 0, 0, type(exc).__name__
    return (time.time(), code, (time.monotonic() - begin) * 1000, size, error)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--url', required=True)
    p.add_argument('--rps', type=float, default=5)
    p.add_argument('--seconds', type=float, default=60)
    p.add_argument('--concurrency', type=int, default=4)
    p.add_argument('--timeout', type=float, default=10)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    if min(a.rps, a.seconds, a.concurrency, a.timeout) <= 0:
        p.error('Rates, duration, concurrency and timeout must be positive')
    if not a.url.startswith(('http://', 'https://')):
        p.error('An HTTP(S) URL is required')
    a.output.mkdir(parents=True, exist_ok=True)
    rows, pending, issued, skipped = [], set(), 0, 0
    begin = time.monotonic()
    interrupted = False
    try:
        with ThreadPoolExecutor(max_workers=a.concurrency) as pool:
            for index in range(math.ceil(a.rps * a.seconds)):
                delay = begin + index / a.rps - time.monotonic()
                if delay > 0: time.sleep(delay)
                done = {f for f in pending if f.done()}
                for f in done: rows.append(f.result())
                pending -= done
                # Never accumulate an unbounded work queue if a breakpoint
                # pauses the destination. Skipped arrivals are reported.
                if len(pending) >= a.concurrency:
                    skipped += 1
                    continue
                pending.add(pool.submit(request, a.url, a.timeout)); issued += 1
            for f in pending: rows.append(f.result())
    except KeyboardInterrupt:
        interrupted = True
        for f in pending:
            if f.done(): rows.append(f.result())
    if not interrupted:
        remaining = begin + a.seconds - time.monotonic()
        if remaining > 0: time.sleep(remaining)
    elapsed = time.monotonic() - begin
    with (a.output / 'requests.csv').open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['unix_time', 'status', 'latency_ms', 'response_bytes', 'error'])
        writer.writerows(sorted(rows))
    success = [r[2] for r in rows if 200 <= r[1] < 400 and not r[4]]
    summary = {'issued': issued, 'completed': len(rows), 'successful': len(success),
               'failed': len(rows) - len(success), 'skipped_arrivals': skipped,
               'elapsed_seconds': elapsed, 'completed_rps': len(rows) / elapsed,
               'p50_success_ms': percentile(success, .50), 'p95_success_ms': percentile(success, .95),
               'p99_success_ms': percentile(success, .99), 'interrupted': interrupted}
    (a.output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2), flush=True)

if __name__ == '__main__': main()
