//! Bounded decoder for the zlib frame returned by a registered pull agent.
use crate::agent_pki::{self, Fingerprint, LocalRole};
use miniz_oxide::{
    inflate::stream::{inflate, InflateState},
    DataFormat, MZFlush, MZStatus,
};

use ring::digest::{digest, SHA256};
use rustls::{
    client::{
        danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier},
        WebPkiServerVerifier,
    },
    pki_types::{CertificateDer, PrivatePkcs8KeyDer, ServerName, UnixTime},
    ClientConfig, DigitallySignedStruct, Error, RootCertStore, SignatureScheme,
};
use std::{
    io,
    net::{Ipv4Addr, SocketAddr},
    path::Path,
    sync::Arc,
    time::Duration,
};
use tokio::{io::AsyncReadExt, net::TcpStream, time::timeout};
use tokio_rustls::TlsConnector;

pub const MAX_FRAME_BYTES: usize = 2 * 1024 * 1024;
const MAX_PAYLOAD_BYTES: usize = 2 * 1024 * 1024;
const ZLIB_V1: [u8; 3] = [0, 0, 1];

#[derive(Debug, PartialEq, Eq)]
pub enum FrameError {
    Oversize,
    Header,
    Zlib,
    Text,
}

pub fn decode_frame(frame: &[u8]) -> Result<String, FrameError> {
    if frame.len() > MAX_FRAME_BYTES {
        return Err(FrameError::Oversize);
    }
    let compressed = frame
        .strip_prefix(&ZLIB_V1)
        .filter(|input| !input.is_empty())
        .ok_or(FrameError::Header)?;
    let mut output = vec![0; MAX_PAYLOAD_BYTES + 1];
    let mut state = InflateState::new_boxed(DataFormat::Zlib);
    let result = inflate(&mut state, compressed, &mut output, MZFlush::Finish);
    if result.bytes_written > MAX_PAYLOAD_BYTES {
        return Err(FrameError::Oversize);
    }
    if result.status != Ok(MZStatus::StreamEnd) || result.bytes_consumed != compressed.len() {
        return Err(FrameError::Zlib);
    }
    output.truncate(result.bytes_written);
    let text = String::from_utf8(output).map_err(|_| FrameError::Text)?;
    if !text.starts_with("<<<check_mk>>>\n") || !text.ends_with('\n') || text.contains('\0') {
        return Err(FrameError::Text);
    }
    Ok(text)
}

pub struct PullConfig<'a> {
    pub site: &'a str,
    pub ca: &'a Path,
    pub ca_pin: Fingerprint,
    pub poller: &'a Path,
    pub poller_pin: Fingerprint,
    pub uuid: &'a str,
    pub host: &'a str,
    pub agent_pin: Fingerprint,
}

#[derive(Debug)]
struct PinnedVerifier {
    delegate: Arc<WebPkiServerVerifier>,
    pin: Fingerprint,
}

impl ServerCertVerifier for PinnedVerifier {
    fn verify_server_cert(
        &self,
        certificate: &CertificateDer<'_>,
        intermediates: &[CertificateDer<'_>],
        name: &ServerName<'_>,
        ocsp: &[u8],
        now: UnixTime,
    ) -> Result<ServerCertVerified, Error> {
        if digest(&SHA256, certificate.as_ref()).as_ref() != self.pin.as_slice() {
            return Err(Error::InvalidCertificate(
                rustls::CertificateError::ApplicationVerificationFailure,
            ));
        }
        self.delegate
            .verify_server_cert(certificate, intermediates, name, ocsp, now)
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        certificate: &CertificateDer<'_>,
        signature: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, Error> {
        self.delegate
            .verify_tls12_signature(message, certificate, signature)
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        certificate: &CertificateDer<'_>,
        signature: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, Error> {
        self.delegate
            .verify_tls13_signature(message, certificate, signature)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.delegate.supported_verify_schemes()
    }
}

/// An explicit IPv4 policy for dynamic registered agents. Empty CIDRs preserve
/// the previous 127.0.0.1-only lab policy. Only RFC 1918 networks are allowed.
pub struct PullNetworkPolicy {
    ranges: Vec<(u32, u32, u8)>,
    cidrs: Vec<String>,
    ports: Vec<u16>,
}

impl PullNetworkPolicy {
    pub fn parse(cidrs: &[String], ports: &[u16]) -> Option<Self> {
        if cidrs.len() > 32 || ports.len() > 32 || ports.contains(&0) {
            return None;
        }
        let cidrs = if cidrs.is_empty() {
            vec!["127.0.0.1/32".to_owned()]
        } else {
            cidrs.to_vec()
        };
        let private = [(0x0a00_0000, 8u8), (0xac10_0000, 12), (0xc0a8_0000, 16)];
        let mut ranges = Vec::new();
        for cidr in &cidrs {
            let (ip, prefix) = cidr.split_once('/')?;
            let ip = ip.parse::<Ipv4Addr>().ok()?;
            let prefix = prefix.parse::<u8>().ok()?;
            if prefix == 0 || prefix > 32 || format!("{ip}/{prefix}") != *cidr {
                return None;
            }
            let base = u32::from(ip);
            let mask = u32::MAX << (32 - prefix);
            if base & !mask != 0
                || !(ip == Ipv4Addr::LOCALHOST && prefix == 32
                    || private.iter().any(|&(network, bits)| {
                        prefix >= bits && base & (u32::MAX << (32 - bits)) == network
                    }))
            {
                return None;
            }
            ranges.push((base, mask, prefix));
        }
        Some(Self {
            ranges,
            cidrs,
            ports: ports.to_vec(),
        })
    }

    pub fn allows(&self, address: SocketAddr) -> bool {
        let SocketAddr::V4(address) = address else {
            return false;
        };
        self.ports.contains(&address.port()) && self.allows_ip((*address.ip()).into())
    }

    pub fn allows_ip(&self, ip: std::net::IpAddr) -> bool {
        let std::net::IpAddr::V4(ip) = ip else {
            return false;
        };
        let ip = u32::from(ip);
        self.ranges.iter().any(|&(base, mask, prefix)| {
            ip & mask == base && (prefix > 30 || (ip != base && ip != (base | !mask)))
        })
    }

    pub fn cidrs(&self) -> Vec<String> {
        self.cidrs.clone()
    }

    pub fn ports(&self) -> Vec<String> {
        self.ports.iter().map(u16::to_string).collect()
    }
}

pub struct AgentPull {
    connector: TlsConnector,
    name: ServerName<'static>,
    host: String,
}

fn invalid_identity() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "invalid pull TLS identity")
}

impl AgentPull {
    pub fn new(config: PullConfig<'_>) -> io::Result<Self> {
        if !agent_pki::valid_agent_uuid(config.uuid) || !crate::valid_id(config.host) {
            return Err(invalid_identity());
        }
        let name = ServerName::try_from(config.uuid.to_owned()).map_err(|_| invalid_identity())?;
        let root = agent_pki::public_root(config.ca, config.site, config.ca_pin)?;
        let poller = agent_pki::load_local_identity(
            config.ca,
            config.poller,
            config.site,
            config.ca_pin,
            LocalRole::Poller,
            config.poller_pin,
        )?;
        let mut roots = RootCertStore::empty();
        roots.add(root.into()).map_err(|_| invalid_identity())?;
        // Match the receiver's existing classical TLS provider.
        #[allow(deprecated)]
        let provider = Arc::new(rustls::crypto::ring::default_provider());
        let delegate =
            WebPkiServerVerifier::builder_with_provider(Arc::new(roots), provider.clone())
                .build()
                .map_err(|_| invalid_identity())?;
        let tls = ClientConfig::builder_with_provider(provider)
            .with_safe_default_protocol_versions()
            .map_err(|_| invalid_identity())?
            .dangerous()
            .with_custom_certificate_verifier(Arc::new(PinnedVerifier {
                delegate,
                pin: config.agent_pin,
            }))
            .with_client_auth_cert(
                vec![poller.cert.into()],
                PrivatePkcs8KeyDer::from(poller.key.to_vec()).into(),
            )
            .map_err(|_| invalid_identity())?;
        Ok(Self {
            connector: TlsConnector::from(Arc::new(tls)),
            name,
            host: config.host.to_owned(),
        })
    }

    /// Static targets retain the original loopback restriction.
    pub async fn fetch(&self, address: SocketAddr) -> io::Result<String> {
        if !address.ip().is_loopback() {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "agent pull lab requires loopback",
            ));
        }
        self.fetch_verified(address).await
    }

    pub async fn fetch_dynamic(
        &self,
        address: SocketAddr,
        policy: &PullNetworkPolicy,
    ) -> io::Result<String> {
        if !policy.allows(address) {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "agent pull address or port outside explicit network policy",
            ));
        }
        self.fetch_verified(address).await
    }

    async fn fetch_verified(&self, address: SocketAddr) -> io::Result<String> {
        let frame = timeout(Duration::from_secs(8), async {
            let mut socket = TcpStream::connect(address).await?;
            let mut preamble = [0; 2];
            socket.read_exact(&mut preamble).await?;
            if &preamble != b"16" {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    "invalid agent TLS preamble",
                ));
            }
            let stream = self.connector.connect(self.name.clone(), socket).await?;
            let mut bytes = Vec::new();
            stream
                .take(MAX_FRAME_BYTES as u64 + 1)
                .read_to_end(&mut bytes)
                .await?;
            Ok::<_, io::Error>(bytes)
        })
        .await
        .map_err(|_| io::Error::new(io::ErrorKind::TimedOut, "agent pull deadline exceeded"))??;
        let text = decode_frame(&frame)
            .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "invalid agent frame"))?;
        let mut host_names = text
            .lines()
            .skip(1)
            .take_while(|line| !line.starts_with("<<<"))
            .filter_map(|line| line.strip_prefix("Hostname:"));
        if !host_names
            .next()
            .is_some_and(|name| name.trim().eq_ignore_ascii_case(&self.host))
            || host_names.next().is_some()
        {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "agent hostname does not match the target",
            ));
        }
        Ok(text)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use miniz_oxide::deflate::compress_to_vec_zlib;

    #[test]
    fn explicit_private_network_and_port_policy() {
        let legacy = PullNetworkPolicy::parse(&[], &[6556]).unwrap();
        assert!(legacy.allows("127.0.0.1:6556".parse().unwrap()));
        assert!(!legacy.allows("127.0.0.2:6556".parse().unwrap()));
        assert!(!legacy.allows("192.168.250.10:6556".parse().unwrap()));
        let policy = PullNetworkPolicy::parse(&["192.168.250.0/24".into()], &[6556]).unwrap();
        assert!(policy.allows("192.168.250.10:6556".parse().unwrap()));
        for denied in [
            "192.168.250.0:6556",
            "192.168.250.255:6556",
            "192.168.250.10:8081",
            "192.168.251.10:6556",
            "169.254.169.254:6556",
            "127.0.0.1:6556",
            "[::ffff:192.168.250.10]:6556",
        ] {
            assert!(!policy.allows(denied.parse().unwrap()));
        }
        for invalid in [
            "0.0.0.0/0",
            "192.168.250.10/24",
            "192.168.0.0/15",
            "172.0.0.0/8",
            "169.254.0.0/16",
            "127.0.0.0/8",
            "224.0.0.0/4",
            "::1/128",
        ] {
            assert!(PullNetworkPolicy::parse(&[invalid.into()], &[6556]).is_none());
        }
        assert!(PullNetworkPolicy::parse(&[], &[0]).is_none());
    }

    fn frame(payload: &[u8]) -> Vec<u8> {
        let mut data = ZLIB_V1.to_vec();
        data.extend(compress_to_vec_zlib(payload, 1));
        data
    }

    #[test]
    fn decodes_only_one_complete_checked_zlib_stream() {
        let text = "<<<check_mk>>>\nHostname: lab\n<<<local:sep(0)>>>\n";
        let valid = frame(text.as_bytes());
        assert_eq!(decode_frame(&valid).unwrap(), text);
        assert_eq!(
            decode_frame(&valid[..valid.len() - 1]),
            Err(FrameError::Zlib)
        );
        let mut trailing = valid.clone();
        trailing.extend_from_slice(&valid[ZLIB_V1.len()..]);
        assert_eq!(decode_frame(&trailing), Err(FrameError::Zlib));
        let mut corrupted = valid.clone();
        *corrupted.last_mut().unwrap() ^= 1;
        assert_eq!(decode_frame(&corrupted), Err(FrameError::Zlib));
        let mut wrong_version = valid;
        wrong_version[2] = 2;
        assert_eq!(decode_frame(&wrong_version), Err(FrameError::Header));
        assert_eq!(
            decode_frame(&frame(b"<<<check_mk>>>\n\xff\n")),
            Err(FrameError::Text)
        );
    }

    #[test]
    fn pinned_verifier_still_requires_valid_time_and_trusted_chain() {
        use rcgen::{date_time_ymd, BasicConstraints, CertificateParams, IsCa, KeyPair};

        let mut root = CertificateParams::new(Vec::<String>::new()).unwrap();
        root.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        root.not_before = date_time_ymd(2020, 1, 1);
        root.not_after = date_time_ymd(2040, 1, 1);
        let key = KeyPair::generate().unwrap();
        let issuer = root.clone().self_signed(&key).unwrap();
        let foreign = root.self_signed(&KeyPair::generate().unwrap()).unwrap();
        let uuid = "12345678-1234-4234-8234-123456789abc";
        let name = ServerName::try_from(uuid).unwrap();
        let mut leaf = CertificateParams::new(vec![uuid.to_owned()]).unwrap();
        leaf.not_before = date_time_ymd(2020, 1, 2);
        leaf.not_after = date_time_ymd(2030, 1, 1);
        leaf.extended_key_usages = vec![rcgen::ExtendedKeyUsagePurpose::ServerAuth];
        let issued = leaf
            .signed_by(&KeyPair::generate().unwrap(), &issuer, &key)
            .unwrap();
        let pin = digest(&SHA256, issued.der().as_ref())
            .as_ref()
            .try_into()
            .unwrap();
        let verifier = |anchor: &rcgen::Certificate| {
            let mut roots = RootCertStore::empty();
            roots.add(anchor.der().clone()).unwrap();
            #[allow(deprecated)]
            let provider = Arc::new(rustls::crypto::ring::default_provider());
            PinnedVerifier {
                delegate: WebPkiServerVerifier::builder_with_provider(Arc::new(roots), provider)
                    .build()
                    .unwrap(),
                pin,
            }
        };
        let time = |year| {
            UnixTime::since_unix_epoch(Duration::from_secs(
                date_time_ymd(year, 1, 1).unix_timestamp() as u64,
            ))
        };
        let trusted = verifier(&issuer);
        assert!(trusted
            .verify_server_cert(issued.der(), &[], &name, &[], time(2026))
            .is_ok());
        assert!(trusted
            .verify_server_cert(issued.der(), &[], &name, &[], time(2031))
            .is_err());
        assert!(verifier(&foreign)
            .verify_server_cert(issued.der(), &[], &name, &[], time(2026))
            .is_err());
    }

    #[test]
    fn bounds_compressed_and_decompressed_sizes() {
        let mut payload = b"<<<check_mk>>>\n".to_vec();
        payload.resize(MAX_PAYLOAD_BYTES - 1, b'x');
        payload.push(b'\n');
        assert_eq!(
            decode_frame(&frame(&payload)).unwrap().len(),
            MAX_PAYLOAD_BYTES
        );
        payload.push(b'\n');
        assert_eq!(decode_frame(&frame(&payload)), Err(FrameError::Oversize));
        assert_eq!(
            decode_frame(&vec![0; MAX_FRAME_BYTES + 1]),
            Err(FrameError::Oversize)
        );
    }
}
