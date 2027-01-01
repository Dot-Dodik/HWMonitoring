"""Read docker compose config --format json on stdin. Never contact the target."""
import argparse
import ipaddress
import json
import sys


def check(model, site, address, port):
    server = model["services"]["server"]
    env = server["environment"]
    if not env.get("HWMON_AGENT_PULL_LAB") or not env.get("HWMON_AGENT_RECEIVER_LAB"):
        return "Profil Pull belum aktif. Periksa compose.pull-lab.yaml."
    nets = server["networks"]
    if set(nets) != {"backend", "pull_lab"} or not all(
            model["networks"][n].get("internal") is True for n in nets):
        return "Jaringan server tidak sesuai dengan lab terisolasi."
    if server.get("ports") or env.get("POLL_ROLE") != "embedded" or env.get("PULL_TARGETS") != "":
        return "Periksa port server dan pengaturan scheduler lab."
    pull = json.loads(env["HWMON_AGENT_PULL_LAB"])
    receiver = json.loads(env["HWMON_AGENT_RECEIVER_LAB"])
    if site != pull["site"] or site != receiver["site"]:
        return "Site tidak cocok."
    local = ipaddress.IPv4Address(nets["pull_lab"]["ipv4_address"])
    if receiver["bind"] != f"{local}:8001" or receiver.get("published_ip") is not None:
        return "Alamat receiver tidak cocok."
    subnet, = model["networks"]["pull_lab"]["ipam"]["config"]
    network = ipaddress.IPv4Network(subnet["subnet"])
    private = [ipaddress.IPv4Network(block) for block in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    if local not in network or not any(network.subnet_of(block) for block in private):
        return "Jaringan lab harus privat dan mencakup receiver."
    gateway = ipaddress.IPv4Address(subnet.get("gateway") or network[1])
    reserved = (network.network_address, network.broadcast_address, gateway)
    if gateway not in network or gateway in reserved[:2] or local in reserved:
        return "Alamat receiver atau gateway lab tidak valid."
    ports = pull["dynamic_ports"]
    if (not isinstance(ports, list) or len(ports) > 32
            or any(type(p) is not int or not 1 <= p <= 65535 for p in ports)):
        return "Daftar port agen tidak valid."
    ip = ipaddress.IPv4Address(address)
    if ip not in network or ip in (*reserved, local):
        return "Alamat di luar jaringan lab atau sudah dicadangkan."
    if not 1 <= port <= 65535 or port not in pull["dynamic_ports"]:
        return "Port agen tidak diizinkan."
    for ranges, required_bind in ((pull["dynamic_cidrs"], None),
                                  (receiver["private_cidrs"], local)):
        if (not isinstance(ranges, list) or not 1 <= len(ranges) <= 32
                or not all(isinstance(c, str) and "/" in c for c in ranges)):
            return "Daftar CIDR tidak valid."
        blocks = [ipaddress.IPv4Network(c) for c in ranges]
        if any(str(block) != cidr for block, cidr in zip(blocks, ranges)):
            return "CIDR harus memakai IPv4 dan panjang prefix kanonis."
        if not all(block.subnet_of(network) for block in blocks):
            return "CIDR melampaui jaringan lab."
        # Match PullNetworkPolicy::allows_ip: network and broadcast are
        # excluded per prefix, but /31 and /32 can explicitly allow peers.
        def allows(address):
            return any(address in block and (block.prefixlen >= 31
                       or address not in (block.network_address, block.broadcast_address))
                       for block in blocks)

        # Receiver LabConfig::private_policy also requires its own bind IP.
        if required_bind is not None and not allows(required_bind):
            return "IPv4 bind receiver tidak diizinkan oleh kebijakan registrasi."
        if not allows(ip):
            return "IPv4 tidak diizinkan untuk Pull atau registrasi."
    return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site")
    parser.add_argument("address")
    parser.add_argument("port", type=int)
    args = parser.parse_args()
    try:
        error = check(json.load(sys.stdin), args.site, args.address, args.port)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        error = "Periksa JSON Compose dan format IPv4."
    if error:
        sys.exit(error)
    print("Target sesuai konfigurasi lab. Konektivitas dan mTLS belum diuji.")
