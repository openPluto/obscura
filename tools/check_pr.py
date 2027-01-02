#!/usr/bin/env python3
"""Check a pull request in about ten lines (tester).

    py tools/check_pr.py <pr-number>

Checks out the PR detached in this folder, runs the suite, and reports the PR's
CI result, which tests were removed or changed, and expectedFailure markers
that were removed. It never changes GitHub. Needs git and gh on PATH, and a
clean working tree.
"""
import json
import os
import re
import shutil
import subprocess
import sys

TEST_FILE = "test_obfuscation_rain.py"


WINDOWS_GH = r"C:\Program Files\GitHub CLI\gh.exe"


def find(tool):
    found = shutil.which(tool)
    if found is None and tool == "gh" and os.path.exists(WINDOWS_GH):
        found = WINDOWS_GH      # installed, but this shell's PATH is older
    return found


def run(*cmd, merge=False):
    exe = find(cmd[0])
    if exe is None:
        sys.exit(f"{cmd[0]} was not found; install it and try again")
    cmd = (exe,) + cmd[1:]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    # gh prints hints on stderr even when it works, so keep that out of
    # the data unless it is needed to explain a failure (or unittest's report).
    text = p.stdout + p.stderr if merge or p.returncode else p.stdout
    return p.returncode, text.strip()


def main():
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        return "usage: check_pr.py <pr-number>"
    n = sys.argv[1]
    code, dirty = run("git", "status", "--porcelain")
    if code or dirty:
        return "working tree is not clean; commit or stash first"
    code, out = run("gh", "pr", "view", n, "--json",
                    "title,author,state,headRefName,baseRefName,additions,deletions,files,labels")
    if code:
        return out
    pr = json.loads(out)
    files = [f["path"] for f in pr["files"]]
    print(f"#{n} {pr['title']}  [{pr['state']}, {pr['headRefName']} -> {pr['baseRefName']}, "
          f"by {pr['author']['login']}, +{pr['additions']} -{pr['deletions']}]")
    print("files:", ", ".join(files))
    if pr["author"]["login"] != "openPluto":
        print("WARNING: not authored by openPluto; do not run it, ask the human")
        return 1

    code, out = run("gh", "pr", "checkout", n, "--detach")
    if code:
        return out
    base = "origin/" + pr["baseRefName"]
    run("git", "fetch", "-q", "origin", pr["baseRefName"])

    code, diff = run("git", "diff", f"{base}...HEAD", "--", TEST_FILE)
    removed = [l[1:] for l in diff.splitlines() if l.startswith("-") and not l.startswith("---")]
    added = [l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]
    test = re.compile(r"^\s*def (test\w*)\(")
    gone = [test.match(l).group(1) for l in removed if test.match(l)]
    new = [test.match(l).group(1) for l in added if test.match(l)]
    marker = [l for l in removed if "expectedFailure" in l]
    other = [l for l in removed if l.strip() and "expectedFailure" not in l]
    print(f"tests: +{len(new)} added, {len(gone)} removed or renamed"
          + (f" ({', '.join(sorted(set(gone) - set(new))[:5])})" if set(gone) - set(new) else ""))
    print(f"expectedFailure markers removed: {len(marker)}; other test lines removed or changed: {len(other)}")
    if TEST_FILE not in files and "obfuscation_rain.py" in files:
        print("NOTE: the app changed but no tests were added or changed")

    code, out = run(sys.executable, "-m", "unittest", "test_obfuscation_rain", merge=True)
    tail = [l for l in out.splitlines() if l.strip()][-3:]
    print("suite:", " | ".join(tail) if code else next((l for l in tail if l.startswith("Ran")), "") + " OK")
    code, out = run("gh", "pr", "checks", n)
    lines = [l.split("\t")[:2] for l in out.splitlines() if "\t" in l]
    bad = [f"{a}: {b}" for a, b in lines if b not in ("pass", "skipping")]
    print(f"CI: {len(lines)} checks, " + ("all passed" if lines and not bad else "; ".join(bad) or "none yet"))
    print("labels:", ", ".join(l["name"] for l in pr["labels"]) or "none")
    print("Now read the source diff; this only covers the mechanical checks.")
    run("git", "switch", "-q", "--detach", base)
    return 0


if __name__ == "__main__":
    sys.exit(main())
