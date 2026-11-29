#!/usr/bin/env python3
"""Restricted HTTPS JSON-RPC transport for OTB development."""

import http.client
import ipaddress
import json
import socket
import ssl
from urllib.parse import urlsplit


MAX_RESPONSE = 16384
TIMEOUT = 4


def public_addresses(host, port):
    results = socket.getaddrinfo(
        host, port, type=socket.SOCK_STREAM
    )

    addresses = []

    for result in results:
        address = result[4][0]
        ip = ipaddress.ip_address(address)

        if not ip.is_global:
            raise ValueError("RPC resolves to a non-public address")

        if address not in addresses:
            addresses.append(address)

    if not addresses:
        raise ValueError("No usable RPC addresses")

    return addresses


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, hostname, port, address):
        super().__init__(
            hostname,
            port=port,
            timeout=TIMEOUT,
            context=ssl.create_default_context()
        )
        self.pinned_address = address

    def connect(self):
        sock = socket.create_connection(
            (self.pinned_address, self.port),
            timeout=self.timeout
        )

        try:
            self.sock = self._context.wrap_socket(
                sock, server_hostname=self.host
            )
        except Exception:
            sock.close()
            raise


def query_rpc(endpoint, method, params):
    if method not in ("eth_blockNumber", "eth_getBlockByNumber"):
        raise ValueError("Unsupported RPC method")

    if method == "eth_blockNumber" and params != []:
        raise ValueError("Invalid block-number parameters")

    if method == "eth_getBlockByNumber":
        if (
            not isinstance(params, list)
            or len(params) != 2
            or not isinstance(params[0], str)
            or not params[0].startswith("0x")
            or not 1 <= len(params[0][2:]) <= 16
            or any(c not in "0123456789abcdef"
                   for c in params[0][2:])
            or params[1] is not False
        ):
            raise ValueError("Invalid block query")

    parsed = urlsplit(endpoint)

    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise ValueError("Invalid RPC endpoint")

    port = parsed.port or 443
    host = parsed.hostname

    if any(ord(char) < 33 or ord(char) == 127
           for char in endpoint):
        raise ValueError("Invalid endpoint characters")

    addresses = public_addresses(host, port)

    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    body = json.dumps({
        "jsonrpc": "2.0",
        "method": method,
        "params": params,
        "id": 1
    }).encode("utf-8")

    connection = PinnedHTTPSConnection(
        host, port, addresses[0]
    )

    try:
        connection.request(
            "POST",
            path,
            body=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Connection": "close"
            }
        )

        response = connection.getresponse()

        if response.status != 200:
            raise ValueError("RPC returned HTTP error")

        payload = response.read(MAX_RESPONSE + 1)

        if len(payload) > MAX_RESPONSE:
            raise ValueError("RPC response too large")

        return json.loads(payload)

    finally:
        connection.close()



def query_block_number(endpoint):
    return query_rpc(endpoint, "eth_blockNumber", [])


def query_block(endpoint, height):
    if type(height) is not int or height < 0 or height >= 2**64:
        raise ValueError("Invalid block height")

    return query_rpc(
        endpoint,
        "eth_getBlockByNumber",
        [hex(height), False]
    )
