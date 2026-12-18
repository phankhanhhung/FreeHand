"""Reproducible offline checks. Run with the harness environment; no registry paths or network needed."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import platform
import sqlite3
import statistics
import time

from freehand import artifacts, knowledge_aliases as aliases, knowledge_alignment as alignment
from freehand import knowledge_store as store, knowledge_views as views

RATE = dict(measure='adoption', value_type='Real', unit='percent', period='pilot', scope=['day', 'night'],
            exclusions=[], formula='100 * successful / eligible')


def checksum(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def fixture(db, size):
    """One document with many definitions, one comparison per additional definition, all pending."""
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    store.initialize(db)
    store.bind(db, 'bench')
    db.execute("INSERT INTO main.namespaces VALUES('bench','rates')")
    db.execute("INSERT INTO main.documents VALUES('bench','rates',1,'fixture.txt','test','test')")
    db.executemany("INSERT INTO main.terms VALUES('bench','concept',?,?,'Trial',NULL)",
                   ((f'c{i}', f'Rate {i}') for i in range(size)))
    encoded = alignment.encode(RATE)
    alignment.save_signatures(db, 'rates', 1, [(f'c{i}', 1, f'Definition {i}', encoded) for i in range(size)])
    sample = dict(k_type='Trial', signature=RATE)
    assessment = json.dumps(alignment.compare(sample, sample))
    db.executemany('INSERT INTO concept_alignments(namespace,lhs,rhs,assessment) VALUES(scope(),1,?,?)',
                   ((i, assessment) for i in range(2, size+1)))
    # Keep the whole returned record comparable, including the timestamp written by SQLite.
    db.execute("UPDATE concept_alignments SET created_at='2026-01-01 00:00:00'")
    db.commit()


def measure(fn, repeat):
    reference = checksum(fn())
    samples = []
    for _ in range(repeat):
        start = time.perf_counter_ns()
        result = fn()
        samples.append((time.perf_counter_ns() - start) / 1e6)
        if checksum(result) != reference:
            raise ValueError('Unstable output during benchmark')
    return dict(median_ms=statistics.median(samples), samples_ms=samples, output_sha256=reference)


def bench(size, repeat):
    with contextlib.closing(sqlite3.connect(':memory:')) as db:
        fixture(db, size)
        one = alignment.queue(db, history=True, key=size-1)
        if len(one) != 1 or one[0]['rhs'] != size:
            raise ValueError('Wrong or missing fixture comparison')
        return dict(signatures=size, pending=size-1,
                    detail=measure(lambda: alignment.queue(db, history=True, key=size-1), repeat),
                    first_page=measure(lambda: views.queue(db, {}, 0), repeat),
                    exact_pair=measure(lambda: alignment.align(db, 1, size, False), repeat))


# Expected roles are local to a single contract, not portable corporate aliases.
CONTRACTS = {
    '02': ('03067b45cb765e7ee0d48332b5c56f68949b6a6a219492410ad2eb0b6cf75e19',
           [('Công ty CP Hạ tầng Vạn Thủy', 'CĐT'), ('Công ty TNHH Xây lắp Trường Giang', 'NT'),
            ('Công ty Tư vấn Đông Á Xanh', 'TVGS')]),
    '04': ('2c161253cd5d44ac259a99e77e3798b634baf41e1e07d55a2a843e8a6e2e1f37',
           [('Công ty Cổ phần Nông sản Vạn Khê Lộc', 'CĐT'), ('Công ty TNHH Xây dựng Phúc Thạch Lâm', None)]),
    '07': ('dc98777caa464234f738d5356736c3d059d8e17a4f38e5bd2d9110eaefc49bba',
           [('Công ty Cổ phần Phát triển Đô thị Nguyệt Giang', 'CĐT'), ('Công ty Cổ phần Thủy công Đức Vân', None),
            ('Công ty TNHH Tư vấn Xây dựng Kim Tâm', 'TVGS')]),
}


# Separate evaluation: never count byte-identical contracts under different dispute numbers twice.
HOLDOUT = {
    '08/d1/de': ('5af1a8427f9a02d2604897c33f0aeef170357c4b1b713c08d2fafd8212b8944f',
                 [('Ban QLDA đầu tư xây dựng huyện Vĩnh Khê', 'Ban'),
                  ('Công ty CP Xây dựng Cầu đường Hưng Thịnh An', None),
                  ('Công ty TNHH Tư vấn Giám sát Đại Lộc Phát', 'TVGS')]),
    '08/d2/de': ('8c74422fac4de0df24b69909be5396e5ca312220cb75b4cc31c2afa2411d90d8',
                 [('Công ty TNHH Nhựa Kỹ thuật Thiên Lam', 'CĐT'),
                  ('Công ty Cổ phần Kết cấu Thép Bảo Khang', 'NT'),
                  ('Công ty TNHH Tư vấn Xây dựng Minh Đạt', 'TVGS')]),
    '08/d4/de': ('b3cfd3d2caa52f4d26bf6192c1ce5f5f934606cb2033e3142859da6f3bf344e7',
                 [('Công ty Cổ phần Cấp nước Thanh Diệp', 'Bên A'),
                  ('Công ty TNHH Xây lắp Minh Khuê', 'Bên B'), ('Công ty Tư vấn Bảo Ngân', None)]),
    '08/d5/de': ('eaf3a8d3ce8850fd480cd7287f27ddcce3b2c0bfa59c11c654c264c64aeec07b',
                 [('Ban Quản lý dự án đầu tư xây dựng huyện Lam Giang', 'Ban'),
                  ('Công ty Cổ phần Xây dựng Cầu đường Trường Phát', 'Nhà thầu'),
                  ('Công ty TNHH Tư vấn Xây dựng Minh Sơn', None)]),
}


def score(expected, found):
    return dict(expected=len(expected), proposed=len(found), correct=len(expected & found),
                missed=sorted(expected-found), extra=sorted(found-expected))


def contract_cases(folder, cases):
    results = {}
    for case, (digest, labels) in cases.items():
        path = folder / f'tranh-chap-{case}' / 'hop-dong-trich.txt'
        with artifacts.open_index(path) as (idx, actual, _):
            if actual != digest:
                raise ValueError(f'Unexpected version of contract {case}')
            names = {artifacts.normalized(name): {i} for i, (name, _) in enumerate(labels)}
            expected = {(i, alias) for i, (_, alias) in enumerate(labels) if alias}
            found = {(i, alias) for i, alias, ev in aliases.scan(idx, names) if ev[2] in ('role', 'definition')}
            results[case] = dict(sha256=actual, **score(expected, found))
    return results


def definitions():
    cases = [('same', {}, 'equivalent'), ('reordered', dict(formula='successful / eligible × 100'), 'equivalent'),
             ('unit', dict(unit='fraction', formula='successful / eligible'), 'convertible'),
             ('counts', dict(formula='100 * successful / recorded'), 'distinct'),
             ('time', dict(period='baseline'), 'distinct'), ('scope', dict(scope=['day']), 'broader'),
             ('superset', dict(scope=['day', 'night', 'weekend']), 'narrower'),
             ('intersect', dict(scope=['night', 'weekend']), 'overlapping'),
             ('no_exclusions', dict(exclusions=None), 'undetermined'),
             ('bad_formula', dict(formula='other()'), 'undetermined')]
    results = {}
    for name, change, expected in cases:
        spec = {k: v for k, v in dict(RATE, **change).items() if v is not None}
        actual = alignment.compare(dict(k_type='Trial', signature=RATE), dict(k_type='Trial', signature=spec))
        results[name] = dict(expected=expected, observed=actual['relation'])
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sizes', type=int, nargs='+', default=[100, 1000, 5000])
    parser.add_argument('--repeat', type=int, default=7)
    parser.add_argument('--datasets', type=Path, help='optional local onto2/datasets checkout')
    args = parser.parse_args()
    if not 1 <= args.repeat <= 100 or any(not 2 <= s <= 50000 for s in args.sizes):
        parser.error('Use 1..100 repetitions and 2..50000 signatures')
    result = dict(python=platform.python_version(), sqlite=sqlite3.sqlite_version, repeat=args.repeat,
                  definitions=definitions(), timings=[bench(n, args.repeat) for n in args.sizes])
    if args.datasets:
        hashes = [x[0] for group in (CONTRACTS, HOLDOUT) for x in group.values()]
        if len(hashes) != len(set(hashes)):
            raise ValueError('Duplicate contract across evaluation cases')
        result['roles'] = contract_cases(args.datasets, CONTRACTS)
        result['holdout'] = contract_cases(args.datasets, HOLDOUT)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
