#!/bin/bash
set -eu
echo "Retired verifier entry point" >&2
exit 1
umask 077
cd "$(dirname "$0")"
python -I -B seal.py
