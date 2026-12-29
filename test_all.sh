#!/bin/bash
# Runs every local check the host can, one after the other (tests use all cores).
# Exit codes: 0 everything ran and passed, 1 a check failed,
# 77 nothing failed but the Docker tests did not run.

cd "$(dirname "$0")" || exit 1

./test_frontend.sh || exit 1
./test_backend.sh --full || exit 1
./test_docker.sh
docker_rc=$?
[ "$docker_rc" -eq 0 ] || [ "$docker_rc" -eq 77 ] || exit 1
./test_security.sh --full || exit 1

echo ""
echo "Frontend, backend and security checks: no failures (skipped scans are listed above)."
if [ "$docker_rc" -eq 77 ]; then
    echo "Docker tests: SKIPPED, not passed (no usable Docker). Exit code 77."
    exit 77
fi
echo "Docker tests: passed."
