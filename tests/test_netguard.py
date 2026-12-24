import ast
import socket
from pathlib import Path

import pytest

from src.netguard import Target, host_allowed, is_public_ip, parse_target, pinned_url, resolve_public

# --- parse_target -------------------------------------------------------------------------------


def test_parse_target_normalises_host_port_and_drops_fragment() -> None:
    target = parse_target("https://Careers.Example.org/jobs?p=2#top")
    assert target.scheme == "https"
    assert target.host == "careers.example.org"
    assert target.port == 443
    assert target.path_and_query == "/jobs?p=2"


def test_parse_target_http_defaults_to_port_80() -> None:
    target = parse_target("http://a.example/x")
    assert (target.scheme, target.port, target.path_and_query) == ("http", 80, "/x")


@pytest.mark.parametrize(
    ("url", "path_and_query"),
    [
        ("https://a.example", "/"),
        ("https://a.example#top", "/"),
        ("https://a.example?q=1", "/?q=1"),
        ("https://a.example/?", "/"),
    ],
)
def test_parse_target_empty_path_becomes_slash(url: str, path_and_query: str) -> None:
    assert parse_target(url).path_and_query == path_and_query


@pytest.mark.parametrize(
    "url",
    ["https://a.example:443/", "http://a.example:80/", "HTTPS://A.EXAMPLE/", "https://a.example:/"],
)
def test_parse_target_accepts_default_ports_and_upper_case(url: str) -> None:
    target = parse_target(url)
    assert target.host == "a.example"
    assert target.port in (80, 443)


@pytest.mark.parametrize(
    "host", ["1e100.example", "123.example", "jobs-eu.a.example", "xn--bcher-kva.example"]
)
def test_parse_target_accepts_names_with_digits_and_punycode(host: str) -> None:
    assert parse_target(f"https://{host}/").host == host


def test_parse_target_removes_trailing_dot() -> None:
    assert parse_target("https://a.example./").host == "a.example"


@pytest.mark.parametrize(
    "url",
    [
        # From the ticket.
        "ftp://a.example/",
        "https://user:pw@a.example/",
        "https://a.example:8443/",
        "https://127.0.0.1/",
        "https://[::1]/",
        "file:///etc/passwd",
        "https:///x",
        # Scheme.
        "//a.example/",
        "a.example/jobs",
        "javascript:alert(1)",
        "gopher://a.example/",
        # User name or password in any form.
        "https://user@a.example/",
        "https://@a.example/",
        "https://:pw@a.example/",
        "https://a.example\\@evil.test/",
        # Ports.
        "http://a.example:443/",
        "https://a.example:80/",
        "https://a.example:0/",
        "https://a.example:99999/",
        "https://a.example:abc/",
        # IP literals in every spelling a resolver accepts.
        "https://127.0.0.1./",
        "https://[::ffff:127.0.0.1]/",
        "https://[fe80::1%25eth0]/",
        "https://2130706433/",
        "https://127.1/",
        "https://0x7f.0.0.1/",
        "https://0x7f000001/",
        "https://0177.0.0.1/",
        "https://93.184.216.34/",
        # Empty or malformed hosts.
        "https://./",
        "https://:443/",
        "https://a..example/",
        "https://a.exa_mple!/",
        "https://bücher.example/",
        "https://" + "a" * 64 + ".example/",
        "https://" + ".".join(["a" * 60] * 5) + "/",
        # Spaces and control characters, which the URL parser would quietly remove.
        "https://a.exa\nmple/",
        "https://a.example/\tjobs",
        "https://a.example/ jobs",
        " https://a.example/",
        "https://a.example/\x00",
        "https://a.example/\x7f",
        # Broken brackets.
        "https://[::1/",
    ],
)
def test_parse_target_refuses(url: str) -> None:
    with pytest.raises(ValueError):
        parse_target(url)


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("ftp://a.example/", "scheme"),
        ("https://user:pw@a.example/", "user name or password"),
        ("https:///x", "empty"),
        ("https://a.example:8443/", "port must be 443"),
        ("http://a.example:443/", "port must be 80"),
        ("https://127.0.0.1/", "IP address"),
        ("https://[::1]/", "IP address"),
    ],
)
def test_parse_target_reason_is_plain(url: str, reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        parse_target(url)


def test_target_is_immutable() -> None:
    target = parse_target("https://a.example/")
    with pytest.raises(ValueError):
        target.host = "evil.test"  # type: ignore[misc]


# --- host_allowed -------------------------------------------------------------------------------


def test_host_allowed_ignores_case_and_trailing_dot() -> None:
    assert host_allowed("A.example.", ["a.example"]) is True


def test_host_allowed_refuses_sub_domain() -> None:
    assert host_allowed("sub.a.example", ["a.example"]) is False


def test_host_allowed_refuses_look_alike_suffix() -> None:
    assert host_allowed("a.example.evil.test", ["a.example"]) is False


@pytest.mark.parametrize(
    ("host", "allowed", "expected"),
    [
        ("a.example", ["A.Example"], True),
        ("a.example", ["a.example."], True),
        ("a.example", ["b.example", "a.example"], True),
        ("a.example", [], False),
        ("a.example", ["*.example"], False),
        ("a.example", ["*"], False),
        ("example", ["a.example"], False),
        ("xa.example", ["a.example"], False),
        ("a.example.", ["a.example.."], False),
        ("a.example..", ["a.example"], False),
        ("", [""], False),
        (".", ["."], False),
        (".", [""], False),
    ],
)
def test_host_allowed_is_exact(host: str, allowed: list[str], expected: bool) -> None:
    assert host_allowed(host, allowed) is expected


# --- is_public_ip -------------------------------------------------------------------------------


def test_loopback_v4_is_not_public() -> None:
    assert is_public_ip("127.0.0.1") is False


def test_private_10_is_not_public() -> None:
    assert is_public_ip("10.1.2.3") is False


def test_private_172_is_not_public() -> None:
    assert is_public_ip("172.16.0.1") is False


def test_private_192_is_not_public() -> None:
    assert is_public_ip("192.168.1.1") is False


def test_link_local_metadata_address_is_not_public() -> None:
    assert is_public_ip("169.254.169.254") is False


def test_shared_address_space_is_not_public() -> None:
    assert is_public_ip("100.64.0.1") is False


def test_unspecified_v4_is_not_public() -> None:
    assert is_public_ip("0.0.0.0") is False


def test_multicast_v4_is_not_public() -> None:
    assert is_public_ip("224.0.0.1") is False


def test_loopback_v6_is_not_public() -> None:
    assert is_public_ip("::1") is False


def test_link_local_v6_is_not_public() -> None:
    assert is_public_ip("fe80::1") is False


def test_unique_local_v6_is_not_public() -> None:
    assert is_public_ip("fc00::1") is False


def test_v4_mapped_private_is_not_public() -> None:
    assert is_public_ip("::ffff:10.0.0.1") is False


def test_text_is_not_an_ip() -> None:
    assert is_public_ip("not-an-ip") is False


def test_public_v4_is_public() -> None:
    assert is_public_ip("93.184.216.34") is True


def test_public_v6_is_public() -> None:
    assert is_public_ip("2606:2800:220:1:248:1893:25c8:1946") is True


@pytest.mark.parametrize(
    "ip",
    [
        # IPv4 ranges beyond the ticket's list.
        "0.1.2.3",
        "100.127.255.254",
        "127.255.255.255",
        "169.254.0.1",
        "172.31.255.255",
        "192.0.0.1",
        "192.0.2.1",
        "198.18.0.1",
        "198.51.100.1",
        "203.0.113.1",
        "239.255.255.250",
        "240.0.0.1",
        "255.255.255.255",
        # IPv6 ranges.
        "::",
        "fd12:3456::1",
        "fec0::1",
        "ff02::1",
        "2001:db8::1",
        "fe80::1%eth0",
        "2606:2800:220:1:248:1893:25c8:1946%1",
        # IPv6 that carries a non-public IPv4 address.
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "::ffff:100.64.0.1",
        "::ffff:0.0.0.0",
        "::127.0.0.1",
        "::10.0.0.1",
        "2002:7f00:1::1",
        "2002:a9fe:a9fe::1",
        "64:ff9b::7f00:1",
        "64:ff9b::a9fe:a9fe",
        "64:ff9b:1::a00:1",
        "2001:0:4136:e378:8000:63bf:f5ff:fffe",
        # Not an IP address, or not in the strict form.
        "",
        " 93.184.216.34",
        "93.184.216.34 ",
        "93.184.216.034",
        "2130706433",
        "127.1",
        "0x7f.0.0.1",
        "[::1]",
        "localhost",
        "a.example",
    ],
)
def test_more_addresses_are_not_public(ip: str) -> None:
    assert is_public_ip(ip) is False


@pytest.mark.parametrize("value", [None, 2130706433, 1572395042, b"93.184.216.34"])
def test_non_text_is_not_public(value: object) -> None:
    assert is_public_ip(value) is False  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "ip",
    ["8.8.8.8", "1.1.1.1", "::ffff:93.184.216.34", "2a00:1450:4001:80b::200e"],
)
def test_more_addresses_are_public_or_wrap_a_public_one(ip: str) -> None:
    assert is_public_ip(ip) is True


# --- resolve_public -----------------------------------------------------------------------------


def _entry(ip: str) -> tuple:
    if ":" in ip:
        return (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (ip, 443, 0, 0))
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))


def _resolver_for(*ips: str, calls: list | None = None):
    def resolver(host: str, port: int, **kwargs: object) -> list[tuple]:
        if calls is not None:
            calls.append((host, port, kwargs))
        return [_entry(ip) for ip in ips]

    return resolver


def test_resolve_public_returns_the_one_public_v4() -> None:
    assert resolve_public("a.example", 443, resolver=_resolver_for("93.184.216.34")) == "93.184.216.34"


def test_resolve_public_refuses_when_any_address_is_private() -> None:
    with pytest.raises(ValueError):
        resolve_public("a.example", 443, resolver=_resolver_for("93.184.216.34", "10.0.0.1"))


def test_resolve_public_returns_a_lone_public_v6() -> None:
    ip = "2606:2800:220:1:248:1893:25c8:1946"
    assert resolve_public("a.example", 443, resolver=_resolver_for(ip)) == ip


def test_resolve_public_turns_lookup_failure_into_value_error() -> None:
    def failing(host: str, port: int, **kwargs: object) -> list:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    with pytest.raises(ValueError):
        resolve_public("a.example", 443, resolver=failing)


def test_resolve_public_asks_for_stream_sockets_with_host_and_port() -> None:
    calls: list = []
    resolve_public("a.example", 80, resolver=_resolver_for("93.184.216.34", calls=calls))
    assert calls == [("a.example", 80, {"type": socket.SOCK_STREAM})]


def test_resolve_public_prefers_v4_even_when_v6_comes_first() -> None:
    resolver = _resolver_for("2606:2800:220:1:248:1893:25c8:1946", "93.184.216.34", "8.8.8.8")
    assert resolve_public("a.example", 443, resolver=resolver) == "93.184.216.34"


def test_resolve_public_returns_first_v6_when_there_is_no_v4() -> None:
    resolver = _resolver_for("2606:2800:220:1:248:1893:25c8:1946", "2a00:1450:4001:80b::200e")
    assert resolve_public("a.example", 443, resolver=resolver) == "2606:2800:220:1:248:1893:25c8:1946"


@pytest.mark.parametrize(
    "ips",
    [
        ("10.0.0.1", "93.184.216.34"),  # private first
        ("93.184.216.34", "8.8.8.8", "127.0.0.1"),  # private last
        ("93.184.216.34", "::1"),
        ("93.184.216.34", "::ffff:192.168.1.1"),
        ("2606:2800:220:1:248:1893:25c8:1946", "fe80::1"),
        ("169.254.169.254",),
        ("100.64.0.1",),
        ("0.0.0.0",),
    ],
)
def test_resolve_public_refuses_any_non_public_address(ips: tuple[str, ...]) -> None:
    with pytest.raises(ValueError):
        resolve_public("a.example", 443, resolver=_resolver_for(*ips))


@pytest.mark.parametrize("answer", [[], None, ()])
def test_resolve_public_refuses_an_empty_answer(answer: object) -> None:
    with pytest.raises(ValueError):
        resolve_public("a.example", 443, resolver=lambda host, port, **kwargs: answer)


@pytest.mark.parametrize(
    "error",
    [
        socket.gaierror(socket.EAI_AGAIN, "Temporary failure"),
        socket.herror("lookup failed"),
        TimeoutError("timed out"),
        OSError("network down"),
        UnicodeError("label too long"),
    ],
)
def test_resolve_public_turns_every_lookup_error_into_value_error(error: Exception) -> None:
    def failing(host: str, port: int, **kwargs: object) -> list:
        raise error

    with pytest.raises(ValueError):
        resolve_public("a.example", 443, resolver=failing)


def test_resolve_public_refuses_an_unknown_address_family() -> None:
    answer = [(socket.AF_UNIX, socket.SOCK_STREAM, 0, "", "93.184.216.34")]
    with pytest.raises(ValueError):
        resolve_public("a.example", 443, resolver=lambda host, port, **kwargs: answer)


def test_resolve_public_refuses_a_non_text_address() -> None:
    answer = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (1572395042, 443))]
    with pytest.raises(ValueError):
        resolve_public("a.example", 443, resolver=lambda host, port, **kwargs: answer)


def test_resolve_public_default_resolver_is_getaddrinfo() -> None:
    import inspect

    assert inspect.signature(resolve_public).parameters["resolver"].default is socket.getaddrinfo


# --- pinned_url ---------------------------------------------------------------------------------


def test_pinned_url_v4() -> None:
    target = parse_target("https://careers.example.org/jobs?p=2#top")
    assert pinned_url(target, "93.184.216.34") == "https://93.184.216.34/jobs?p=2"


def test_pinned_url_v6_uses_brackets() -> None:
    target = parse_target("https://careers.example.org/jobs?p=2")
    ip = "2606:2800:220:1:248:1893:25c8:1946"
    assert pinned_url(target, ip) == f"https://[{ip}]/jobs?p=2"


def test_pinned_url_keeps_scheme_and_root_path() -> None:
    target = Target(scheme="http", host="a.example", port=80, path_and_query="/")
    assert pinned_url(target, "93.184.216.34") == "http://93.184.216.34/"


@pytest.mark.parametrize("ip", ["a.example", "[::1]", "", "93.184.216.34:443"])
def test_pinned_url_refuses_text_that_is_not_an_ip(ip: str) -> None:
    with pytest.raises(ValueError):
        pinned_url(Target(scheme="https", host="a.example", port=443, path_and_query="/"), ip)


# --- module rules -------------------------------------------------------------------------------


def test_netguard_imports_no_http_library() -> None:
    source = Path(__file__).resolve().parents[1] / "src" / "netguard.py"
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source.read_text())):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden = {"httpx", "requests", "urllib.request", "http.client", "urllib3", "aiohttp"}
    assert not imported & forbidden
    assert not any(name.split(".")[0] in {"httpx", "requests", "urllib3", "aiohttp"} for name in imported)
