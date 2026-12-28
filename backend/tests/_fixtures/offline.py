"""Keep the suite on this machine: no TCP connection and no name resolution may leave it.

Datagram sockets are exempt: the app uses UDP "connects" to learn its own interface
address (network_utils, certificate, ssdp_server), and those send nothing to a peer.
Tests that expect a specific hostname→IP mapping must patch ``getaddrinfo`` themselves;
this fixture fails resolution for every external name.
"""

import errno
import ipaddress
import socket

_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex
_getaddrinfo = socket.getaddrinfo


def _is_local(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host.rstrip(".").lower() == "localhost"
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback or address.is_unspecified


def _leaves_machine(sock: socket.socket, address) -> bool:
    # Datagram "connects" send nothing and are used to look up the own interface address.
    return (
        sock.family in (socket.AF_INET, socket.AF_INET6)
        and sock.type & socket.SOCK_STREAM
        and not _is_local(address[0])
    )


def _offline_connect(sock: socket.socket, address):
    if _leaves_machine(sock, address):
        raise OSError(errno.ENETUNREACH, "tests must not open connections to other hosts")
    return _connect(sock, address)


def _offline_connect_ex(sock: socket.socket, address):
    if _leaves_machine(sock, address):
        return errno.ENETUNREACH
    return _connect_ex(sock, address)


def _offline_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):  # noqa: A002
    name = host.decode() if isinstance(host, bytes) else host
    if name and not _is_local(name):
        try:
            ipaddress.ip_address(name)
        except ValueError:
            raise socket.gaierror(socket.EAI_NONAME, "tests do not resolve external names") from None
    return _getaddrinfo(host, port, family, type, proto, flags)


def go_offline() -> None:
    socket.socket.connect = _offline_connect
    socket.socket.connect_ex = _offline_connect_ex
    socket.getaddrinfo = _offline_getaddrinfo
