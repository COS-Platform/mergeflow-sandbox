#!/usr/bin/env python3
"""Touched-only test selection for ci-v2.yml (a copy of vetagent-corp's, itself fleet-skills #1014's / COS-platform
#2375's; only SUITES, GUARDS, WORKFLOW_SUITE and TEST_FILE differ) (owner ruling, 2026-12-28: a PR's CI takes 10 minutes,
HARD; touched tests only, no full run ever). Stdlib only.

  ci_select.py scope --base SHA [--out FILE]      -> unit=true|false, unit_tests=<paths>|NONE
  ci_select.py filter --cwd DIR [--ext .py] ORIG  -> the selected files under ORIG; exit 3 = none (ci_pick.sh skips)

SUITES: one, `unit` (the repo-root test_*.py files, unittest). ALWAYS_RUN, so `test` reports on every PR.

MAPPING, changed file -> tests (no mapping => nothing beyond lint, never the full suite):
  1. a changed test file inside the suite's test roots runs itself;
  2. a changed source file `.../<stem>.<ext>` runs the tests whose FILE NAME holds <stem> (- and _ alike);
  3. failing that, the tests whose TEXT names <stem> as a word, smallest files first, at most GREP_CAP of them;
  4. a changed workflow `.github/workflows/<x>.yml` maps only to the py tests that name `<x>.yml` or read the workflow
     folder (tests/test_ci_lane.py, tests/test_nightly_lane.py);
  5. conftest.py, fixtures, README and other non-code files map to nothing.
Per suite at most SUITE_CAP files. GUARDS[suite] run whenever that suite runs, added AFTER the cap, never counted
toward "every test".
"""
import argparse
import fnmatch
import os
import re
import subprocess
import sys

SUITE_CAP = 12
GREP_CAP = 6
TEST_FILE = re.compile(r"(^test_.*\.py$|_test\.py$|\.test\.(mjs|js|ts|tsx)$|\.spec\.ts$)")
CODE_EXT = {".py", ".sh", ".js", ".mjs", ".jsx", ".ts", ".tsx", ".mts", ".json", ".css", ".html", ""}
NO_MAP = {"conftest", "__init__", "readme", "package", "package-lock", "requirements", "index", "pin"}

# name -> (paths regex: the suite runs only when the diff matches it, test roots (dirs or files), lint_only)
SUITES = {
    "unit": (r"^(?!\.github/workflows/)", ["."], True),
}
WORKFLOW_SUITE = None   # no test here reads a workflow

GUARDS = {
    "unit": ("tests/test_ci_select.py",),   # this selector, ci_pick.sh and ci-v2.yml's wiring
}
ALWAYS_RUN = {"unit"}
ALL_GUARDS = tuple(g for gs in GUARDS.values() for g in gs)


def is_test(path):
    return bool(TEST_FILE.search(os.path.basename(path))) and "/node_modules/" not in path


def tests_under(roots):
    out = set()
    for root in roots:
        for r in (sorted(d for d in _glob_dirs(root)) if any(c in root for c in "*?[") else [root]):
            if os.path.isfile(r):
                if is_test(r):
                    out.add(r)
                continue
            for dp, dns, fns in os.walk(r):
                dns[:] = [d for d in dns if d not in ("node_modules", ".git", "__pycache__", "fixtures", "test-fixtures")]
                for f in fns:
                    p = os.path.join(dp, f)
                    if is_test(p):
                        out.add(os.path.normpath(p))
    return out


def _glob_dirs(pattern):
    head = pattern.split("*", 1)[0].rstrip("/") or "."
    for dp, dns, _ in os.walk(head):
        for d in dns:
            p = os.path.join(dp, d)
            if fnmatch.fnmatch(p, pattern):
                yield p


def norm(s):
    return s.lower().replace("-", "_")


def word_re(stem):
    alts = {re.escape(stem), re.escape(stem.replace("_", "-")), re.escape(stem.replace("-", "_"))}
    return re.compile(r"(?<![\w-])(" + "|".join(sorted(alts)) + r")(?![\w-])")


def text_of(p, cache={}):
    if p not in cache:
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                cache[p] = fh.read()
        except OSError:
            cache[p] = ""
    return cache[p]


def select(changed, suites=SUITES, guards=GUARDS, always=ALWAYS_RUN):
    """-> {suite: (run: bool, tests: [paths], total: int, why: [str])}"""
    res = {}
    for name, (rx, roots, lint_only) in suites.items():
        rxc = re.compile(rx)
        hits = [f for f in changed if rxc.search(f)]
        if not hits and name not in always:
            res[name] = (False, [], 0, [])
            continue
        all_tests = tests_under(roots)
        mine = list(guards.get(name, ()))   # the suite's guards, whatever the diff; outside the cap below
        direct, by_name, by_text, why = [], [], [], []
        for f in hits:
            base = os.path.basename(f)
            stem, ext = os.path.splitext(base)
            if f.startswith(".github/workflows/"):
                if name != WORKFLOW_SUITE:
                    why.append(f"{f}: workflow file, maps to no test (lint/guard steps only)")
                    continue
                for t in sorted(all_tests):
                    tx = text_of(t)
                    if base in tx or "github/workflows" in tx or '"workflows"' in tx:
                        by_text.append(t)
                why.append(f"{f}: the CI-wiring tests")
                continue
            if f in all_tests:
                if os.path.exists(f):
                    direct.append(f)
                    why.append(f"{f}: changed test")
                else:
                    why.append(f"{f}: deleted test")
                continue
            if norm(stem) in NO_MAP or ext.lower() not in CODE_EXT or "/fixtures/" in f:
                why.append(f"{f}: no mapping (support/non-code file)")
                continue
            n = norm(stem)
            named = sorted(t for t in all_tests if n in norm(os.path.basename(t)))
            if named:
                by_name += named
                why.append(f"{f}: by name -> {len(named)}")
                continue
            wr = word_re(stem)
            texted = sorted((t for t in all_tests if wr.search(text_of(t))), key=lambda t: (os.path.getsize(t), t))
            if texted:
                by_text += texted[:GREP_CAP]
                why.append(f"{f}: by text -> {min(len(texted), GREP_CAP)} of {len(texted)}")
            else:
                why.append(f"{f}: no mapping")
        if not hits:
            why.append(f"no {name} path changed: {name} runs anyway (ALWAYS_RUN) for its guards and lint")
        picked = []
        for t in direct + by_name + by_text:
            if t not in picked and t not in mine:
                picked.append(t)
        if len(picked) > SUITE_CAP:
            why.append(f"capped {len(picked)} -> {SUITE_CAP}")
            picked = picked[:SUITE_CAP]
        if mine:   # AFTER the cap: the cap never drops a guard
            why.append(f"guards (always, uncapped): {len(mine)}")
            picked += mine
        run = bool(picked) or lint_only or name in always
        res[name] = (run, picked, len(all_tests - set(mine)), why)
    return res


def full_suite_violations(res, guards=ALL_GUARDS):
    # total counts the suite's NON-guard tests (select()); the guards always run, so they never count toward "every test"
    return [n for n, (run, picked, total, _) in res.items()
            if run and total > 3 and len([t for t in picked if t not in guards]) >= total]


def cmd_scope(a):
    subprocess.run(["git", "fetch", "-q", "--depth=1", "origin", a.base], check=True)
    out = subprocess.run(["git", "diff", "--no-renames", "--name-only", a.base, "HEAD"], check=True,
                         capture_output=True, text=True).stdout.split()
    print(f"changed files: {len(out)}")
    if not out:   # a diff we cannot read must not read as "nothing to test"
        print(f"::error::empty diff between {a.base} and HEAD — refusing to call it docs-only")
        return 1
    res = select(out, {a.suite: SUITES[a.suite]} if a.suite else SUITES)
    lines = []
    for name, (run, picked, total, why) in res.items():
        lines.append(f"{name}={'true' if run else 'false'}")
        # NONE for an empty selection (lint/guard steps only). filter reads NONE and '' alike as nothing selected
        #   (exit 3): a lost scope output therefore skips the selected steps; the guards run regardless.
        lines.append(f"{name}_tests={' '.join(picked) or 'NONE'}")
        if why:
            print(f"::group::{name}: run={run} tests={len(picked)}/{total}")
            for w in why:
                print("  " + w)
            for t in picked:
                print("  RUN " + t)
            print("::endgroup::")
    bad = full_suite_violations(res)
    if bad:
        for n in bad:
            print(f"::error title=⛔ FULL SUITE SELECTED ON A PR::{n} selected every one of its tests. "
                  f"A PR or merge group may never run a full suite (owner ruling, 2026-12-28): split the PR or fix the mapping.")
        return 1
    if a.out:
        with open(a.out, "a") as fh:
            fh.write("\n".join(lines) + "\n")
    else:
        print("\n".join(lines))
    return 0


def cmd_filter(a):
    sel = os.environ.get("SEL", "").strip()
    if sel == "NONE":
        sel = ""
    if sel == "ALL":
        print(" ".join(a.orig))
        return 0
    cwd = os.path.normpath(a.cwd)
    keep = []
    for p in sel.split():
        p = os.path.normpath(p)
        if a.ext and os.path.splitext(p)[1] not in a.ext:
            continue
        for o in a.orig:
            full = os.path.normpath(os.path.join(cwd, o))
            if p == full or full == "." or p.startswith(full.rstrip("/") + "/"):
                keep.append(os.path.relpath(p, cwd))
                break
    if not keep:
        print(f"nothing selected under {cwd}: {' '.join(a.orig)}", file=sys.stderr)
        return 3
    print(" ".join(keep))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scope")
    s.add_argument("--base", required=True)
    s.add_argument("--out")
    s.add_argument("--suite", choices=sorted(SUITES), help="only this suite (a workflow that selects for itself)")
    f = sub.add_parser("filter")
    f.add_argument("--cwd", default=".")
    f.add_argument("--ext", action="append", help="keep only these extensions (e.g. .py for a pytest step)")
    f.add_argument("orig", nargs="+")
    a = ap.parse_args(argv)
    return cmd_scope(a) if a.cmd == "scope" else cmd_filter(a)


if __name__ == "__main__":
    sys.exit(main())
