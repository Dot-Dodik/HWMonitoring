# Integrasi cmkagent-rust · Kandidat 0.3.1

Baseline HWMonitoring: [`a302e34`](https://github.com/Dot-Dodik/HWMonitoring/commit/a302e34587f8da7ad4bd2370b501d1949c783f9f213cb19c87480e545ab124d9), versi paket 0.3.0. Acuan agen: [`7184ff2`](https://github.com/Dot-Dodik/cmkagent-rust/commit/7184ff2a2c987ceec99f07ed43304e03a22e9337), workspace 1.0.2. Tahap A memeriksa sumber desktop, bukan binary yang terpasang di perangkat.

## Kontrak wire

| Bagian | Kontrak dari kode agen |
|---|---|
| Registrasi | HTTPS POST `/{site}/agent-receiver/register_existing_token`, header `Authorization: CMK-TOKEN <token>`. Alternatif lama: `register_existing` dengan Basic. JSON: `uuid`, `csr`, `host_name`. |
| CSR | RSA 4096, PKCS#10 dengan satu CN UUID; kunci privat dibuat dan tetap di agen. |
| Respons | JSON `root_cert`, `agent_cert`, `connection_mode`. Agen memeriksa kecocokan kunci, UUID, waktu berlaku dan rantai CA sebelum menyimpan. |
| Port | Agen mendukung port eksplisit; discovery bawaan dapat memakai HTTP dan kembali ke 8000. Untuk HWMonitoring gunakan 8001 yang dapat dikonfigurasi; hindari discovery lama serta konflik port. |
| Identitas | Registry pull memakai kunci `server/site` dan menyimpan UUID, certificate, private_key, root_cert, receiver_port. Nama host dalam payload perlu cocok dengan target; UUID tidak menggantikan pasangan site/host. |
| Pull | Agen bertindak sebagai TLS server: mengirim dua byte ASCII `16` sebelum ClientHello. Poller memakai UUID sebagai SNI. Agen memilih sertifikat berdasarkan SNI dan memvalidasi sertifikat klien yang CN-nya bukan UUID. |
| Framing | Setelah TLS berhasil, tiga byte `00 00 01` diikuti stream zlib berisi payload teks UTF-8 Checkmk. |
| Renewal | HTTPS POST `/{site}/agent-receiver/renew_certificate/{uuid}`, mTLS, JSON `csr` dengan kunci baru; respons `agent_cert`. |

Sumber: [wire dan handler](https://github.com/Dot-Dodik/cmkagent-rust/blob/7184ff2a2c987ceec99f07ed43304e03a22e9337/crates/cmkagent-desktop/src/tls/mod.rs), [registrasi](https://github.com/Dot-Dodik/cmkagent-rust/blob/7184ff2a2c987ceec99f07ed43304e03a22e9337/crates/cmkagent-desktop/src/tls/api.rs), [sertifikat dan SNI](https://github.com/Dot-Dodik/cmkagent-rust/blob/7184ff2a2c987ceec99f07ed43304e03a22e9337/crates/cmkagent-desktop/src/tls/certs.rs), [registry](https://github.com/Dot-Dodik/cmkagent-rust/blob/7184ff2a2c987ceec99f07ed43304e03a22e9337/crates/cmkagent-desktop/src/tls/registry.rs).

Agen memuat CA beberapa site dalam satu trust store. Ini tidak membuktikan isolasi antarsite: uji silang sertifikat dan SNI wajib dilakukan terhadap binary asli. Poller HWMonitoring wajib membatasi ke CA, UUID dan identitas sertifikat target terdaftar. Jangan meniru mode accept-any dari bootstrap agen. Gunakan pin yang dikonfirmasi dan transport berizin.

## Keputusan tahap A

Pembaca TCP plain di `src/cmkagent.rs` hanya menerima awalan `<<`. Untuk agen terdaftar yang mengirim `16`, pembaca menolak sebelum menunggu EOF. API tetap mengembalikan 502 untuk transport tidak sesuai, tidak menulis snapshot dan tidak mencoba jalur plaintext cadangan. Timeout 8 detik dan batas payload 2 MiB tetap berlaku.

Jalankan `python3 tests/test-cmkagent-wire.py` untuk fixture sintetis. Fixture membuat CA sementara dan melakukan TLS dengan socket pair lokal, tanpa membuka listener jaringan. Lima skenario: wire positif (SNI UUID, sertifikat di kedua sisi, framing zlib), SNI salah, sertifikat klien hilang, CA klien asing dan CA server asing. Sertifikat fixture memakai EC P-256 untuk mempercepat pengujian; CSR RSA 4096 agen sebenarnya belum diuji. Fixture memakai OpenSSL/Python, bukan binary cmkagent-rust atau implementasi Rust mTLS HWMonitoring. Unit Rust menguji penolakan awalan TLS tanpa EOF, pelestarian payload plain dan batas ukuran. CI harus lulus sebelum baseline tahap ini diterima.

## Urutan dan penerimaan

| Tahap | Batas dan hasil yang harus dibuktikan | Status |
|---|---|---|
| A | Audit sumber terkunci, fixture wire dan identitas; verifikasi terhadap agen asli di lab tanpa koneksi luar | Parsial: fixture sintetis tersedia |
| B | CA independen; kunci privat di penyimpanan terbatas, rotasi dan restore teruji. Jangan salin CA Caddy atau Checkmk. | Terbuka |
| C | Receiver HTTPS port 8001 dapat dikonfigurasi; token sekali pakai yang terikat site/host, TTL, validasi CSR dan transaksi konflik | Terbuka |
| D | Pull mTLS 6556 dengan SNI UUID, verifikasi rantai dan identitas kedua sisi, batas waktu menyeluruh dan batas ukuran dekompresi; gagal tertutup pada sertifikat palsu, kedaluwarsa, frame rusak | Terbuka |
| E | Renewal, revocation dan pemulihan; audit aman tanpa rahasia | Terbuka |
| F | Manajemen agen melalui API dan UI sesuai RBAC; operator hanya melihat status, Admin mengubah identitas | Terbuka |
| G | Add Host, Rescan dua kali, Accept All; layanan tidak diduplikasi, Ignore tetap berlaku | Terbuka untuk mTLS |
| H | Dua site sintetis, dua identitas; pencabutan satu tidak memutus yang lain | Terbuka |

Implementasi B memerlukan pemilihan pustaka PKI Rust yang terawat dan kompatibel dengan MSRV 1.88 serta Cargo.lock. Desain minimal: CA agen terpisah dari CA HTTPS UI, kunci signer tidak tersedia bagi sesi browser, peran sertifikat receiver/poller/agen dibatasi, prosedur backup dan restore menguji fingerprint sebelum pemakaian kembali. Jangan menjalankan receiver atau mengubah konfigurasi default sebelum B dan C lolos uji. Pertahankan versi paket 0.3.0 selama cabang kandidat belum siap.

## Tahap autentikasi setelah mTLS

Target usulan 0.3.2: Google OIDC dan 2FA TOTP native Rust, dua sakelar independen default OFF. Admin mengatur kebijakan setelah autentikasi ulang, audit tanpa rahasia, status tersimpan di DB, sesi terdampak dicabut saat kebijakan berubah. Google memakai authorization code, PKCE, state, nonce, validasi issuer/audience/signature/expiry, identitas issuer+sub dan daftar izin; tidak ada Admin otomatis atau tautan berdasarkan email saja. 2FA harus mencakup jalur login interaktif lokal, LDAP dan Google; kode pemulihan di-hash dan dikonsumsi atomik, rahasia TOTP dienkripsi dengan kunci terpisah. Lindungi jalur token agar tidak menjadi bypass. Login lokal hwadmin dan pemulihan tetap tersedia. Uji empat kombinasi ON/OFF dengan penyedia OIDC tiruan, tanpa Google sungguhan.

Gerbang periode 24 jam/10.000 host, pemulihan VM Ubuntu/OMV dan kesetaraan fungsional Ultimate masih terbuka. UI mengikuti kebutuhan workflow dengan desain HWMonitoring yang berbeda. Semua uji di lab terisolasi, bukan Checkmk Raw 8081, agen atau OMV produksi. Tidak ada merge, rilis atau deployment dalam tahap ini.
