#!/bin/sh

cd frontend || exit 1
out_dir=$(mktemp -d) || exit 1
trap 'rm -rf "$out_dir"' EXIT

# Low-memory hosts must not hold several heaps at once; larger ones can overlap
# the static checks. Tests always run alone so load cannot time them out.
if node -e 'process.exit(require("os").totalmem() >= 15 * 2 ** 30 ? 0 : 1)'; then
    npm run typecheck >"$out_dir/typecheck.log" 2>&1 &
    typecheck_pid=$!
    npm run lint >"$out_dir/lint.log" 2>&1 &
    lint_pid=$!
    wait "$typecheck_pid"
    typecheck_rc=$?
    wait "$lint_pid"
    lint_rc=$?
    cat "$out_dir/typecheck.log" "$out_dir/lint.log"
else
    npm run typecheck
    typecheck_rc=$?
    npm run lint
    lint_rc=$?
fi
npm run test:run
test_rc=$?
npm run build -- --outDir "$out_dir/build"
build_rc=$?

if [ "$typecheck_rc" -ne 0 ] || [ "$lint_rc" -ne 0 ] || [ "$test_rc" -ne 0 ] || [ "$build_rc" -ne 0 ]; then
    echo "FAILED: typecheck=$typecheck_rc lint=$lint_rc tests=$test_rc build=$build_rc"
    exit 1
fi
