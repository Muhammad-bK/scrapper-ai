# T-103 · Address rules

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-001 |
| Requirements | SEC-2, SEC-3 |
| Design | SDD 6.2 (steps 3, 4, 8), 6.3 |
| Size | Medium |
| Network | No |

## Goal

Decide, with plain functions and no network call of their own, whether a URL may be fetched and which address to connect to.

## Files

- Create: `src/netguard.py`, `tests/test_netguard.py`

## Build

```python
class Target(BaseModel):
    scheme: str          # "http" or "https"
    host: str            # lower case
    port: int            # 80 or 443
    path_and_query: str  # starts with "/"

def parse_target(url: str) -> Target: ...
def host_allowed(host: str, allowed_hosts: list[str]) -> bool: ...
def is_public_ip(ip: str) -> bool: ...
def resolve_public(host: str, port: int, resolver=socket.getaddrinfo) -> str: ...
def pinned_url(target: Target, ip: str) -> str: ...
```

- `parse_target` raises `ValueError` with a short plain reason when: the scheme is not `http` or `https`; the URL has a user name or password; the host is empty; the port is given and is not 80 for `http` or 443 for `https`; the host is itself an IP address. An empty path becomes `/`. The fragment is dropped.
- `host_allowed` is an exact match after lower-casing both sides. A trailing dot on the host is removed first. No wildcard, no sub-domain matching.
- `is_public_ip` uses the `ipaddress` module. It returns `False` when the address is private, loopback, link-local, multicast, reserved or unspecified, when it is in `100.64.0.0/10`, and when it is an IPv6 address that maps or embeds an IPv4 address that is itself not public. Text that is not an IP address returns `False`.
- `resolve_public` calls `resolver(host, port, type=socket.SOCK_STREAM)`. It raises `ValueError` if the lookup fails, returns nothing, or returns **any** address that is not public. Otherwise it returns the first IPv4 address, or the first IPv6 address if there is no IPv4.
- `pinned_url` builds `<scheme>://<ip><path_and_query>`. An IPv6 address goes in square brackets.

## Tests

`parse_target`:
- `https://Careers.Example.org/jobs?p=2#top` gives host `careers.example.org`, port 443, path `/jobs?p=2`.
- These raise `ValueError`: `ftp://a.example/`, `https://user:pw@a.example/`, `https://a.example:8443/`, `https://127.0.0.1/`, `https://[::1]/`, `file:///etc/passwd`, `https:///x`.

`host_allowed`:
- `("A.example.", ["a.example"])` is true. `("sub.a.example", ["a.example"])` is false. `("a.example.evil.test", ["a.example"])` is false.

`is_public_ip`, one assertion each:
- False: `127.0.0.1`, `10.1.2.3`, `172.16.0.1`, `192.168.1.1`, `169.254.169.254`, `100.64.0.1`, `0.0.0.0`, `224.0.0.1`, `::1`, `fe80::1`, `fc00::1`, `::ffff:10.0.0.1`, `not-an-ip`.
- True: `93.184.216.34`, `2606:2800:220:1:248:1893:25c8:1946`.

`resolve_public`, with a fake resolver:
- One public IPv4 address: returns it.
- One public and one private address: raises.
- Only a public IPv6 address: returns it.
- The resolver raises `socket.gaierror`: raises `ValueError`.

`pinned_url`:
- IPv4 gives `https://93.184.216.34/jobs?p=2`. IPv6 gives the address in brackets.

## Done when

- [ ] `uv run pytest tests/test_netguard.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] The module imports no HTTP library

## Not in this ticket

- Making a request (T-106)
- robots.txt (T-104)
