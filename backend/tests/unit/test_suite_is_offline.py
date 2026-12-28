"""The suite must not reach other hosts, whatever network the machine running it has."""

import errno
import socket

import pytest

from backend.tests.conftest import TEST_PG_URL


@pytest.mark.skipif(TEST_PG_URL is not None, reason="The PostgreSQL suite runs with the network untouched")
def test_other_hosts_are_unreachable():
    with pytest.raises(socket.gaierror, match="tests do not resolve external names"):
        socket.getaddrinfo("example.com", 443)
    with socket.socket() as sock, pytest.raises(OSError) as refused:
        sock.connect(("192.0.2.1", 80))
    assert refused.value.errno == errno.ENETUNREACH
