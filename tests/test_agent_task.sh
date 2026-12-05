#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
python3 "$root/tests/test_agent_task.py" -q
python3 "$root/tests/test_plan_cli.py" -q
python3 "$root/tests/test_cockpit_launch.py" -q
