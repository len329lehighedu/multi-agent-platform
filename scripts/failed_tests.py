"""Turn a unittest log into GitHub annotations, so a failure on another system can be read without its full log.

Usage: python scripts/failed_tests.py suite.log
"""
import re
import sys

SHOWN = 9  # GitHub keeps ten errors per step; the first one lists every name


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


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    found = failures(text)
    print(annotation("%d failed" % len(found), "\n".join(h for h, _ in found) or text[-3000:]))
    for heading, body in found[:SHOWN]:
        print(annotation(heading, body))
