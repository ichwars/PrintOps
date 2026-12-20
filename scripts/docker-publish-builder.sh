#!/bin/bash

PUBLISH_BUILDER_CREATED=false
PUBLISH_BUILDER_DIR=

validate_publish_tag() {
    if ! [[ "$1" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]]; then
        printf 'Invalid Docker image tag.\n' >&2
        return 1
    fi
}

create_publish_builder() {
    local cpu_count=$1
    local buildkit_image='docker.io/moby/buildkit:v0.35.2@sha256:806a47f64ca083ba5729962932a9a5221cce2caf09948e20e671161835091f0c'

    PUBLISH_BUILDER_DIR=$(mktemp -d "${TMPDIR:-/tmp}/printops-publish.XXXXXXXXXX") || return
    BUILDER_NAME="printops-publish-$(printf '%s' "${PUBLISH_BUILDER_DIR##*.}" | tr '[:upper:]' '[:lower:]')"
    printf '[worker.oci]\n  max-parallelism = %s\n' "$cpu_count" > "$PUBLISH_BUILDER_DIR/buildkitd.toml"
    docker buildx create \
        --name "$BUILDER_NAME" \
        --driver docker-container \
        --driver-opt "image=$buildkit_image" \
        --driver-opt network=bridge \
        --driver-opt "env.BUILDKIT_STEP_LOG_MAX_SIZE=10000000" \
        --buildkitd-flags "--oci-worker-gc=false --oci-worker-net=bridge" \
        --buildkitd-config "$PUBLISH_BUILDER_DIR/buildkitd.toml" || return
    PUBLISH_BUILDER_CREATED=true
}

cleanup_publish_builder() {
    if [ "${PUBLISH_BUILDER_CREATED:-false}" = true ]; then
        docker buildx rm "$BUILDER_NAME" >/dev/null || true
    fi
    if [ -n "${PUBLISH_BUILDER_DIR:-}" ]; then
        rm -f -- "$PUBLISH_BUILDER_DIR/buildkitd.toml"
        rmdir -- "$PUBLISH_BUILDER_DIR"
    fi
}

wait_for_publish_builds() {
    local pid build_failed=0
    for pid in "$@"; do
        wait "$pid" || build_failed=1
    done
    return "$build_failed"
}
