#!/bin/sh
cd "$(dirname "$0")" || exit 1
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3,10))' 2>/dev/null; then
    echo "Install Python 3.10 or later from https://www.python.org/downloads/ or your package manager."
    exit 1
fi
exec python3 -B cuebook.py
