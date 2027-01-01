"""Check the merged Compose model without starting containers or using real keys."""
import json
import os
import subprocess
import tempfile

with tempfile.TemporaryDirectory() as folder:
    env = dict(PATH=os.environ["PATH"], LAB_OWNER="synthetic", LAB_IP="127.0.0.1",
               LAB_REV="synthetic", LAB_SERVER_PKI=folder, LAB_CA_PIN="ab"*32,
               LAB_POLLER_PIN="cd"*32, LAB_RECEIVER_PIN="ef"*32,
               ADMIN_TOKEN="fixture", AGENT_TOKEN="fixture-agent",
               TOTP_STORAGE_KEY="fixture", DB_PASSWORD="fixture")
    cmd = ["docker", "compose", "--env-file", "/dev/null", "-p", "pull-model-test",
           "-f", "compose.omv-lab.yaml"]

    def model(extra, variables):
        return subprocess.run(cmd + extra + ["config", "--format", "json"],
                              env=variables, capture_output=True, text=True)

    base = json.loads(model([], env).stdout)
    extra = ["-f", "compose.pull-lab.yaml"]
    merged = json.loads(model(extra, env).stdout)
    assert "pull_lab" not in base["networks"]
    assert "HWMON_AGENT_PULL_LAB" not in base["services"]["server"]["environment"]
    for service in ("gateway", "db"):
        assert merged["services"][service] == base["services"][service]
    server = merged["services"]["server"]
    assert not server.get("ports") and server["read_only"]
    assert set(server["networks"]) == {"backend", "pull_lab"}
    assert all(merged["networks"][n]["internal"] for n in server["networks"])
    mount, = server["volumes"]
    assert mount["source"] == folder and mount["target"] == "/run/pull" and mount["read_only"]
    config = server["environment"]
    assert config["POLL_ROLE"] == "embedded" and config["PULL_TARGETS"] == ""
    pull = json.loads(config["HWMON_AGENT_PULL_LAB"])
    receiver = json.loads(config["HWMON_AGENT_RECEIVER_LAB"])
    assert pull["site"] == receiver["site"] == "lab"
    assert pull["ca_pin"] == receiver["ca_pin"] == env["LAB_CA_PIN"]
    assert pull["poller_pin"] == env["LAB_POLLER_PIN"]
    assert receiver["leaf_pin"] == env["LAB_RECEIVER_PIN"]
    assert pull["dynamic_ports"] == [6556]
    assert pull["dynamic_cidrs"] == ["192.168.250.0/28"]
    receiver_ip = server["networks"]["pull_lab"]["ipv4_address"]
    assert receiver["bind"] == receiver_ip + ":8001"
    assert receiver["private_cidrs"] == [receiver_ip + "/32", *pull["dynamic_cidrs"]]
    for key in ("LAB_SERVER_PKI", "LAB_CA_PIN", "LAB_POLLER_PIN", "LAB_RECEIVER_PIN"):
        assert model(extra, {**env, key: ""}).returncode != 0
    def probe(model, ip="192.168.250.10", port="6556", site="lab"):
        result = subprocess.run(["python3", "scripts/check-pull-lab.py", site, ip, port],
                                input=json.dumps(model), capture_output=True, text=True)
        assert "fixture" not in result.stdout + result.stderr
        assert "Traceback" not in result.stderr
        return result.returncode

    assert probe(merged) == 0
    assert probe(base) == 1
    assert probe(merged, site="other") == 1
    assert probe(merged, port="6557") == 1
    for ip in ("192.168.250.1", "192.168.250.15", "192.168.250.16",
               "192.168.250.20", "192.168.251.10", "invalid"):
        assert probe(merged, ip) == 1
    for key, field, extra_value in (
        ("HWMON_AGENT_PULL_LAB", "dynamic_cidrs", "0.0.0.0/0"),
        ("HWMON_AGENT_RECEIVER_LAB", "private_cidrs", "192.168.251.0/24"),
        ("HWMON_AGENT_PULL_LAB", "dynamic_ports", 0),
        ("HWMON_AGENT_PULL_LAB", "dynamic_ports", True),
        ("HWMON_AGENT_PULL_LAB", "dynamic_cidrs", "192.168.250.0/255.255.255.240"),
        ("HWMON_AGENT_RECEIVER_LAB", "private_cidrs", "192.168.250.0/028"),
    ):
        changed = json.loads(json.dumps(merged))
        settings = changed["services"]["server"]["environment"]
        policy = json.loads(settings[key])
        policy[field].append(extra_value)
        settings[key] = json.dumps(policy)
        assert probe(changed) == 1
    def with_policy(pull_cidrs, receiver_cidrs, ports=None):
        changed = json.loads(json.dumps(merged))
        settings = changed["services"]["server"]["environment"]
        pull = json.loads(settings["HWMON_AGENT_PULL_LAB"])
        receiver = json.loads(settings["HWMON_AGENT_RECEIVER_LAB"])
        pull["dynamic_cidrs"] = pull_cidrs
        if ports is not None:
            pull["dynamic_ports"] = ports
        receiver["private_cidrs"] = receiver_cidrs
        settings["HWMON_AGENT_PULL_LAB"] = json.dumps(pull)
        settings["HWMON_AGENT_RECEIVER_LAB"] = json.dumps(receiver)
        return changed

    for block in ("192.168.250.16/30", "192.168.250.16/31", "192.168.250.16/32"):
        allowed = with_policy([block], [receiver_ip + "/32", block])
        expected = 1 if block.endswith("/30") else 0
        assert probe(allowed, "192.168.250.16") == expected
    # A /32 exception allows a peer on the edge of a broader prefix, but
    # only if both Pull and receiver independently authorize that peer.
    broad, peer = "192.168.250.0/28", "192.168.250.15/32"
    assert probe(with_policy([broad, peer], [receiver_ip + "/32", broad]), "192.168.250.15") == 1
    assert probe(with_policy([broad], [receiver_ip + "/32", broad, peer]), "192.168.250.15") == 1
    assert probe(with_policy([broad, peer], [receiver_ip + "/32", broad, peer]), "192.168.250.15") == 0
    block = "192.168.250.10/32"
    bind = receiver_ip + "/32"
    assert probe(with_policy([block] * 32, [bind] + [block] * 31, [6556] * 32)) == 0
    assert probe(with_policy([block] * 33, [bind, block])) == 1
    assert probe(with_policy([block], [bind] + [block] * 32)) == 1
    assert probe(with_policy([block], [bind, block], [6556] * 33)) == 1
    # The receiver will not start unless its private policy permits its bind IP.
    assert probe(with_policy([block], [block])) == 1
    assert probe(with_policy([block], [block, "192.168.250.20/30"])) == 1
    assert probe(with_policy([block], [block, "192.168.250.20/31"])) == 0
    assert probe(with_policy([block], [block, "192.168.250.20/32"])) == 0

    def relocate_receiver(local, gateway=None, published=None, cidrs=None):
        changed = with_policy([block], [local + "/32", block] if cidrs is None else cidrs)
        server = changed["services"]["server"]
        server["networks"]["pull_lab"]["ipv4_address"] = local
        settings = server["environment"]
        config = json.loads(settings["HWMON_AGENT_RECEIVER_LAB"])
        config["bind"] = local + ":8001"
        if published is not None:
            config["published_ip"] = published
        settings["HWMON_AGENT_RECEIVER_LAB"] = json.dumps(config)
        if gateway is not None:
            changed["networks"]["pull_lab"]["ipam"]["config"][0]["gateway"] = gateway
        return changed

    for local in ("192.168.250.0", "192.168.250.1", "192.168.250.255"):
        assert probe(relocate_receiver(local)) == 1
    assert probe(relocate_receiver("192.168.250.11", cidrs=["192.168.250.8/30"])) == 1
    assert probe(relocate_receiver("192.168.250.11", cidrs=["192.168.250.8/30", "192.168.250.11/32"])) == 0
    assert probe(relocate_receiver(receiver_ip, gateway=receiver_ip)) == 1
    assert probe(relocate_receiver(receiver_ip, gateway="192.168.251.1")) == 1
    assert probe(relocate_receiver(receiver_ip, gateway="192.168.250.2")) == 0
    assert probe(relocate_receiver(receiver_ip, published="192.168.251.10")) == 1
    assert probe(relocate_receiver("192.168.250.21")) == 0
    generator = ["python3", "scripts/render-pull-lab.py"]
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml") as overlay:
        subprocess.run(generator + ["10.73.0.0/24", "10.73.0.20", "10.73.0.0/28",
                                    "--port", "6557"], stdout=overlay, check=True)
        overlay.flush()
        alternate = json.loads(model(["-f", overlay.name], env).stdout)
        assert probe(alternate, "10.73.0.10", "6557") == 0
        assert probe(alternate, "10.73.0.10") == 1
        assert probe(alternate, "10.73.0.16", "6557") == 1
        assert probe(alternate) == 1
        assert alternate["services"]["db"] == base["services"]["db"]
        assert alternate["services"]["gateway"] == base["services"]["gateway"]
    # The requested agent CIDR may equal the old template's lab subnet.
    # Rendering must not replace the inserted /24 again with the new /23.
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml") as overlay:
        subprocess.run(generator + ["192.168.250.0/23", "192.168.251.20",
                                    "192.168.250.0/24", "--port", "6557"],
                       stdout=overlay, check=True)
        overlay.flush()
        wider = json.loads(model(["-f", overlay.name], env).stdout)
        subnet, = wider["networks"]["pull_lab"]["ipam"]["config"]
        assert subnet["subnet"] == "192.168.250.0/23"
        settings = wider["services"]["server"]["environment"]
        assert json.loads(settings["HWMON_AGENT_PULL_LAB"])["dynamic_cidrs"] == ["192.168.250.0/24"]
        assert json.loads(settings["HWMON_AGENT_RECEIVER_LAB"])["private_cidrs"] == [
            "192.168.251.20/32", "192.168.250.0/24"]
        assert probe(wider, "192.168.250.10", "6557") == 0
        assert probe(wider, "192.168.250.255", "6557") == 1
        assert probe(wider, "192.168.251.10", "6557") == 1
        assert probe(wider, "192.168.251.20", "6557") == 1
        assert probe(wider, "192.168.250.10", "6556") == 1
    # Parse both LAN profiles without creating networks or starting services.
    with tempfile.NamedTemporaryFile(mode="w") as pins:
        for key in ("LAB_CA_PIN", "LAB_POLLER_PIN", "LAB_RECEIVER_PIN"):
            print(key, env[key], sep="=", file=pins)
        pins.flush()
        for mode, value in (("--bridge", "10.75.0.0/24"), ("--interface", "lab0")):
            with tempfile.NamedTemporaryFile(mode="w", suffix=".json") as overlay:
                subprocess.run(["python3", "scripts/render-pull-lan.py", mode, value,
                                "--backend", "10.74.0.0/24", "--subnet", "10.73.0.0/24",
                                "--receiver", "10.73.0.20", "--gateway", "10.73.0.1",
                                "--site", "LAB", "--agents", "10.73.0.10/32",
                                "--pki", folder, "--pins", pins.name], stdout=overlay, check=True)
                overlay.flush()
                lan = json.loads(model(["-f", overlay.name], env).stdout)
                network = lan["networks"]["pull_lan"]
                assert network["labels"]["org.hwmonitoring.lab.owner"] == env["LAB_OWNER"]
                assert lan["volumes"] == base["volumes"]
                for service in ("gateway", "db"):
                    assert lan["services"][service] == base["services"][service]
                server = lan["services"]["server"]
                settings = server["environment"]
                pull = json.loads(settings["HWMON_AGENT_PULL_LAB"])
                receiver = json.loads(settings["HWMON_AGENT_RECEIVER_LAB"])
                assert pull["dynamic_cidrs"] == ["10.73.0.10/32"]
                assert pull["dynamic_ports"] == [6556]
                assert settings["BIND_ADDR"] == "10.74.0.10:8080"
                assert settings["POLL_ROLE"] == "embedded" and not settings["PULL_TARGETS"]
                if mode == "--bridge":
                    port, = server["ports"]
                    assert port["host_ip"] == receiver["published_ip"] == "10.73.0.20"
                    assert str(port["published"]) == "8001" and port["target"] == 8001
                    assert receiver["bind"] == "10.75.0.10:8001"
                else:
                    assert not server.get("ports") and "published_ip" not in receiver
                    assert receiver["bind"] == "10.73.0.20:8001"
    print("Isolated Pull LAN Compose configuration verified")
