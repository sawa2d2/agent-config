#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
exec python3 -m unittest -q gbatch_watch_recovery.Recovery.test_conflict_delivery
