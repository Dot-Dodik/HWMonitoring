#![cfg(all(feature = "runtime", target_os = "linux"))]

use data_encoding::HEXLOWER;
use rustmon::agent_pki::{issue_local, provision, LocalRole};
use std::{fs, path::PathBuf};

#[test]
#[ignore = "disposable CI Compose identity fixture"]
fn provision_pull_lab() {
    let root = PathBuf::from(std::env::var_os("LAB_SERVER_PKI").unwrap());
    let ca = root.join("ca");
    let pin = provision(&ca, "lab").unwrap();
    let path = root.join("poller");
    let poller = issue_local(&ca, &path, "lab", pin, LocalRole::Poller).unwrap();
    let receiver = issue_local(
        &ca,
        &root.join("receiver"),
        "lab",
        pin,
        LocalRole::Receiver("192.168.250.20"),
    )
    .unwrap();
    for (name, value) in [("CA", pin), ("POLLER", poller), ("RECEIVER", receiver)] {
        fs::write(root.with_file_name(name), HEXLOWER.encode(&value)).unwrap();
    }
}

#[test]
fn offline_lab_pki_command_rejects_nonempty_and_invalid_inputs() {
    use rustmon::agent_pki::{verify, verify_local, Fingerprint};
    use std::{
        collections::BTreeMap,
        os::unix::fs::{DirBuilderExt, PermissionsExt},
        process::Command,
    };

    let root = std::env::temp_dir().join(format!(
        "pull-pki-test-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::DirBuilder::new().mode(0o700).create(&root).unwrap();
    let command = |ip: &str| {
        Command::new(env!("CARGO_BIN_EXE_server"))
            .arg("provision-pull-lab-pki")
            .arg(&root)
            .arg(ip)
            .output()
            .unwrap()
    };

    for ip in ["8.8.8.8", "127.0.0.1", "invalid"] {
        let result = command(ip);
        assert!(!result.status.success() && result.stdout.is_empty());
        assert!(fs::read_dir(&root).unwrap().next().is_none());
    }
    fs::set_permissions(&root, fs::Permissions::from_mode(0o755)).unwrap();
    let result = command("10.73.0.20");
    assert!(!result.status.success() && result.stdout.is_empty());
    assert!(fs::read_dir(&root).unwrap().next().is_none());
    fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
    let result = command("10.73.0.20");
    assert!(result.status.success());
    let output = String::from_utf8(result.stdout).unwrap();
    let pins: BTreeMap<_, _> = output
        .lines()
        .map(|line| line.split_once('=').unwrap())
        .collect();
    assert_eq!(pins.len(), 3);
    let pin = |name: &str| -> Fingerprint {
        HEXLOWER
            .decode(pins[name].as_bytes())
            .unwrap()
            .try_into()
            .unwrap()
    };
    let ca = root.join("ca");
    let ca_pin = pin("LAB_CA_PIN");
    verify(&ca, "lab", ca_pin).unwrap();
    verify_local(
        &ca,
        &root.join("poller"),
        "lab",
        ca_pin,
        LocalRole::Poller,
        pin("LAB_POLLER_PIN"),
    )
    .unwrap();
    verify_local(
        &ca,
        &root.join("receiver"),
        "lab",
        ca_pin,
        LocalRole::Receiver("10.73.0.20"),
        pin("LAB_RECEIVER_PIN"),
    )
    .unwrap();
    let second = command("10.73.0.21");
    assert!(!second.status.success() && second.stdout.is_empty());
    verify_local(
        &ca,
        &root.join("receiver"),
        "lab",
        ca_pin,
        LocalRole::Receiver("10.73.0.20"),
        pin("LAB_RECEIVER_PIN"),
    )
    .unwrap();
    fs::remove_dir_all(root).unwrap();
}
