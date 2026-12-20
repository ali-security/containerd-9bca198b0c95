#!/usr/bin/env python3
"""Print a test summary and every skipped test with its reason.

Sealed-build CI helper (not part of upstream containerd). Reads, from the
directory given as argv[1]:
  * gotestsum JSON files (*-gotest.json)        -> go unit/integration suites
  * cri-integration-output.txt (go test -v)    -> CRI integration suite
  * critest JUnit reports (report/, critestreport/) -> cri-tools critest
argv[2] is the repository root, used to show the guarding source line for a
bare t.Skip() that carries no message.
"""
import glob
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

MODULE = "github.com/containerd/containerd"
LOC_RE = re.compile(r"^\s+([\w.\-]+\.go):(\d+):\s?(.*)$")
NOISE = ("=== RUN", "=== PAUSE", "=== CONT", "=== NAME", "--- SKIP", "--- PASS", "--- FAIL")

ws = sys.argv[1]
repo = sys.argv[2]
totals = {"passed": 0, "failed": 0, "skipped": 0}
skips = []


def src_reason(pkg, fname, line):
    """Reason for a bare t.Skip(): the condition that guards it."""
    rel = pkg[len(MODULE):].lstrip("/") if pkg.startswith(MODULE) else ""
    path = os.path.join(repo, rel, fname)
    if not os.path.exists(path):
        hits = glob.glob(os.path.join(repo, "**", fname), recursive=True)
        path = hits[0] if hits else ""
    if not path:
        return "bare t.Skip() (%s:%s)" % (fname, line)
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    n = int(line) - 1
    for i in range(n - 1, max(n - 4, -1), -1):
        s = lines[i].strip()
        if s.startswith("if ") or s.startswith("} else if") or s.startswith("case "):
            return "bare t.Skip() guarded by `%s` (%s:%s)" % (s.rstrip(" {"), fname, line)
    return "bare t.Skip(): `%s` (%s:%s)" % (lines[n].strip(), fname, line)


def reason_from_output(pkg, out_lines):
    msg = None
    for raw in out_lines:
        line = raw.rstrip("\r\n")
        if not line.strip() or line.strip().startswith(NOISE):
            continue
        m = LOC_RE.match(line)
        if m:
            fname, ln, text = m.groups()
            if text.strip():
                msg = "%s (%s:%s)" % (text.strip(), fname, ln)
                note = os.environ.get("SEAL_NO_CRIU_NOTE", "")
                if note and "criu" in text:
                    msg += " -- " + note
            else:
                msg = src_reason(pkg, fname, ln)
        elif msg is None:
            msg = line.strip()
    return msg or "no reason printed"


# go test -json via gotestsum
for jf in sorted(glob.glob(os.path.join(ws, "*-gotest.json"))):
    outputs, counts = {}, {"pass": 0, "fail": 0, "skip": 0}
    with open(jf, encoding="utf-8", errors="replace") as f:
        for raw in f:
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            test = ev.get("Test")
            if not test:
                continue
            key = (ev.get("Package", ""), test)
            act = ev.get("Action")
            if act == "output":
                outputs.setdefault(key, []).append(ev.get("Output", ""))
            elif act in counts:
                counts[act] += 1
                if act == "skip":
                    skips.append((os.path.basename(jf), "%s %s" % (key[0], test),
                                  reason_from_output(key[0], outputs.get(key, []))))
    print("SUITE %s: %d tests, %d passed, %d failed, %d skipped" % (
        os.path.basename(jf), sum(counts.values()), counts["pass"], counts["fail"], counts["skip"]))
    totals["passed"] += counts["pass"]
    totals["failed"] += counts["fail"]
    totals["skipped"] += counts["skip"]

# cri-integration (plain go test -v output)
cri = os.path.join(ws, "cri-integration-output.txt")
if os.path.exists(cri):
    msgs, cur, counts = {}, None, {"PASS": 0, "FAIL": 0, "SKIP": 0}
    with open(cri, encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\r\n")
            m = re.match(r"^=== (?:RUN|CONT|NAME|PAUSE)\s+(\S+)", line)
            if m:
                cur = m.group(1)
                continue
            m = re.match(r"^\s*--- (PASS|FAIL|SKIP): (\S+)", line)
            if m:
                counts[m.group(1)] += 1
                if m.group(1) == "SKIP":
                    skips.append(("cri-integration", m.group(2),
                                  reason_from_output(MODULE + "/integration", msgs.get(m.group(2), []))))
                continue
            if cur and LOC_RE.match(line):
                msgs.setdefault(cur, []).append(line)
    print("SUITE cri-integration: %d tests, %d passed, %d failed, %d skipped" % (
        sum(counts.values()), counts["PASS"], counts["FAIL"], counts["SKIP"]))
    totals["passed"] += counts["PASS"]
    totals["failed"] += counts["FAIL"]
    totals["skipped"] += counts["SKIP"]

# critest console output (critest skips specs matching "benchmark" unless run with -benchmark)
co = os.path.join(ws, "critest-output.txt")
if os.path.exists(co):
    with open(co, encoding="utf-8", errors="replace") as f:
        text = re.sub(r"\x1b\[[0-9;]*m", "", f.read())
    m = re.findall(r"Ran (\d+) of (\d+) Specs", text)
    if m:
        ran, total = int(m[-1][0]), int(m[-1][1])
        res = re.findall(r"(\d+) Passed \| (\d+) Failed \| (\d+) Pending \| (\d+) Skipped", text)
        passed = int(res[-1][0]) if res else ran
        failed = int(res[-1][1]) if res else 0
        print("SUITE critest: %d specs, %d ran, %d passed, %d failed, %d skipped" % (total, ran, passed, failed, total - ran))
        totals["passed"] += passed
        totals["failed"] += failed
        totals["skipped"] += total - ran
        extra = ""
        if "exec with tty=true and stdin=true" in os.environ.get("SEAL_CRITEST_SKIP", ""):
            extra = "; one of them is instead excluded by the upstream ci.yml --ginkgo.skip on windows-2022 'runtime should support exec with tty=true and stdin=true' (flaky, containerd#6652)"
        skips.append(("critest", "%d of %d specs not run" % (total - ran, total),
                      "cri-tools v1.27 critest sets --ginkgo.skip=benchmark unless invoked with -benchmark "
                      "(cmd/critest/cri_test.go), so its benchmark specs are not part of the validation run" + extra))

# critest JUnit
for d in ("report", "critestreport"):
    for xf in sorted(glob.glob(os.path.join(ws, d, "*.xml"))):
        try:
            root = ET.parse(xf).getroot()
        except ET.ParseError:
            continue
        counts = {"passed": 0, "failed": 0, "skipped": 0}
        for tc in root.iter("testcase"):
            name = tc.get("name", "")
            if name.startswith("[SynchronizedBeforeSuite]") or name.startswith("[SynchronizedAfterSuite]") \
                    or name.startswith("[BeforeSuite]") or name.startswith("[AfterSuite]"):
                continue
            sk = tc.find("skipped")
            if sk is not None:
                counts["skipped"] += 1
                msg = (sk.get("message") or "").strip()
                if "benchmark" in name.lower():
                    why = "benchmark spec; critest only runs benchmarks when invoked with -benchmark"
                elif "exec with tty=true and stdin=true" in name:
                    why = "excluded by upstream ci.yml --ginkgo.skip on windows-2022 (flaky, containerd#6652)"
                else:
                    why = msg or "skipped by critest"
                skips.append(("critest " + os.path.basename(xf), name, why))
            elif tc.find("failure") is not None or tc.find("error") is not None:
                counts["failed"] += 1
            else:
                counts["passed"] += 1
        print("SUITE critest %s/%s: %d specs, %d passed, %d failed, %d skipped" % (
            d, os.path.basename(xf), sum(counts.values()), counts["passed"], counts["failed"], counts["skipped"]))
        for k in counts:
            totals[k] += counts[k]

print("")
print("SKIPPED TESTS (%d):" % len(skips))
for suite, name, why in skips:
    print("  SKIP [%s] %s -- %s" % (suite, name, why))
print("")
print("TEST SUMMARY: %d passed, %d failed, %d skipped" % (totals["passed"], totals["failed"], totals["skipped"]))
