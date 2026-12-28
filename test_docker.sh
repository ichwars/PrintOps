#!/bin/bash
#
# Docker Test Suite for PrintOps
# Runs build verification, unit tests, and integration tests in Docker
# Exit codes: 0 passed, 1 failed, 77 not run because Docker is unavailable.
#

set -e

# Configuration
PORT=${PORT:-8000}

# Enable BuildKit for better caching and parallel builds
export DOCKER_BUILDKIT=1
export COMPOSE_DOCKER_CLI_BUILD=1

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Track results
TESTS_PASSED=0
TESTS_FAILED=0
FAILED_TESTS=""

print_header() {
    echo ""
    echo -e "${BLUE}========================================${NC}"
    echo -e "${BLUE}  $1${NC}"
    echo -e "${BLUE}========================================${NC}"
}

print_success() {
    echo -e "${GREEN}✓ $1${NC}"
    TESTS_PASSED=$((TESTS_PASSED + 1))
}

print_failure() {
    echo -e "${RED}✗ $1${NC}"
    TESTS_FAILED=$((TESTS_FAILED + 1))
    FAILED_TESTS="${FAILED_TESTS}\n  - $1"
}

print_info() {
    echo -e "${YELLOW}→ $1${NC}"
}

# Parse arguments
RUN_BUILD=true
RUN_BACKEND=true
RUN_FRONTEND=true
RUN_INTEGRATION=true
FRESH_BUILD=false

while [[ $# -gt 0 ]]; do
    case $1 in
        --build-only)
            RUN_BACKEND=false
            RUN_FRONTEND=false
            RUN_INTEGRATION=false
            shift
            ;;
        --backend-only)
            RUN_BUILD=false
            RUN_FRONTEND=false
            RUN_INTEGRATION=false
            shift
            ;;
        --frontend-only)
            RUN_BUILD=false
            RUN_BACKEND=false
            RUN_INTEGRATION=false
            shift
            ;;
        --integration-only)
            RUN_BUILD=false
            RUN_BACKEND=false
            RUN_FRONTEND=false
            shift
            ;;
        --skip-build)
            RUN_BUILD=false
            shift
            ;;
        --skip-integration)
            RUN_INTEGRATION=false
            shift
            ;;
        --fresh)
            FRESH_BUILD=true
            shift
            ;;
        -h|--help)
            echo "Usage: $0 [OPTIONS]"
            echo ""
            echo "Options:"
            echo "  --build-only        Only run build test"
            echo "  --backend-only      Only run backend tests"
            echo "  --frontend-only     Only run frontend tests"
            echo "  --integration-only  Run the production smoke check and integration pytest suite"
            echo "  --skip-build        Skip build test"
            echo "  --skip-integration  Skip integration tests"
            echo "  --fresh             Force fresh build (no cache)"
            echo "  -h, --help          Show this help"
            exit 0
            ;;
        *)
            echo "Unknown option: $1"
            exit 1
            ;;
    esac
done

# sudo only where the daemon requires it; Docker Desktop never does.
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    DOCKER="docker"
elif command -v docker >/dev/null 2>&1 && [ "$(uname)" = Linux ] && sudo docker info >/dev/null; then
    DOCKER="sudo docker"
else
    echo -e "${YELLOW}SKIPPED: no usable Docker (not installed or daemon not reachable). No Docker tests were run.${NC}"
    exit 77
fi

cleanup() {
    print_info "Cleaning up test containers..."
    $DOCKER compose -f docker-compose.test.yml down -v --remove-orphans 2>/dev/null || true
    $DOCKER compose down -v --remove-orphans 2>/dev/null || true
}

# Cleanup on exit
trap cleanup EXIT

# Set cache flag based on --fresh option
CACHE_FLAG=""
if [ "$FRESH_BUILD" = true ]; then
    CACHE_FLAG="--no-cache"
    print_info "Fresh build enabled (--no-cache)"
fi

print_header "PrintOps Docker Test Suite"

# ============================================
# Pre-build: Build all test images in parallel
# ============================================
print_header "Pre-building Docker Images"

# Determine which images to build
IMAGES_TO_BUILD=""
if [ "$RUN_BACKEND" = true ]; then
    IMAGES_TO_BUILD="$IMAGES_TO_BUILD backend-test"
fi
if [ "$RUN_FRONTEND" = true ]; then
    IMAGES_TO_BUILD="$IMAGES_TO_BUILD frontend-test"
fi
if [ "$RUN_INTEGRATION" = true ]; then
    IMAGES_TO_BUILD="$IMAGES_TO_BUILD integration"
    if [ "$RUN_BACKEND" = false ]; then
        IMAGES_TO_BUILD="$IMAGES_TO_BUILD integration-test-runner"
    fi
fi

if [ -n "$IMAGES_TO_BUILD" ]; then
    print_info "Building test images in parallel:$IMAGES_TO_BUILD"
    if $DOCKER compose -f docker-compose.test.yml build --parallel $CACHE_FLAG $IMAGES_TO_BUILD; then
        print_success "Test images built successfully"
    else
        print_failure "Test image build failed"
        exit 1
    fi
fi

# ============================================
# Test 1: Docker Build (Production Image)
# ============================================
if [ "$RUN_BUILD" = true ]; then
    print_header "Test 1: Docker Build (Production)"
    print_info "Building production Docker image..."

    if $DOCKER build -t printops:test . $CACHE_FLAG --progress=plain; then
        print_success "Production image builds successfully"

        # Verify image has expected labels/structure
        print_info "Verifying image structure..."
        if $DOCKER run --rm printops:test python -c "import backend.app.main; print('Backend imports OK')"; then
            print_success "Backend module imports correctly"
        else
            print_failure "Backend module import failed"
        fi

        if $DOCKER run --rm printops:test test -d /app/static; then
            print_success "Static files directory exists"
        else
            print_failure "Static files directory missing"
        fi
    else
        print_failure "Production image build failed"
    fi
fi

# ============================================
# Test 2: Backend Unit Tests
# ============================================
if [ "$RUN_BACKEND" = true ]; then
    print_header "Test 2: Backend Unit Tests"
    print_info "Running backend tests..."
    if $DOCKER compose -f docker-compose.test.yml run --rm backend-test; then
        print_success "Backend unit tests passed"
    else
        print_failure "Backend unit tests failed"
    fi
fi

# ============================================
# Test 3: Frontend Unit Tests
# ============================================
if [ "$RUN_FRONTEND" = true ]; then
    print_header "Test 3: Frontend Unit Tests"
    print_info "Running frontend tests..."
    if $DOCKER compose -f docker-compose.test.yml run --rm frontend-test; then
        print_success "Frontend unit tests passed"
    else
        print_failure "Frontend unit tests failed"
    fi
fi

# ============================================
# Test 4: Integration Tests
# ============================================
if [ "$RUN_INTEGRATION" = true ]; then
    print_header "Test 4: Integration Tests"
    print_info "Starting application container..."

    if ! $DOCKER compose -f docker-compose.test.yml up --remove-orphans -d --wait --wait-timeout 90 integration; then
        print_failure "Application failed to become healthy"
        $DOCKER compose -f docker-compose.test.yml logs integration
    else
        print_success "Application is healthy"

        if bash tests/docker/assert-running-container.sh printops-integration-test 1000 1000; then
            print_success "Application runtime is non-root with minimal capabilities"
        else
            print_failure "Application runtime privilege check failed"
        fi

        if binding=$($DOCKER compose -f docker-compose.test.yml port integration "$PORT") &&
            python3 tests/docker/check_production_http.py --port "${binding##*:}"; then
            print_success "Production HTTP checks passed"
        else
            print_failure "Production HTTP checks failed"
        fi

        # The backend test image already runs backend/tests/integration/.
        if [ "$RUN_BACKEND" = false ]; then
            if $DOCKER compose -f docker-compose.test.yml run --rm integration-test-runner; then
                print_success "Integration test suite passed"
            else
                print_failure "Integration test suite failed"
            fi
        fi
    fi

    # Cleanup integration containers
    $DOCKER compose -f docker-compose.test.yml down -v
fi

# ============================================
# Summary
# ============================================
print_header "Test Summary"

echo ""
echo -e "Tests Passed: ${GREEN}${TESTS_PASSED}${NC}"
echo -e "Tests Failed: ${RED}${TESTS_FAILED}${NC}"

if [ $TESTS_FAILED -gt 0 ]; then
    echo ""
    echo -e "${RED}Failed tests:${NC}"
    echo -e "$FAILED_TESTS"
    echo ""
    exit 1
else
    echo ""
    echo -e "${GREEN}All tests passed!${NC}"
    echo ""
    exit 0
fi
