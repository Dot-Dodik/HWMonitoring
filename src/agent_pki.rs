//! Offline CA provisioning for the Linux server. No listener or automatic trust changes.
//! The caller must supply a private, service-owned parent directory and a new generation path.
use rcgen::{
    BasicConstraints, CertificateParams, DistinguishedName, DnType, IsCa, KeyPair, KeyUsagePurpose,
    PKCS_ECDSA_P256_SHA256,
};
use ring::{
    digest::{digest, SHA256},
    rand::SystemRandom,
    signature::{EcdsaKeyPair, KeyPair as _, ECDSA_P256_SHA256_ASN1_SIGNING},
};
use std::{
    fs::{self, DirBuilder, File, OpenOptions},
    io::{self, Read, Write},
    os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt},
    path::Path,
};
use time::{Duration, OffsetDateTime};
use x509_parser::parse_x509_certificate;
use zeroize::Zeroizing;

pub type Fingerprint = [u8; 32];
const MAX_DER: u64 = 8192;
const CERT: &str = "ca.der";
const KEY: &str = "ca.pkcs8";
const ORGANIZATION: &str = "HWMonitoring Agent CA";

fn invalid() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "invalid agent CA generation")
}

fn fingerprint(bytes: &[u8]) -> Fingerprint {
    let mut result = [0; 32];
    result.copy_from_slice(digest(&SHA256, bytes).as_ref());
    result
}

fn site_cn(site: &str) -> io::Result<String> {
    if !crate::valid_id(site) {
        return Err(invalid());
    }
    Ok(fingerprint(site.as_bytes())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect())
}

fn private_dir(path: &Path) -> io::Result<u32> {
    let meta = fs::symlink_metadata(path)?;
    if !meta.is_dir() || meta.mode() & 0o7777 != 0o700 {
        return Err(invalid());
    }
    Ok(meta.uid())
}

fn read_private(path: &Path, owner: u32) -> io::Result<Zeroizing<Vec<u8>>> {
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)?;
    let meta = file.metadata()?;
    if !meta.is_file()
        || meta.mode() & 0o7777 != 0o600
        || meta.uid() != owner
        || meta.nlink() != 1
        || meta.len() > MAX_DER
    {
        return Err(invalid());
    }
    let mut bytes = Zeroizing::new(Vec::new());
    file.take(MAX_DER + 1).read_to_end(&mut bytes)?;
    if bytes.is_empty() || bytes.len() as u64 > MAX_DER {
        return Err(invalid());
    }
    Ok(bytes)
}

fn write_private(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)?;
    file.write_all(bytes)?;
    file.sync_all()
}

fn validate_root(site: &str, cert: &[u8], expected: Fingerprint) -> io::Result<()> {
    if fingerprint(cert) != expected {
        return Err(invalid());
    }
    let (rest, cert) = parse_x509_certificate(cert).map_err(|_| invalid())?;
    let cn = site_cn(site)?;
    let mut names = cert.subject().iter_common_name();
    let mut organizations = cert.subject().iter_organization();
    let constraints = cert
        .basic_constraints()
        .map_err(|_| invalid())?
        .ok_or_else(invalid)?;
    let usage = cert
        .key_usage()
        .map_err(|_| invalid())?
        .ok_or_else(invalid)?;
    if !rest.is_empty()
        || names.next().and_then(|n| n.as_str().ok()) != Some(cn.as_str())
        || names.next().is_some()
        || organizations.next().and_then(|n| n.as_str().ok()) != Some(ORGANIZATION)
        || organizations.next().is_some()
        || cert.issuer() != cert.subject()
        || !cert.validity().is_valid()
        || !constraints.value.ca
        || constraints.value.path_len_constraint != Some(0)
        || !usage.value.key_cert_sign()
        || !usage.value.crl_sign()
        || usage.value.digital_signature()
        || cert.verify_signature(None).is_err()
    {
        return Err(invalid());
    }
    Ok(())
}

fn validate(site: &str, cert: &[u8], key: &[u8], expected: Fingerprint) -> io::Result<()> {
    validate_root(site, cert, expected)?;
    let (_, cert) = parse_x509_certificate(cert).map_err(|_| invalid())?;
    let key = EcdsaKeyPair::from_pkcs8(&ECDSA_P256_SHA256_ASN1_SIGNING, key, &SystemRandom::new())
        .map_err(|_| invalid())?;
    if key.public_key().as_ref() != cert.public_key().subject_public_key.data.as_ref() {
        return Err(invalid());
    }
    Ok(())
}

struct Bundle {
    cert: Zeroizing<Vec<u8>>,
    key: Zeroizing<Vec<u8>>,
}

impl Bundle {
    fn load(path: &Path, site: &str, expected: Fingerprint) -> io::Result<Self> {
        let owner = private_dir(path)?;
        if private_dir(path.parent().ok_or_else(invalid)?)? != owner {
            return Err(invalid());
        }
        let cert = read_private(&path.join(CERT), owner)?;
        let key = read_private(&path.join(KEY), owner)?;
        validate(site, &cert, &key, expected)?;
        Ok(Self { cert, key })
    }

    fn save(&self, path: &Path, site: &str, expected: Fingerprint) -> io::Result<()> {
        let parent = path.parent().ok_or_else(invalid)?;
        let owner = private_dir(parent)?;
        // Never replace an old generation. A partial directory is rejected by load.
        DirBuilder::new().mode(0o700).create(path)?;
        if private_dir(path)? != owner {
            return Err(invalid());
        }
        write_private(&path.join(KEY), &self.key)?;
        write_private(&path.join(CERT), &self.cert)?;
        Self::load(path, site, expected)?;
        File::open(path)?.sync_all()?;
        File::open(parent)?.sync_all()
    }
}

/// Create a new, per-site CA. Store the returned fingerprint separately from the key directory.
pub fn provision(path: &Path, site: &str) -> io::Result<Fingerprint> {
    let now = OffsetDateTime::now_utc();
    let params = ca_params(site, now - Duration::minutes(5), now + Duration::days(3650))?;
    let key = KeyPair::generate_for(&PKCS_ECDSA_P256_SHA256).map_err(|_| invalid())?;
    let cert = params.self_signed(&key).map_err(|_| invalid())?;
    let bundle = Bundle {
        cert: Zeroizing::new(cert.der().to_vec()),
        key: Zeroizing::new(key.serialize_der()),
    };
    let expected = fingerprint(&bundle.cert);
    bundle.save(path, site, expected)?;
    Ok(expected)
}

/// Check the independently recorded fingerprint, site binding, permissions and key pair.
pub fn verify(path: &Path, site: &str, expected: Fingerprint) -> io::Result<()> {
    Bundle::load(path, site, expected).map(|_| ())
}

/// Read the public root only after checking its configured identity and pin.
pub(crate) fn public_root(path: &Path, site: &str, expected: Fingerprint) -> io::Result<Vec<u8>> {
    let owner = private_dir(path)?;
    if private_dir(path.parent().ok_or_else(invalid)?)? != owner {
        return Err(invalid());
    }
    let cert = read_private(&path.join(CERT), owner)?;
    validate_root(site, &cert, expected)?;
    Ok(cert.to_vec())
}

/// Restore into a new directory; never trust a fingerprint from the backup itself.
pub fn restore(
    source: &Path,
    destination: &Path,
    site: &str,
    expected: Fingerprint,
) -> io::Result<()> {
    Bundle::load(source, site, expected)?.save(destination, site, expected)
}

/// Stage a fresh CA without changing the active generation or accepting both roots.
pub fn stage_rotation(
    previous: &Path,
    destination: &Path,
    site: &str,
    expected: Fingerprint,
) -> io::Result<Fingerprint> {
    verify(previous, site, expected)?;
    provision(destination, site)
}

/// Local server-side certificate roles. Agent keys are never generated by this module.
#[derive(Clone, Copy)]
pub enum LocalRole<'a> {
    Receiver(&'a str),
    Poller,
}

const LEAF_CERT: &str = "leaf.der";
const LEAF_KEY: &str = "leaf.pkcs8";

fn receiver_name(name: &str) -> bool {
    if name.parse::<std::net::IpAddr>().is_ok() {
        return true;
    }
    // Keep the CN within the conventional 64-character bound. No wildcard or
    // caller-controlled DN/SAN list, and avoid the upstream UUID-CN policy.
    !name.is_empty()
        && name.len() <= 64
        && !(name.len() == 36
            && name.bytes().enumerate().all(|(i, b)| {
                if matches!(i, 8 | 13 | 18 | 23) {
                    b == b'-'
                } else {
                    b.is_ascii_hexdigit()
                }
            }))
        && name.split('.').all(|part| {
            !part.is_empty()
                && part.len() <= 63
                && !part.starts_with('-')
                && !part.ends_with('-')
                && part
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
        })
}

fn role_cn(site: &str, role: LocalRole<'_>) -> io::Result<String> {
    match role {
        LocalRole::Receiver(name) if receiver_name(name) => Ok(name.to_owned()),
        LocalRole::Receiver(_) => Err(invalid()),
        LocalRole::Poller => Ok(format!("hwmon-poller-{}", &site_cn(site)?[..32])),
    }
}

fn ca_params(
    site: &str,
    not_before: OffsetDateTime,
    not_after: OffsetDateTime,
) -> io::Result<CertificateParams> {
    let mut dn = DistinguishedName::new();
    dn.push(DnType::OrganizationName, ORGANIZATION);
    dn.push(DnType::CommonName, site_cn(site)?);
    let mut params = CertificateParams::new(Vec::<String>::new()).map_err(|_| invalid())?;
    params.distinguished_name = dn;
    params.not_before = not_before;
    params.not_after = not_after;
    params.is_ca = IsCa::Ca(BasicConstraints::Constrained(0));
    params.key_usages = vec![KeyUsagePurpose::KeyCertSign, KeyUsagePurpose::CrlSign];
    Ok(params)
}

fn verify_local_bytes(
    root: &[u8],
    site: &str,
    role: LocalRole<'_>,
    cert: &[u8],
    key: &[u8],
    pin: Fingerprint,
) -> io::Result<()> {
    use x509_parser::extensions::GeneralName;

    if fingerprint(cert) != pin {
        return Err(invalid());
    }
    let (_, root) = parse_x509_certificate(root).map_err(|_| invalid())?;
    let (rest, leaf) = parse_x509_certificate(cert).map_err(|_| invalid())?;
    let constraints = leaf
        .basic_constraints()
        .map_err(|_| invalid())?
        .ok_or_else(invalid)?;
    let usage = leaf
        .key_usage()
        .map_err(|_| invalid())?
        .ok_or_else(invalid)?;
    let eku = leaf
        .extended_key_usage()
        .map_err(|_| invalid())?
        .ok_or_else(invalid)?;
    let cn = role_cn(site, role)?;
    let mut names = leaf.subject().iter_common_name();
    let server = matches!(role, LocalRole::Receiver(_));
    let sans = leaf.subject_alternative_name().map_err(|_| invalid())?;
    let san_ok = match (role, sans) {
        (LocalRole::Poller, None) => true,
        (LocalRole::Receiver(name), Some(ext)) => match ext.value.general_names.as_slice() {
            [GeneralName::DNSName(actual)] => *actual == name,
            [GeneralName::IPAddress(actual)] => match name.parse::<std::net::IpAddr>() {
                Ok(std::net::IpAddr::V4(ip)) => *actual == ip.octets().as_slice(),
                Ok(std::net::IpAddr::V6(ip)) => *actual == ip.octets(),
                Err(_) => false,
            },
            _ => false,
        },
        _ => false,
    };
    if !rest.is_empty()
        || names.next().and_then(|n| n.as_str().ok()) != Some(cn.as_str())
        || names.next().is_some()
        || !san_ok
        || leaf.issuer() != root.subject()
        || constraints.value.ca
        || constraints.value.path_len_constraint.is_some()
        || !leaf.validity().is_valid()
        || leaf.validity().not_before.timestamp() < root.validity().not_before.timestamp()
        || leaf.validity().not_after.timestamp() > root.validity().not_after.timestamp()
        || leaf.validity().not_after.timestamp() - leaf.validity().not_before.timestamp()
            > 90 * 86_400 + 300
        || !usage.value.digital_signature()
        || usage.value.key_cert_sign()
        || usage.value.crl_sign()
        || eku.value.server_auth != server
        || eku.value.client_auth == server
        || eku.value.any
        || eku.value.code_signing
        || eku.value.email_protection
        || eku.value.time_stamping
        || eku.value.ocsp_signing
        || !eku.value.other.is_empty()
        || leaf.verify_signature(Some(root.public_key())).is_err()
    {
        return Err(invalid());
    }
    let key = EcdsaKeyPair::from_pkcs8(&ECDSA_P256_SHA256_ASN1_SIGNING, key, &SystemRandom::new())
        .map_err(|_| invalid())?;
    if key.public_key().as_ref() != leaf.public_key().subject_public_key.data.as_ref() {
        return Err(invalid());
    }
    Ok(())
}

/// Issue an offline server or poller leaf into a NEW private directory.
/// A receiver has only serverAuth and its exact DNS/IP SAN; a poller has only
/// clientAuth and a site-specific non-UUID CN. Nothing activates the leaf.
pub fn issue_local(
    ca: &Path,
    destination: &Path,
    site: &str,
    ca_pin: Fingerprint,
    role: LocalRole<'_>,
) -> io::Result<Fingerprint> {
    let bundle = Bundle::load(ca, site, ca_pin)?;
    let (_, root) = parse_x509_certificate(&bundle.cert).map_err(|_| invalid())?;
    let ca_key = KeyPair::try_from(bundle.key.as_slice()).map_err(|_| invalid())?;
    // The saved root is already pinned and verified. Rebuild the fixed issuer
    // parameters for rcgen 0.13's signing API, without importing a second parser.
    // Verify the signed leaf against the actual saved root before writing it.
    let issuer = ca_params(
        site,
        root.validity().not_before.to_datetime(),
        root.validity().not_after.to_datetime(),
    )?
    .self_signed(&ca_key)
    .map_err(|_| invalid())?;
    let cn = role_cn(site, role)?;
    let mut params = CertificateParams::new(match role {
        LocalRole::Receiver(name) => vec![name.to_owned()],
        LocalRole::Poller => Vec::new(),
    })
    .map_err(|_| invalid())?;
    let mut dn = DistinguishedName::new();
    dn.push(DnType::CommonName, cn);
    params.distinguished_name = dn;
    let now = OffsetDateTime::now_utc();
    params.not_before = (now - Duration::minutes(5)).max(issuer.params().not_before);
    params.not_after = (now + Duration::days(90)).min(issuer.params().not_after);
    if params.not_after <= now {
        return Err(invalid());
    }
    params.is_ca = IsCa::ExplicitNoCa;
    params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
    params.extended_key_usages = vec![match role {
        LocalRole::Receiver(_) => rcgen::ExtendedKeyUsagePurpose::ServerAuth,
        LocalRole::Poller => rcgen::ExtendedKeyUsagePurpose::ClientAuth,
    }];
    params.use_authority_key_identifier_extension = true;
    let key = KeyPair::generate_for(&PKCS_ECDSA_P256_SHA256).map_err(|_| invalid())?;
    let cert = params
        .signed_by(&key, &issuer, &ca_key)
        .map_err(|_| invalid())?;
    let secret = Zeroizing::new(key.serialize_der());
    let pin = fingerprint(cert.der());
    verify_local_bytes(&bundle.cert, site, role, cert.der(), &secret, pin)?;

    let parent = destination.parent().ok_or_else(invalid)?;
    let owner = private_dir(parent)?;
    DirBuilder::new().mode(0o700).create(destination)?;
    if private_dir(destination)? != owner {
        return Err(invalid());
    }
    write_private(&destination.join(LEAF_KEY), &secret)?;
    write_private(&destination.join(LEAF_CERT), cert.der())?;
    verify_local(ca, destination, site, ca_pin, role, pin)?;
    File::open(destination)?.sync_all()?;
    File::open(parent)?.sync_all()?;
    Ok(pin)
}

/// Reopen a local leaf only against independently known root and leaf pins.
pub fn verify_local(
    ca: &Path,
    leaf: &Path,
    site: &str,
    ca_pin: Fingerprint,
    role: LocalRole<'_>,
    leaf_pin: Fingerprint,
) -> io::Result<()> {
    load_local_identity(ca, leaf, site, ca_pin, role, leaf_pin).map(|_| ())
}

pub(crate) struct LocalIdentity {
    pub cert: Vec<u8>,
    pub key: Zeroizing<Vec<u8>>,
}

/// Return the exact byte snapshot that passed the pin, role and key checks.
pub(crate) fn load_local_identity(
    ca: &Path,
    leaf: &Path,
    site: &str,
    ca_pin: Fingerprint,
    role: LocalRole<'_>,
    leaf_pin: Fingerprint,
) -> io::Result<LocalIdentity> {
    let root = public_root(ca, site, ca_pin)?;
    let owner = private_dir(leaf)?;
    if private_dir(leaf.parent().ok_or_else(invalid)?)? != owner {
        return Err(invalid());
    }
    let cert = read_private(&leaf.join(LEAF_CERT), owner)?;
    let key = read_private(&leaf.join(LEAF_KEY), owner)?;
    verify_local_bytes(&root, site, role, &cert, &key, leaf_pin)?;
    Ok(LocalIdentity {
        cert: cert.to_vec(),
        key,
    })
}

/// Public key extracted from a verified CSR, never an agent private key.
struct AgentPublicKey<'a>(&'a [u8]);

impl rcgen::PublicKeyData for AgentPublicKey<'_> {
    fn der_bytes(&self) -> &[u8] {
        self.0
    }

    fn algorithm(&self) -> &rcgen::SignatureAlgorithm {
        &rcgen::PKCS_RSA_SHA256
    }
}

pub(crate) fn valid_agent_uuid(uuid: &str) -> bool {
    uuid.len() == 36
        && uuid.as_bytes()[14] == b'4'
        && matches!(uuid.as_bytes()[19], b'8' | b'9' | b'a' | b'b')
        && uuid.bytes().enumerate().all(|(i, b)| {
            if matches!(i, 8 | 13 | 18 | 23) {
                b == b'-'
            } else {
                b.is_ascii_digit() || matches!(b, b'a'..=b'f')
            }
        })
}

/// Sign a PKCS#10 request for the UUID already authorized by the caller.
/// No registration, token consumption, persistence or network calls happen here.
/// The result is public certificate DER. All CSR extensions are ignored; only
/// the server's fixed agent profile is issued.
pub fn issue_agent_csr(
    ca: &Path,
    site: &str,
    ca_pin: Fingerprint,
    uuid: &str,
    request: &[u8],
) -> io::Result<Vec<u8>> {
    use x509_parser::{
        certification_request::X509CertificationRequest, extensions::GeneralName, prelude::FromDer,
        public_key::PublicKey,
    };

    if !valid_agent_uuid(uuid)
        || request.len() as u64 > MAX_DER
        || !request.starts_with(b"-----BEGIN CERTIFICATE REQUEST-----")
    {
        return Err(invalid());
    }
    let (tail, pem) = x509_parser::pem::parse_x509_pem(request).map_err(|_| invalid())?;
    if pem.label != "CERTIFICATE REQUEST" || !tail.iter().all(u8::is_ascii_whitespace) {
        return Err(invalid());
    }
    let (rest, csr) = X509CertificationRequest::from_der(&pem.contents).map_err(|_| invalid())?;
    let info = &csr.certification_request_info;
    let spki = &info.subject_pki;
    if !rest.is_empty()
        || info.subject.iter_attributes().count() != 1
        || info
            .subject
            .iter_common_name()
            .next()
            .and_then(|n| n.as_str().ok())
            != Some(uuid)
        || spki.algorithm.algorithm.to_id_string() != "1.2.840.113549.1.1.1"
        || csr.signature_algorithm.algorithm.to_id_string() != "1.2.840.113549.1.1.11"
    {
        return Err(invalid());
    }
    let PublicKey::RSA(rsa) = spki.parsed().map_err(|_| invalid())? else {
        return Err(invalid());
    };
    if rsa.modulus.len() != 513
        || rsa.modulus[0] != 0
        || rsa.modulus[1] & 0x80 == 0
        || rsa.exponent != [1, 0, 1]
        || csr.verify_signature().is_err()
    {
        return Err(invalid());
    }

    let bundle = Bundle::load(ca, site, ca_pin)?;
    let (_, root) = parse_x509_certificate(&bundle.cert).map_err(|_| invalid())?;
    let ca_key = KeyPair::try_from(bundle.key.as_slice()).map_err(|_| invalid())?;
    let issuer = ca_params(
        site,
        root.validity().not_before.to_datetime(),
        root.validity().not_after.to_datetime(),
    )?
    .self_signed(&ca_key)
    .map_err(|_| invalid())?;
    let mut params = CertificateParams::new(vec![uuid.to_owned()]).map_err(|_| invalid())?;
    let mut dn = DistinguishedName::new();
    dn.push(DnType::CommonName, uuid);
    params.distinguished_name = dn;
    let now = OffsetDateTime::now_utc();
    params.not_before = (now - Duration::minutes(5)).max(issuer.params().not_before);
    params.not_after = (now + Duration::days(90)).min(issuer.params().not_after);
    if params.not_after <= now {
        return Err(invalid());
    }
    params.is_ca = IsCa::ExplicitNoCa;
    params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
    params.extended_key_usages = vec![
        rcgen::ExtendedKeyUsagePurpose::ServerAuth,
        rcgen::ExtendedKeyUsagePurpose::ClientAuth,
    ];
    params.use_authority_key_identifier_extension = true;
    let key = AgentPublicKey(spki.subject_public_key.data.as_ref());
    let cert = params
        .signed_by(&key, &issuer, &ca_key)
        .map_err(|_| invalid())?;
    let (rest, leaf) = parse_x509_certificate(cert.der()).map_err(|_| invalid())?;
    let constraints = leaf
        .basic_constraints()
        .map_err(|_| invalid())?
        .ok_or_else(invalid)?;
    let usage = leaf
        .key_usage()
        .map_err(|_| invalid())?
        .ok_or_else(invalid)?;
    let eku = leaf
        .extended_key_usage()
        .map_err(|_| invalid())?
        .ok_or_else(invalid)?;
    let san = leaf
        .subject_alternative_name()
        .map_err(|_| invalid())?
        .ok_or_else(invalid)?;
    if !rest.is_empty()
        || leaf
            .subject()
            .iter_common_name()
            .next()
            .and_then(|n| n.as_str().ok())
            != Some(uuid)
        || leaf.subject().iter_attributes().count() != 1
        || !matches!(san.value.general_names.as_slice(), [GeneralName::DNSName(name)] if *name == uuid)
        || leaf.issuer() != root.subject()
        || leaf.public_key().subject_public_key.data.as_ref() != key.0
        || constraints.value.ca
        || constraints.value.path_len_constraint.is_some()
        || !usage.value.digital_signature()
        || usage.value.key_cert_sign()
        || usage.value.crl_sign()
        || !eku.value.server_auth
        || !eku.value.client_auth
        || eku.value.any
        || eku.value.code_signing
        || eku.value.email_protection
        || eku.value.time_stamping
        || eku.value.ocsp_signing
        || !eku.value.other.is_empty()
        || !leaf.validity().is_valid()
        || leaf.validity().not_before.timestamp() < root.validity().not_before.timestamp()
        || leaf.validity().not_after.timestamp() > root.validity().not_after.timestamp()
        || leaf.verify_signature(Some(root.public_key())).is_err()
    {
        return Err(invalid());
    }
    Ok(cert.der().to_vec())
}

#[cfg(test)]
mod tests {
    use super::*;
    use ring::rand::SecureRandom;
    use std::{os::unix::fs::PermissionsExt, path::PathBuf};

    struct Lab(PathBuf);
    impl Lab {
        fn new() -> Self {
            let mut id = [0; 16];
            SystemRandom::new().fill(&mut id).unwrap();
            let path = std::env::temp_dir().join(format!("hwmon-ca-{id:x?}"));
            DirBuilder::new().mode(0o700).create(&path).unwrap();
            Self(path)
        }
    }
    impl Drop for Lab {
        fn drop(&mut self) {
            fs::remove_dir_all(&self.0).expect("remove synthetic CA lab");
        }
    }

    #[test]
    fn agent_csr_proof_uuid_role_and_site_pin() {
        let lab = Lab::new();
        let ca = lab.0.join("a");
        let other = lab.0.join("b");
        let pin = provision(&ca, "site-a").unwrap();
        let other_pin = provision(&other, "site-b").unwrap();
        let uuid = "12345678-1234-4234-8234-123456789abc";
        let good = include_bytes!("../tests/fixtures/agent-csr-good.csr");
        let extra = include_bytes!("../tests/fixtures/agent-csr-extra.csr");
        let small = include_bytes!("../tests/fixtures/agent-csr-small.csr");
        let mut damaged = good.to_vec();
        // Change one base64 character in the signature, not the subject.
        let i = damaged.len() - 50;
        damaged[i] = if damaged[i] == b'A' { b'B' } else { b'A' };
        let concatenated = [good.as_slice(), good.as_slice()].concat();
        assert!(issue_agent_csr(&ca, "site-a", pin, uuid, &damaged).is_err());
        assert!(issue_agent_csr(&ca, "site-a", pin, uuid, &concatenated).is_err());
        assert!(issue_agent_csr(&ca, "site-a", pin, uuid, small).is_err());
        assert!(issue_agent_csr(
            &ca,
            "site-a",
            pin,
            "12345678-1234-4234-8234-123456789abd",
            good
        )
        .is_err());
        assert!(issue_agent_csr(&ca, "site-a", other_pin, uuid, good).is_err());
        assert!(issue_agent_csr(&ca, "site-b", pin, uuid, good).is_err());
        let public = issue_agent_csr(&ca, "site-a", pin, uuid, good).unwrap();
        // A signed extension request for CA:TRUE and an attacker SAN must
        // not be copied. The fixed certificate profile is verified internally.
        let restricted = issue_agent_csr(&ca, "site-a", pin, uuid, extra).unwrap();
        let (_, leaf) = parse_x509_certificate(&public).unwrap();
        let (_, restricted_leaf) = parse_x509_certificate(&restricted).unwrap();
        assert_eq!(
            leaf.public_key().subject_public_key.data,
            restricted_leaf.public_key().subject_public_key.data
        );
        assert!(
            !restricted_leaf
                .basic_constraints()
                .unwrap()
                .unwrap()
                .value
                .ca
        );
        let other_root = fs::read(other.join(CERT)).unwrap();
        let (_, other_root) = parse_x509_certificate(&other_root).unwrap();
        assert!(leaf
            .verify_signature(Some(other_root.public_key()))
            .is_err());
        assert_eq!(fs::read_dir(&lab.0).unwrap().count(), 2);
    }

    #[test]
    fn independent_sites_restore_and_stage_rotation() {
        let lab = Lab::new();
        let a = lab.0.join("a");
        let b = lab.0.join("b");
        let backup = lab.0.join("backup");
        let restored = lab.0.join("restored");
        let next = lab.0.join("next");
        let af = provision(&a, "site-a").unwrap();
        let bf = provision(&b, "site-b").unwrap();
        assert_ne!(af, bf);
        verify(&a, "site-a", af).unwrap();
        assert!(verify(&a, "site-b", af).is_err());
        assert!(verify(&b, "site-a", af).is_err());
        assert!(provision(&a, "site-a").is_err());
        restore(&a, &backup, "site-a", af).unwrap();
        fs::remove_dir_all(&a).unwrap();
        restore(&backup, &restored, "site-a", af).unwrap();
        verify(&restored, "site-a", af).unwrap();
        let nf = stage_rotation(&restored, &next, "site-a", af).unwrap();
        assert_ne!(af, nf);
        verify(&next, "site-a", nf).unwrap();
        assert!(verify(&next, "site-a", af).is_err());
        verify(&restored, "site-a", af).unwrap();
        verify(&b, "site-b", bf).unwrap();
    }

    #[test]
    fn rejects_permissions_symlinks_corruption_and_unpinned_backup() {
        let lab = Lab::new();
        let a = lab.0.join("a");
        let b = lab.0.join("b");
        let output = lab.0.join("output");
        let af = provision(&a, "site-a").unwrap();
        let bf = provision(&b, "site-b").unwrap();
        assert!(restore(&a, &output, "site-a", bf).is_err());
        assert!(!output.exists());
        fs::set_permissions(a.join(KEY), fs::Permissions::from_mode(0o644)).unwrap();
        assert!(verify(&a, "site-a", af).is_err());
        fs::set_permissions(a.join(KEY), fs::Permissions::from_mode(0o600)).unwrap();
        fs::remove_file(a.join(KEY)).unwrap();
        std::os::unix::fs::symlink(b.join(KEY), a.join(KEY)).unwrap();
        assert!(verify(&a, "site-a", af).is_err());
        fs::remove_file(a.join(KEY)).unwrap();
        fs::copy(b.join(KEY), a.join(KEY)).unwrap();
        assert!(verify(&a, "site-a", af).is_err());
        fs::write(b.join(CERT), b"damaged").unwrap();
        assert!(verify(&b, "site-b", bf).is_err());
        assert!(restore(&b, &output, "site-b", bf).is_err());
        assert!(!output.exists());
    }

    #[test]
    fn local_leaf_roles_pins_and_restore() {
        let lab = Lab::new();
        let a = lab.0.join("a");
        let b = lab.0.join("b");
        let recovered = lab.0.join("recovered");
        let receiver = lab.0.join("receiver");
        let poller = lab.0.join("poller");
        let ip_leaf = lab.0.join("ip");
        let next = lab.0.join("next");
        let af = provision(&a, "site-a").unwrap();
        let bf = provision(&b, "site-b").unwrap();
        restore(&a, &recovered, "site-a", af).unwrap();
        let server = LocalRole::Receiver("receiver.example.invalid");
        let rf = issue_local(&recovered, &receiver, "site-a", af, server).unwrap();
        let pf = issue_local(&a, &poller, "site-a", af, LocalRole::Poller).unwrap();
        let ip = LocalRole::Receiver("127.0.0.1");
        let ipf = issue_local(&a, &ip_leaf, "site-a", af, ip).unwrap();
        assert_ne!(rf, pf);
        verify_local(&a, &receiver, "site-a", af, server, rf).unwrap();
        verify_local(&a, &ip_leaf, "site-a", af, ip, ipf).unwrap();
        verify_local(&a, &poller, "site-a", af, LocalRole::Poller, pf).unwrap();
        assert!(verify_local(&a, &receiver, "site-a", af, LocalRole::Poller, rf).is_err());
        assert!(verify_local(&a, &poller, "site-a", af, server, pf).is_err());
        assert!(verify_local(&b, &receiver, "site-b", bf, server, rf).is_err());
        assert!(verify_local(&a, &receiver, "site-a", af, server, pf).is_err());
        assert!(verify_local(
            &a,
            &receiver,
            "site-a",
            af,
            LocalRole::Receiver("wrong.example.invalid"),
            rf,
        )
        .is_err());
        assert!(issue_local(&a, &receiver, "site-a", af, server).is_err());
        let invalid_path = lab.0.join("invalid");
        assert!(issue_local(
            &a,
            &invalid_path,
            "site-a",
            af,
            LocalRole::Receiver("*.example.invalid"),
        )
        .is_err());
        assert!(!invalid_path.exists());
        assert!(!receiver_name("12345678-abcd-1234-abcd-123456789abc"));
        let nf = stage_rotation(&a, &next, "site-a", af).unwrap();
        assert!(verify_local(&next, &receiver, "site-a", nf, server, rf).is_err());
        // Public root verification must work without reading the root private key.
        fs::remove_file(a.join(KEY)).unwrap();
        verify_local(&a, &receiver, "site-a", af, server, rf).unwrap();
        assert!(issue_local(&a, &invalid_path, "site-a", af, server).is_err());
        assert!(!invalid_path.exists());
        verify(&b, "site-b", bf).unwrap();
    }
}
