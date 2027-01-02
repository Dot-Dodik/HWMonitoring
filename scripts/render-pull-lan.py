"""Generate an opt-in Docker Compose override for a shared host IP or dedicated IPvlan test LAN."""
import argparse
import ipaddress
import json
import re
from pathlib import Path

IP = ipaddress.IPv4Address
Network = ipaddress.IPv4Network
PRIVATE = tuple(map(Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def generate(args):
    lan = Network(args.subnet)
    backend = Network(args.backend)
    receiver, gateway = IP(args.receiver), IP(args.gateway)
    if not all(any(n.subnet_of(p) for p in PRIVATE) for n in (lan, backend)):
        raise ValueError("Gunakan subnet privat RFC 1918.")
    if lan.overlaps(backend) or backend.prefixlen != 24 or lan.prefixlen > 29:
        raise ValueError("Backend /24 harus terpisah dari LAN dengan minimal delapan alamat.")
    reserved = {lan[0], lan[-1], gateway, receiver}
    if len(reserved) != 4 or not all(ip in lan for ip in reserved):
        raise ValueError("Receiver dan gateway harus berbeda dan berada di LAN.")
    bridge = Network(args.bridge) if args.bridge else None
    if bridge is not None:
        if (bridge.prefixlen != 24 or not any(bridge.subnet_of(p) for p in PRIVATE)
                or bridge.overlaps(lan) or bridge.overlaps(backend)):
            raise ValueError("Gunakan bridge privat /24 terpisah dari LAN dan backend.")
    elif not re.fullmatch(r"[a-zA-Z0-9_-]{1,15}", args.interface) or args.interface == "lo":
        raise ValueError("Pilih antarmuka LAN yang sudah tersedia.")
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}", args.site):
        raise ValueError("Nama site tidak valid.")
    if not 1 <= args.port <= 65535:
        raise ValueError("Port agen tidak valid.")
    # Split out reserved addresses without accidentally authorizing the original
    # subnet's network and broadcast addresses. /31 and /32 are explicit peers.
    ranges = []
    for value in args.agents:
        block = Network(value)
        if not block.subnet_of(lan):
            raise ValueError("Rentang agen harus berada dalam LAN.")
        if not any(ip in block for ip in reserved):
            ranges.append(block)
            continue
        lo, hi = int(block[0]), int(block[-1])
        if block.prefixlen < 31:
            lo += 1
            hi -= 1
        for stop in sorted({int(ip) for ip in reserved if lo <= int(ip) <= hi} | {hi + 1}):
            if lo < stop:
                ranges.append((lo, stop - 1))
            lo = stop + 1
    # Rust policy excludes the endpoints of every prefix shorter than /31.
    # Restore exactly the two intended edge addresses for each split block.
    cidrs = set()
    for entry in ranges:
        if isinstance(entry, Network):
            cidrs.add(str(entry))
            continue
        lo, hi = entry
        for block in ipaddress.summarize_address_range(IP(lo), IP(hi)):
            cidrs.add(str(block))
            if block.prefixlen < 31:
                cidrs.update((f"{block[0]}/32", f"{block[-1]}/32"))
    if not 1 <= len(cidrs) <= 31:
        raise ValueError("Sesuaikan rentang agen agar menghasilkan 1–31 CIDR.")
    pki = Path(args.pki)
    if not pki.is_absolute() or pki.is_symlink() or "$" in str(pki):
        raise ValueError("Gunakan direktori PKI absolut tanpa symlink.")
    if not pki.is_dir() or pki.stat().st_mode & 0o7777 != 0o700:
        raise ValueError("Direktori PKI harus privat (0700).")
    pins = {}
    for line in Path(args.pins).read_text(encoding="ascii").splitlines():
        key, _, pin = line.partition("=")
        if key in pins or not re.fullmatch("[0-9a-f]{64}", pin):
            raise ValueError("Berkas pin tidak valid.")
        pins[key] = pin
    if set(pins) != {"LAB_CA_PIN", "LAB_POLLER_PIN", "LAB_RECEIVER_PIN"} or len(set(pins.values())) != 3:
        raise ValueError("Diperlukan tiga pin berbeda dari provisioning mTLS.")
    base = dict(site=args.site, ca="/run/pull/ca", ca_pin=pins["LAB_CA_PIN"])
    pull = dict(base, poller="/run/pull/poller", poller_pin=pins["LAB_POLLER_PIN"],
                dynamic_ports=[args.port], dynamic_cidrs=sorted(cidrs))
    enroll = dict(base, leaf="/run/pull/receiver", leaf_pin=pins["LAB_RECEIVER_PIN"],
                  bind=f"{receiver}:8001", private_cidrs=[f"{receiver}/32", *sorted(cidrs)])
    # Only the receiver is published. Never publish the internal HTTP API.
    if bridge is not None:
        local = bridge[10]
        enroll.update(bind=f"{local}:8001", published_ip=str(receiver),
                      private_cidrs=[f"{local}/32", *sorted(cidrs)])
        network = {"driver": "bridge", "ipam": {"config": [
            {"subnet": str(bridge), "ip_range": f"{bridge[128]}/25"}]}}
    else:
        local = receiver
        network = {"driver": "ipvlan", "driver_opts": {
            "parent": args.interface, "ipvlan_mode": "l2"},
            "ipam": {"config": [{"subnet": str(lan), "gateway": str(gateway),
                                 "ip_range": f"{receiver}/32"}]}}
    network["labels"] = {"org.hwmonitoring.lab.owner": "${LAB_OWNER:?}"}
    api = f"{backend[10]}:8080"
    model = {
        "services": {"server": {
            "networks": {"backend": {"ipv4_address": str(backend[10])},
                         "pull_lan": {"ipv4_address": str(local)}},
            "environment": {"BIND_ADDR": api, "POLL_ROLE": "embedded", "PULL_TARGETS": "",
                            "HWMON_AGENT_PULL_LAB": json.dumps(pull),
                            "HWMON_AGENT_RECEIVER_LAB": json.dumps(enroll)},
            "healthcheck": {"test": ["CMD", "curl", "--noproxy", "*", "-fsS", f"http://{api}/healthz"]},
            "volumes": [{"type": "bind", "source": str(pki), "target": "/run/pull",
                         "read_only": True, "bind": {"create_host_path": False}}],
        }},
        "networks": {
            "backend": {"internal": True, "ipam": {"config": [
                {"subnet": str(backend), "ip_range": f"{backend[128]}/25"}]}},
            "pull_lan": network,
        },
    }
    if bridge is not None:
        model["services"]["server"]["ports"] = [f"{receiver}:8001:8001/tcp"]
    return model


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--interface", help="IPvlan parent for a dedicated receiver IP")
    mode.add_argument("--bridge", help="Private Docker /24 for sharing the host LAN IP on TCP 8001")
    for field in ("subnet", "receiver", "gateway", "site", "pki", "pins", "backend"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--agents", required=True, action="append", help="Allowed IPv4 CIDR, repeatable")
    parser.add_argument("--port", type=int, default=6556)
    try:
        print(json.dumps(generate(parser.parse_args()), indent=2))
    except (ValueError, OSError) as error:
        parser.error(str(error))
