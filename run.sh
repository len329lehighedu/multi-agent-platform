#!/bin/sh
# Start the platform:  ./run.sh      (options go through: ./run.sh --check, ./run.sh --port 8090)
# Finds a Python that fits, whatever it is called on this computer; run.py does the rest.
cd "$(dirname "$0")" || exit 1

for python in python3.14 python3.13 python3.12 python3 python; do
    if command -v "$python" >/dev/null 2>&1 && "$python" -c 'import sys; sys.exit(not (3, 12) <= sys.version_info[:2] <= (3, 14))' >/dev/null 2>&1; then
        exec "$python" run.py "$@"
    fi
done

echo "Python 3.12, 3.13 or 3.14 is needed and was not found on this computer. Python 3.15 is too new: numpy is not ready for it."
echo "Install Python 3.14 from https://www.python.org/downloads/ and run ./run.sh again."
exit 1
