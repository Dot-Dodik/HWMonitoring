use super::{GoogleIdentity, GoogleTokenKeys};
use crate::authentication::{OidcAttempt, OidcSecrets};
use http_body_util::{BodyExt, Full, Limited};
use hyper::{body::Bytes, client::conn::http1, Request, StatusCode};
use hyper_util::rt::TokioIo;
use rustls::{pki_types::ServerName, ClientConfig, RootCertStore};
use serde::Deserialize;
use std::{
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use tokio::{
    net::{TcpStream, ToSocketAddrs},
    task::JoinSet,
    time::timeout,
};
use tokio_rustls::TlsConnector;
use url::{form_urlencoded, Url};
use zeroize::Zeroizing;

const AUTHORIZATION_URL: &str = "https://accounts.google.com/o/oauth2/v2/auth";
const TOKEN_HOST: &str = "oauth2.googleapis.com";
const TOKEN_PATH: &str = "/token";
const JWKS_HOST: &str = "www.googleapis.com";
const JWKS_PATH: &str = "/oauth2/v3/certs";

pub struct GoogleClient {
    client_id: String,
    client_secret: Zeroizing<String>,
    redirect_uri: Url,
    connector: TlsConnector,
    #[cfg(all(feature = "oidc-loopback-lab", target_os = "linux"))]
    lab_port: Option<u16>,
}

#[derive(Debug)]
pub enum GoogleClientError {
    Configuration,
    Provider,
    Token,
}

#[derive(Deserialize)]
struct TokenResponse {
    id_token: String,
}

impl GoogleClient {
    pub fn new(
        client_id: String,
        client_secret: Zeroizing<String>,
        redirect_uri: Url,
    ) -> Result<Self, GoogleClientError> {
        let mut roots = RootCertStore::empty();
        roots.add_parsable_certificates(rustls_native_certs::load_native_certs().certs);
        Self::with_roots(client_id, client_secret, redirect_uri, roots)
    }

    fn with_roots(
        client_id: String,
        client_secret: Zeroizing<String>,
        redirect_uri: Url,
        roots: RootCertStore,
    ) -> Result<Self, GoogleClientError> {
        if !(1..=512).contains(&client_id.len())
            || !(1..=512).contains(&client_secret.len())
            || redirect_uri.scheme() != "https"
            || redirect_uri.host().is_none()
            || !redirect_uri.username().is_empty()
            || redirect_uri.password().is_some()
            || redirect_uri.query().is_some()
            || redirect_uri.fragment().is_some()
            || redirect_uri.path() != "/api/auth/google/callback"
            || roots.is_empty()
        {
            return Err(GoogleClientError::Configuration);
        }
        // Match the existing locked TLS provider used by the agent.
        #[allow(deprecated)]
        let provider = Arc::new(rustls::crypto::ring::default_provider());
        let config = ClientConfig::builder_with_provider(provider)
            .with_safe_default_protocol_versions()
            .map_err(|_| GoogleClientError::Configuration)?
            .with_root_certificates(roots)
            .with_no_client_auth();
        Ok(Self {
            client_id,
            client_secret,
            redirect_uri,
            connector: TlsConnector::from(Arc::new(config)),
            #[cfg(all(feature = "oidc-loopback-lab", target_os = "linux"))]
            lab_port: None,
        })
    }

    #[cfg(all(feature = "oidc-loopback-lab", target_os = "linux"))]
    pub fn with_loopback_lab(mut self, port: u16) -> Result<Self, GoogleClientError> {
        if port == 0 || !is_disposable_loopback() {
            return Err(GoogleClientError::Configuration);
        }
        self.lab_port = Some(port);
        Ok(self)
    }

    pub fn authorization_url(&self, attempt: &OidcAttempt) -> Url {
        let mut url = Url::parse(AUTHORIZATION_URL).expect("Google authorization URL");
        #[cfg(all(feature = "oidc-loopback-lab", target_os = "linux"))]
        if let Some(port) = self.lab_port {
            url.set_host(Some("localhost")).expect("lab host");
            url.set_port(Some(port)).expect("lab port");
        }
        url.query_pairs_mut()
            .append_pair("client_id", &self.client_id)
            .append_pair("redirect_uri", self.redirect_uri.as_str())
            .append_pair("response_type", "code")
            .append_pair("scope", "openid")
            .append_pair("state", attempt.state())
            .append_pair("nonce", attempt.nonce())
            .append_pair("code_challenge", &attempt.challenge())
            .append_pair("code_challenge_method", "S256");
        url
    }

    fn code_form(&self, code: &str, verifier: &str) -> Zeroizing<Vec<u8>> {
        let mut form = form_urlencoded::Serializer::new(String::new());
        form.append_pair("code", code)
            .append_pair("client_id", &self.client_id)
            .append_pair("client_secret", &self.client_secret)
            .append_pair("redirect_uri", self.redirect_uri.as_str())
            .append_pair("grant_type", "authorization_code")
            .append_pair("code_verifier", verifier);
        Zeroizing::new(form.finish().into_bytes())
    }

    /// The caller must consume the browser-bound attempt before exchanging the code.
    pub async fn exchange(
        &self,
        code: &str,
        secrets: &OidcSecrets,
    ) -> Result<GoogleIdentity, GoogleClientError> {
        if !(1..=2048).contains(&code.len()) || !code.bytes().all(|byte| byte.is_ascii_graphic()) {
            return Err(GoogleClientError::Token);
        }
        let form = self.code_form(code, &secrets.verifier);
        let request = Request::post(TOKEN_PATH)
            .header("host", TOKEN_HOST)
            .header("content-type", "application/x-www-form-urlencoded")
            .body(Full::new(Bytes::from_owner(form)))
            .map_err(|_| GoogleClientError::Configuration)?;
        let response = self.provider_request(TOKEN_HOST, request, 32_768).await?;
        let token: TokenResponse =
            serde_json::from_slice(&response).map_err(|_| GoogleClientError::Token)?;
        let token = Zeroizing::new(token.id_token);

        let request = Request::get(JWKS_PATH)
            .header("host", JWKS_HOST)
            .body(Full::new(Bytes::new()))
            .map_err(|_| GoogleClientError::Configuration)?;
        let jwks = self.provider_request(JWKS_HOST, request, 65_536).await?;
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|_| GoogleClientError::Configuration)?
            .as_secs();
        let keys =
            GoogleTokenKeys::from_trusted_jwks(&jwks).map_err(|_| GoogleClientError::Token)?;
        keys.verify(&token, &self.client_id, &secrets.nonce, now)
            .map_err(|_| GoogleClientError::Token)
    }

    async fn provider_request(
        &self,
        host: &'static str,
        request: Request<Full<Bytes>>,
        max_bytes: usize,
    ) -> Result<Bytes, GoogleClientError> {
        #[cfg(all(feature = "oidc-loopback-lab", target_os = "linux"))]
        if let Some(port) = self.lab_port {
            return self
                .request(
                    "localhost",
                    (std::net::Ipv4Addr::LOCALHOST, port),
                    request,
                    max_bytes,
                )
                .await;
        }
        self.request(host, (host, 443), request, max_bytes).await
    }

    async fn request(
        &self,
        host: &'static str,
        address: impl ToSocketAddrs,
        request: Request<Full<Bytes>>,
        max_bytes: usize,
    ) -> Result<Bytes, GoogleClientError> {
        timeout(Duration::from_secs(6), async {
            let target =
                ServerName::try_from(host).map_err(|_| GoogleClientError::Configuration)?;
            let tcp = TcpStream::connect(address)
                .await
                .map_err(|_| GoogleClientError::Provider)?;
            let tls = self
                .connector
                .connect(target, tcp)
                .await
                .map_err(|_| GoogleClientError::Provider)?;
            let (mut sender, connection) = http1::handshake(TokioIo::new(tls))
                .await
                .map_err(|_| GoogleClientError::Provider)?;
            let mut tasks = JoinSet::new();
            tasks.spawn(connection);
            let response = sender
                .send_request(request)
                .await
                .map_err(|_| GoogleClientError::Provider)?;
            if response.status() != StatusCode::OK {
                return Err(GoogleClientError::Provider);
            }
            Limited::new(response.into_body(), max_bytes)
                .collect()
                .await
                .map(|body| body.to_bytes())
                .map_err(|_| GoogleClientError::Provider)
        })
        .await
        .map_err(|_| GoogleClientError::Provider)?
    }
}

#[cfg(all(feature = "oidc-loopback-lab", target_os = "linux"))]
fn is_disposable_loopback() -> bool {
    // SAFETY: geteuid takes no arguments and has no side effects.
    if unsafe { libc::geteuid() } == 0 {
        return false;
    }
    let Ok(interfaces) = std::fs::read_to_string("/proc/net/dev") else {
        return false;
    };
    let mut names = interfaces
        .lines()
        .skip(2)
        .filter_map(|line| line.split_once(':').map(|(name, _)| name.trim()));
    if names.next() != Some("lo") || names.next().is_some() {
        return false;
    }
    let Ok(status) = std::fs::read_to_string("/proc/self/status") else {
        return false;
    };
    let capless = status
        .lines()
        .find_map(|line| line.strip_prefix("CapEff:"))
        .is_some_and(|value| !value.trim().is_empty() && value.trim().bytes().all(|c| c == b'0'));
    let Ok(mounts) = std::fs::read_to_string("/proc/self/mountinfo") else {
        return false;
    };
    capless
        && mounts.lines().any(|line| {
            let mut fields = line.split_whitespace().skip(4);
            fields.next() == Some("/")
                && fields
                    .next()
                    .is_some_and(|flags| flags.split(',').any(|flag| flag == "ro"))
        })
}

#[cfg(test)]
mod tests {
    use super::*;
    use hyper::{server::conn::http1 as server_http1, service::service_fn, Response};
    use rustls::{pki_types::PrivatePkcs8KeyDer, ServerConfig};
    use std::{collections::BTreeMap, convert::Infallible};
    use tokio::net::TcpListener;
    use tokio_rustls::TlsAcceptor;

    fn configs() -> (GoogleClient, TlsAcceptor) {
        let ca = rcgen::generate_simple_self_signed(vec!["provider.test".into()]).unwrap();
        let mut roots = RootCertStore::empty();
        roots.add(ca.cert.der().clone()).unwrap();
        let redirect = Url::parse("https://monitor.test/api/auth/google/callback").unwrap();
        let client = GoogleClient::with_roots(
            "fixture-client".into(),
            Zeroizing::new("fixture-secret".into()),
            redirect,
            roots,
        )
        .unwrap();
        #[allow(deprecated)]
        let provider = Arc::new(rustls::crypto::ring::default_provider());
        let server = ServerConfig::builder_with_provider(provider)
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_no_client_auth()
            .with_single_cert(
                vec![ca.cert.der().clone()],
                PrivatePkcs8KeyDer::from(ca.key_pair.serialize_der()).into(),
            )
            .unwrap();
        (client, TlsAcceptor::from(Arc::new(server)))
    }

    #[test]
    fn authorization_and_exchange_parameters_use_the_original_attempt() {
        let (client, _) = configs();
        let attempt = OidcAttempt::new().unwrap();
        let url = client.authorization_url(&attempt);
        assert_eq!(url.host_str(), Some("accounts.google.com"));
        let query: BTreeMap<_, _> = url.query_pairs().into_owned().collect();
        assert_eq!(query["code_challenge"], attempt.challenge());
        assert_eq!(query["code_challenge_method"], "S256");
        assert_eq!(query["state"], attempt.state());
        assert_eq!(query["nonce"], attempt.nonce());
        assert_eq!(query["scope"], "openid");
        assert!(!query.contains_key("client_secret"));
        assert!(!query.contains_key("code_verifier"));

        let form = client.code_form("part+part&data", attempt.verifier());
        let pairs: BTreeMap<_, _> = form_urlencoded::parse(&form).into_owned().collect();
        assert_eq!(pairs["code"], "part+part&data");
        assert_eq!(pairs["code_verifier"], attempt.verifier());
        assert_eq!(pairs["redirect_uri"], query["redirect_uri"]);
        assert_eq!(pairs["grant_type"], "authorization_code");
    }

    #[tokio::test]
    async fn provider_http_uses_local_tls_hostname_and_body_bounds() {
        let (client, acceptor) = configs();
        for (status, cert_name, limit, success) in [
            (StatusCode::OK, "provider.test", 16, true),
            (StatusCode::OK, "provider.test", 3, false),
            (StatusCode::FOUND, "provider.test", 16, false),
            (StatusCode::OK, "wrong.test", 16, false),
        ] {
            let listener = TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
            let address = listener.local_addr().unwrap();
            let acceptor = acceptor.clone();
            let mut tasks = JoinSet::new();
            tasks.spawn(async move {
                let (socket, _) = listener.accept().await.unwrap();
                if let Ok(tls) = acceptor.accept(socket).await {
                    let service = service_fn(move |_| async move {
                        let response = Response::builder()
                            .status(status)
                            .body(Full::new(Bytes::from_static(b"{}\r\n")))
                            .unwrap();
                        Ok::<_, Infallible>(response)
                    });
                    let _ = server_http1::Builder::new()
                        .serve_connection(TokioIo::new(tls), service)
                        .await;
                }
            });
            let request = Request::get("/fixture")
                .header("host", cert_name)
                .body(Full::new(Bytes::new()))
                .unwrap();
            let result = client.request(cert_name, address, request, limit).await;
            assert_eq!(result.is_ok(), success, "{status} {cert_name} {limit}");
        }
    }
}
