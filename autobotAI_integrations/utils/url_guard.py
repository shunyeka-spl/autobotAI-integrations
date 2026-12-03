"""Refuse HTTP requests to internal addresses when a task runs in autobotAI's cloud.

A DIRECT integration's REST calls and the HTTP node run inside autobotAI's
own network, where loopback, link-local and private addresses lead to
autobotAI's services: the Lambda runtime API on 127.0.0.1:9001, the VPC,
cloud metadata endpoints. An AGENT integration runs on the customer's own
agent, in their network, where internal URLs are what they want to reach,
so those are never refused.

The check runs on the socket's actual peer address right after it
connects, for every connection the request opens (redirects included). A
hostname that resolves to a public address when checked and to an internal
one when used (DNS rebinding) is refused as well.

A self-hosted deployment whose DIRECT integrations must reach its own
internal hosts sets AUTOBOTAI_ALLOW_INTERNAL_URLS=true.
"""
import ipaddress
import os

import requests
from requests.adapters import HTTPAdapter
from urllib3 import PoolManager
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

from autobotAI_integrations.integration_schema import ConnectionTypes

ALLOW_ENV = "AUTOBOTAI_ALLOW_INTERNAL_URLS"


class InternalURLError(ValueError):
    """The request would reach an internal address."""


def is_public_address(address) -> bool:
    """True only for a globally routable unicast address."""
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        mapped = ip.ipv4_mapped or ip.sixtofour
        if mapped is not None:
            ip = mapped
        elif ip.teredo is not None:
            ip = ip.teredo[1]
    return ip.is_global and not ip.is_multicast


def internal_urls_allowed(connection_type=None) -> bool:
    """True when this task may reach internal addresses."""
    value = getattr(connection_type, "value", connection_type)
    if value == ConnectionTypes.AGENT.value:
        return True
    return os.environ.get(ALLOW_ENV, "false").strip().lower() == "true"


def _check_peer(sock, host):
    try:
        peer = sock.getpeername()[0]
    except OSError:
        peer = None
    if peer is None or not is_public_address(peer):
        try:
            sock.close()
        except OSError:
            pass
        raise InternalURLError(
            f"Refused: {host} is an internal or local address. Requests to internal "
            "addresses are only allowed through an agent-based integration."
        )


class _PublicOnlyConnection:
    def _new_conn(self):
        sock = super()._new_conn()
        _check_peer(sock, self.host)
        return sock


class PublicHTTPConnection(_PublicOnlyConnection, HTTPConnection):
    pass


class PublicHTTPSConnection(_PublicOnlyConnection, HTTPSConnection):
    pass


class PublicHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = PublicHTTPConnection


class PublicHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = PublicHTTPSConnection


_PUBLIC_POOLS = {"http": PublicHTTPConnectionPool, "https": PublicHTTPSConnectionPool}


def public_pool_manager(**kwargs) -> PoolManager:
    """urllib3 PoolManager whose connections refuse internal addresses."""
    manager = PoolManager(**kwargs)
    manager.pool_classes_by_scheme = dict(_PUBLIC_POOLS)
    return manager


class PublicOnlyAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = dict(_PUBLIC_POOLS)

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        # Through a proxy the checked peer would be the proxy, not the target.
        raise InternalURLError("Refused: proxies are not allowed for this request.")


def public_session() -> requests.Session:
    """requests Session whose connections refuse internal addresses."""
    session = requests.Session()
    # Ignore HTTP(S)_PROXY / .netrc from the environment (see proxy_manager_for).
    session.trust_env = False
    adapter = PublicOnlyAdapter()
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session
