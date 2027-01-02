"""Render an isolated Pull Compose overlay on stdout. No Docker or network access."""
import argparse
import ipaddress
import json
import re
from pathlib import Path


def render(subnet, receiver, agents, port):
    net = ipaddress.IPv4Network(subnet)
    ip = ipaddress.IPv4Address(receiver)
    allowed = ipaddress.IPv4Network(agents)
    if not any(net.subnet_of(ipaddress.IPv4Network(block))
               for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Subnet harus privat RFC 1918.")
    if net.prefixlen > 29 or ip not in net or ip in (net[0], net[1], net[-1]):
        raise ValueError("Gunakan subnet /29 atau lebih luas dan IP receiver yang tersedia.")
    if not allowed.subnet_of(net) or ip in allowed or not 1 <= port <= 65535:
        raise ValueError("Periksa CIDR agen, pemisahan receiver, dan port.")
    if allowed.num_addresses <= sum(x in allowed for x in (net[0], net[1], net[-1])):
        raise ValueError("Tidak ada alamat agen yang tersedia.")
    template = Path(__file__).resolve().parents[1] / "compose.pull-lab.yaml"
    data = template.read_text(encoding="utf-8")
    substitutions = (
        ("192.168.250.20", str(ip), 3),
        ("192.168.250.0/28", str(allowed), 2),
        ("192.168.250.0/24", str(net), 1),
        ('"dynamic_ports":[6556]', '"dynamic_ports":' + json.dumps([port]), 1),
    )
    for old, _, count in substitutions:
        if data.count(old) != count:
            raise ValueError("Templat Compose berubah. Periksa kembali profil lab.")
    # Replace against the original template only. A valid agent range may
    # equal the old lab subnet; it must not be mistaken for a template marker.
    replacements = {old: new for old, new, _ in substitutions}
    markers = re.compile("|".join(re.escape(old) for old in replacements))
    return markers.sub(lambda match: replacements[match.group()], data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("subnet")
    parser.add_argument("receiver")
    parser.add_argument("agents")
    parser.add_argument("--port", type=int, default=6556)
    args = parser.parse_args()
    try:
        print(render(**vars(args)), end="")
    except ValueError as error:
        parser.error(str(error))
