"""Dedicated local ALT RPC source for Network Tip verification."""

import http.client
import json

from otb_network_tip_dev import resolve_verified_tip
from otb_rpc_transport_dev import query_block_number, query_block

LOCAL_SOURCE = "otb-alt-local"
LOCAL_PORT = 8145


def local_rpc(method, params):
    if method not in ("eth_blockNumber", "eth_getBlockByNumber"):
        raise ValueError("Unsupported local RPC method")

    if method == "eth_blockNumber" and params != []:
        raise ValueError("Invalid block-number parameters")

    if method == "eth_getBlockByNumber":
        if (
            not isinstance(params, list)
            or len(params) != 2
            or type(params[0]) is not str
            or params[1] is not False
            or not params[0].startswith("0x")
            or not 1 <= len(params[0][2:]) <= 16
            or any(c not in "0123456789abcdef" for c in params[0][2:])
        ):
            raise ValueError("Invalid block-query parameters")

    body = json.dumps({
        "jsonrpc": "2.0",
        "method": method,
        "params": params,
        "id": 1
    })

    conn = http.client.HTTPConnection(
        "127.0.0.1", LOCAL_PORT, timeout=4
    )

    try:
        conn.request(
            "POST", "/", body,
            {"Content-Type": "application/json"}
        )
        response = conn.getresponse()

        if response.status != 200:
            raise ValueError("Local ALT RPC HTTP error")

        data = response.read(16385)

        if len(data) > 16384:
            raise ValueError("Local ALT RPC response too large")

        return json.loads(data)

    finally:
        conn.close()


def resolve_chain_tip(chain, settings,
                      remote_height=query_block_number,
                      remote_block=query_block):
    """Use the private local source only for Altcoinchain."""

    if chain != "alt":
        return resolve_verified_tip(
            chain, settings, remote_height, remote_block
        )

    # Work on a copy; never modify saved Administrator Settings.
    config = {
        "chains": {
            chain: {
                "rpc": list(settings["chains"][chain]["rpc"])
                       + [LOCAL_SOURCE]
            }
        }
    }

    def get_height(endpoint):
        if endpoint == LOCAL_SOURCE:
            return local_rpc("eth_blockNumber", [])
        return remote_height(endpoint)

    def get_block(endpoint, height):
        if endpoint == LOCAL_SOURCE:
            return local_rpc(
                "eth_getBlockByNumber", [hex(height), False]
            )
        return remote_block(endpoint, height)

    return resolve_verified_tip(
        chain, config, get_height, get_block
    )
