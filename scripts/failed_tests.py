"""Turn a unittest log into GitHub annotations, so a failure on another system can be read without its full log.

Usage: python scripts/failed_tests.py suite.log
"""
import re
import sys

SHOWN = 9  # GitHub keeps ten errors per step


def failures(log):
    """(heading, last lines) of every failed test in a unittest log."""
    blocks = re.split(r"^=+\n(?=(?:FAIL|ERROR): )", log.replace("\r\n", "\n"), flags=re.M)[1:]
    out = []
    for block in blocks:
        heading, _, rest = block.partition("\n")
        body = re.split(r"^-{60,}\nRan ", rest, flags=re.M)[0]
        out.append((heading, "\n".join(body.strip().splitlines()[-25:])))
    return out


def annotation(title, text):
    escape = lambda s: s.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    return "::error title=%s::%s" % (escape(title).replace(":", "%3A").replace(",", "%2C"), escape(text)[:3500])


def report(log):
    """The names of all failed tests, then one example of each different error, most frequent first."""
    found = failures(log)
    if not found:
        return [annotation("no failed test named", log[-3000:])]
    kinds = {}
    for heading, body in found:
        # Paths and numbers differ between two tests that fail for the same reason.
        reason = re.sub(r"\d+|[0-9a-f]{8,}|'[^']*'", "", (body.splitlines() or [""])[-1])[:80]
        kinds.setdefault(reason, []).append((heading, body))
    names = "\n".join(re.sub(r" \(\w+\.(\w+)\.\w+\)", r" (\1)", heading)[:110] for heading, _ in found)
    examples = sorted(kinds.values(), key=len, reverse=True)[:SHOWN]
    return [annotation("%d failed" % len(found), names)] + [
        annotation("%s (and %d more like it)" % (same[0][0][:90], len(same) - 1), same[0][1]) for same in examples]


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8", errors="replace") as handle:
        print("\n".join(report(handle.read())))
