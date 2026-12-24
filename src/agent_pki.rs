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

fn validate(site: &str, cert: &[u8], key: &[u8], expected: Fingerprint) -> io::Result<()> {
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
    let mut dn = DistinguishedName::new();
    dn.push(DnType::OrganizationName, ORGANIZATION);
    dn.push(DnType::CommonName, site_cn(site)?);
    let now = OffsetDateTime::now_utc();
    let mut params = CertificateParams::new(Vec::<String>::new()).map_err(|_| invalid())?;
    params.distinguished_name = dn;
    params.not_before = now - Duration::minutes(5);
    params.not_after = now + Duration::days(3650);
    params.is_ca = IsCa::Ca(BasicConstraints::Constrained(0));
    params.key_usages = vec![KeyUsagePurpose::KeyCertSign, KeyUsagePurpose::CrlSign];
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
}
