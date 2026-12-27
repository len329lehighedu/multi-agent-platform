#!/bin/sh
# Start the platform:  ./run.sh      (options go through: ./run.sh --check, ./run.sh --port 8090)
# Finds a Python that is new enough, whatever it is called on this computer; run.py does the rest.
cd "$(dirname "$0")" || exit 1

for python in python3.14 python3.13 python3.12 python3 python; do
    if command -v "$python" >/dev/null 2>&1 && "$python" -c 'import sys; sys.exit(sys.version_info < (3, 12))' >/dev/null 2>&1; then
        exec "$python" run.py "$@"
    fi
done

echo "Python 3.12 or newer is needed and was not found on this computer."
echo "Install it from https://www.python.org/downloads/ and run ./run.sh again."
exit 1
