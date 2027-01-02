//! Opt-in HTTPS transport for a disposable registration lab.
//! No production listener or default configuration uses this module yet.
use crate::{
    agent_pki::{self, Fingerprint, LocalRole},
    agent_pull::PullNetworkPolicy,
    agent_registration::{EnrollmentAuthority, RegisterError},
};
use http_body_util::{BodyExt, Full, Limited};
use hyper::{
    body::{Bytes, Incoming},
    header,
    server::conn::http1,
    service::service_fn,
    Method, Request, Response, StatusCode,
};
use hyper_util::rt::TokioIo;
use rustls::{
    pki_types::PrivatePkcs8KeyDer, server::WebPkiClientVerifier, RootCertStore, ServerConfig,
};
use std::{convert::Infallible, io, path::PathBuf, sync::Arc, time::Duration};
use tokio::{
    net::{TcpListener, TcpStream},
    sync::oneshot,
    task::JoinSet,
    time::{timeout, Instant},
};
use tokio_postgres::Client;
use tokio_rustls::TlsAcceptor;

const MAX_CONNECTIONS: usize = 16;
const ACCEPTS_PER_SECOND: usize = 32;
const BODY_LIMIT: usize = 16 * 1024;

pub struct ReceiverConfig {
    pub site: String,
    pub ca: PathBuf,
    pub ca_pin: Fingerprint,
    pub leaf: PathBuf,
    pub leaf_pin: Fingerprint,
    pub name: String,
}

pub struct AgentReceiver {
    path: String,
    renewal_path: String,
    site: String,
    name: String,
    authority: EnrollmentAuthority,
    db: Arc<Client>,
    tls: TlsAcceptor,
}

fn invalid_tls() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "invalid receiver TLS identity")
}

fn response(status: StatusCode, body: Bytes) -> Response<Full<Bytes>> {
    let mut response = Response::new(Full::new(body));
    *response.status_mut() = status;
    response.headers_mut().insert(
        header::CONTENT_TYPE,
        header::HeaderValue::from_static("application/json"),
    );
    response.headers_mut().insert(
        header::CACHE_CONTROL,
        header::HeaderValue::from_static("no-store"),
    );
    response
}

fn rejected(status: StatusCode, detail: &'static str) -> Response<Full<Bytes>> {
    response(status, Bytes::from_static(detail.as_bytes()))
}

impl AgentReceiver {
    /// Load only the pinned receiver key and CA for this configured site.
    /// The supplied DB connection must be dedicated and have a statement timeout.
    pub fn new(config: ReceiverConfig, db: Arc<Client>) -> io::Result<Self> {
        let authority =
            EnrollmentAuthority::new(config.site.clone(), config.ca.clone(), config.ca_pin)?;
        let identity = agent_pki::load_local_identity(
            &config.ca,
            &config.leaf,
            &config.site,
            config.ca_pin,
            LocalRole::Receiver(&config.name),
            config.leaf_pin,
        )?;
        // Use the existing locked ring provider for this lab. It has no
        // post-quantum KEM support; migration to another provider is separate.
        #[allow(deprecated)]
        let provider = Arc::new(rustls::crypto::ring::default_provider());
        let root = agent_pki::public_root(&config.ca, &config.site, config.ca_pin)?;
        let mut roots = RootCertStore::empty();
        roots.add(root.into()).map_err(|_| invalid_tls())?;
        let clients =
            WebPkiClientVerifier::builder_with_provider(Arc::new(roots), provider.clone())
                .allow_unauthenticated()
                .build()
                .map_err(|_| invalid_tls())?;
        let tls = ServerConfig::builder_with_provider(provider)
            .with_safe_default_protocol_versions()
            .map_err(|_| invalid_tls())?
            .with_client_cert_verifier(clients)
            .with_single_cert(
                vec![identity.cert.into()],
                PrivatePkcs8KeyDer::from(identity.key.to_vec()).into(),
            )
            .map_err(|_| invalid_tls())?;

        Ok(Self {
            path: format!("/{}/agent-receiver/register_existing_token", config.site),
            renewal_path: format!("/{}/agent-receiver/renew_certificate/", config.site),
            site: config.site,
            name: config.name,
            authority,
            db,
            tls: TlsAcceptor::from(Arc::new(tls)),
        })
    }

    async fn request(&self, req: Request<Incoming>, peer: Option<&[u8]>) -> Response<Full<Bytes>> {
        let path = req.uri().path();
        let renewal = path
            .strip_prefix(self.renewal_path.as_str())
            .filter(|uuid| agent_pki::valid_agent_uuid(uuid))
            .map(str::to_owned);
        if (path != self.path && renewal.is_none())
            || req.uri().query().is_some()
            || req.uri().scheme().is_some()
            || req.uri().authority().is_some()
        {
            return rejected(StatusCode::NOT_FOUND, r#"{"detail":"not found"}"#);
        }
        if req.method() != Method::POST {
            return rejected(
                StatusCode::METHOD_NOT_ALLOWED,
                r#"{"detail":"method not allowed"}"#,
            );
        }
        let (parts, body) = req.into_parts();
        let auth_headers = parts.headers.get_all(header::AUTHORIZATION);
        let mut auth = auth_headers.iter();
        let authorization = auth.next().and_then(|value| value.to_str().ok());
        if renewal.is_some() {
            if peer.is_none() || parts.headers.contains_key(header::AUTHORIZATION) {
                return rejected(StatusCode::UNAUTHORIZED, r#"{"detail":"renewal denied"}"#);
            }
        } else if authorization.is_none() || auth.next().is_some() {
            return rejected(
                StatusCode::UNAUTHORIZED,
                r#"{"detail":"registration denied"}"#,
            );
        }
        let mime = parts
            .headers
            .get(header::CONTENT_TYPE)
            .and_then(|h| h.to_str().ok());
        if mime != Some("application/json") {
            return rejected(
                StatusCode::UNSUPPORTED_MEDIA_TYPE,
                r#"{"detail":"expected application/json"}"#,
            );
        }
        let Ok(body) = Limited::new(body, BODY_LIMIT).collect().await else {
            return rejected(
                StatusCode::PAYLOAD_TOO_LARGE,
                r#"{"detail":"invalid or oversized body"}"#,
            );
        };
        let body = body.to_bytes();
        let result = if let Some(uuid) = renewal {
            let reply = self
                .authority
                .renew(
                    &self.db,
                    &uuid,
                    peer.expect("missing verified peer rejected"),
                    &body,
                )
                .await;
            reply.and_then(|value| {
                serde_json::to_vec(&value).map_err(|_| RegisterError::Unavailable)
            })
        } else {
            let reply = self
                .authority
                .register(
                    &self.db,
                    &self.site,
                    authorization.expect("validated header"),
                    &body,
                )
                .await;
            reply.and_then(|value| {
                serde_json::to_vec(&value).map_err(|_| RegisterError::Unavailable)
            })
        };
        match result {
            Ok(json) => response(StatusCode::OK, Bytes::from(json)),
            Err(RegisterError::BadRequest) => rejected(
                StatusCode::BAD_REQUEST,
                r#"{"detail":"invalid registration request"}"#,
            ),
            Err(RegisterError::Denied) => rejected(
                StatusCode::UNAUTHORIZED,
                r#"{"detail":"registration denied"}"#,
            ),
            Err(RegisterError::Busy) => rejected(
                StatusCode::TOO_MANY_REQUESTS,
                r#"{"detail":"registration busy"}"#,
            ),
            Err(RegisterError::Unavailable) => rejected(
                StatusCode::SERVICE_UNAVAILABLE,
                r#"{"detail":"registration unavailable"}"#,
            ),
        }
    }

    async fn connection(self: Arc<Self>, stream: TcpStream) {
        // Bound TLS handshake and total connection duration, including body and DB work.
        let _ = timeout(Duration::from_secs(15), async {
            let Ok(Ok(tls)) = timeout(Duration::from_secs(3), self.tls.accept(stream)).await else {
                return;
            };
            let peer = tls
                .get_ref()
                .1
                .peer_certificates()
                .and_then(|chain| chain.first())
                .map(|leaf| Bytes::copy_from_slice(leaf.as_ref()));
            let service = service_fn(move |req| {
                let receiver = self.clone();
                let peer = peer.clone();
                async move { Ok::<_, Infallible>(receiver.request(req, peer.as_deref()).await) }
            });
            let _ = http1::Builder::new()
                .keep_alive(false)
                .max_buf_size(8192)
                .max_headers(32)
                .serve_connection(TokioIo::new(tls), service)
                .await;
        })
        .await;
    }

    /// Start only in a disposable loopback lab, with an explicit listener and shutdown.
    /// No plaintext fallback. Each connection serves at most one HTTP request.
    pub async fn run(
        self,
        listener: TcpListener,
        shutdown: oneshot::Receiver<()>,
    ) -> io::Result<()> {
        self.run_inner(listener, shutdown, None, None).await
    }

    /// Explicit private IPv4 lab only; validate the bind and each peer before TLS.
    pub async fn run_private(
        self,
        listener: TcpListener,
        shutdown: oneshot::Receiver<()>,
        policy: PullNetworkPolicy,
    ) -> io::Result<()> {
        self.run_inner(listener, shutdown, Some(policy), None).await
    }

    /// The certificate matches the explicitly published LAN address after Docker DNAT.
    pub async fn run_published(
        self,
        listener: TcpListener,
        shutdown: oneshot::Receiver<()>,
        policy: PullNetworkPolicy,
        published: std::net::Ipv4Addr,
    ) -> io::Result<()> {
        self.run_inner(listener, shutdown, Some(policy), Some(published))
            .await
    }

    async fn run_inner(
        self,
        listener: TcpListener,
        mut shutdown: oneshot::Receiver<()>,
        policy: Option<PullNetworkPolicy>,
        published: Option<std::net::Ipv4Addr>,
    ) -> io::Result<()> {
        let bind = listener.local_addr()?;
        let allowed = match &policy {
            None => bind.ip().is_loopback(),
            Some(policy) => {
                !bind.ip().is_loopback()
                    && policy.allows(bind)
                    && match published {
                        Some(ip) => ip.is_private() && self.name == ip.to_string(),
                        None => self.name == bind.ip().to_string(),
                    }
            }
        };
        if !allowed {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "receiver address outside explicit lab policy",
            ));
        }
        let receiver = Arc::new(self);
        let mut tasks = JoinSet::new();
        let mut window = Instant::now();
        let mut accepted = 0;
        let result = loop {
            tokio::select! {
                _ = &mut shutdown => break Ok(()),
                completed = tasks.join_next(), if !tasks.is_empty() => {
                    if matches!(completed, Some(Err(_))) {
                        break Err(io::Error::other("receiver connection task failed"));
                    }
                },
                incoming = listener.accept() => {
                    let (stream, peer) = match incoming {
                        Ok(pair) => pair,
                        Err(error) => break Err(error),
                    };
                    if policy.as_ref().is_some_and(|policy| !policy.allows_ip(peer.ip())) {
                        continue;
                    }
                    if window.elapsed() >= Duration::from_secs(1) {
                        window = Instant::now();
                        accepted = 0;
                    }
                    if tasks.len() < MAX_CONNECTIONS && accepted < ACCEPTS_PER_SECOND {
                        accepted += 1;
                        tasks.spawn(receiver.clone().connection(stream));
                    }
                    // Over-limit sockets close without a handshake or database work.
                }
            }
        };
        tasks.abort_all();
        while tasks.join_next().await.is_some() {}
        result
    }
}
