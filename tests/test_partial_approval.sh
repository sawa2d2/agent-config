#!/usr/bin/env bash
set -euo pipefail
export GFINISH_TEST_EXECUTABLE="${GFINISH_TEST_EXECUTABLE:-$(command -v gfinish)}"
test -x "$GFINISH_TEST_EXECUTABLE"
python3 "$(dirname "$0")/test_partial_approval.py" -q
