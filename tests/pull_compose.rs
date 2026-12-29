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
