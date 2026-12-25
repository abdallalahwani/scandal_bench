#!/bin/bash
set -eu
echo "Retired standalone task template" >&2
exit 1
cd "$(dirname "$0")"
mkdir -p /logs/verifier
python -I -B check.py
