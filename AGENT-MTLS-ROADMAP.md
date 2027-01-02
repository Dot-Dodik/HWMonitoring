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
| A | Audit sumber terkunci, fixture wire dan identitas; verifikasi terhadap agen asli di lab tanpa koneksi luar | Lulus audit wire dan binary asli; isolasi antarsite tetap terbuka di H |
| B | CA independen; kunci privat di penyimpanan terbatas, rotasi dan restore teruji. Jangan salin CA Caddy atau Checkmk. | Lulus offline; aktivasi rotasi/restore operasional di E |
| C | Receiver HTTPS port 8001 dapat dikonfigurasi; token sekali pakai yang terikat site/host, TTL, validasi CSR dan transaksi konflik | Lulus di lab pada 74e8cfa |
| D | Pull mTLS 6556 dengan SNI UUID, verifikasi rantai dan identitas kedua sisi, batas waktu menyeluruh dan batas ukuran dekompresi; gagal tertutup pada sertifikat palsu, kedaluwarsa, frame rusak | Lulus di lab pada 2af6975 |
| E | Renewal, revocation dan pemulihan; audit aman tanpa rahasia | Lulus di lab pada a58c00d |
| F | Manajemen agen melalui API dan UI sesuai RBAC; operator hanya melihat status, Admin mengubah identitas | Lulus di lab pada 3264afd |
| G | Add Host, Rescan dua kali, Accept All; layanan tidak diduplikasi, Ignore tetap berlaku | Lulus di lab pada 9e30a63 |
| H | Dua site sintetis, dua identitas; pencabutan satu tidak memutus yang lain | Lulus di lab pada 87183a6 |

Implementasi B memerlukan pemilihan pustaka PKI Rust yang terawat dan kompatibel dengan MSRV 1.88 serta Cargo.lock. Desain minimal: CA agen terpisah dari CA HTTPS UI, kunci signer tidak tersedia bagi sesi browser, peran sertifikat receiver/poller/agen dibatasi, prosedur backup dan restore menguji fingerprint sebelum pemakaian kembali. Jangan menjalankan receiver atau mengubah konfigurasi default sebelum B dan C lolos uji. Pertahankan versi paket 0.3.0 selama cabang kandidat belum siap.

## Tahap autentikasi setelah mTLS

Target usulan 0.3.2: Google OIDC dan 2FA TOTP native Rust, dua sakelar independen default OFF. Admin mengatur kebijakan setelah autentikasi ulang, audit tanpa rahasia, status tersimpan di DB, sesi terdampak dicabut saat kebijakan berubah. Google memakai authorization code, PKCE, state, nonce, validasi issuer/audience/signature/expiry, identitas issuer+sub dan daftar izin; tidak ada Admin otomatis atau tautan berdasarkan email saja. 2FA harus mencakup jalur login interaktif lokal, LDAP dan Google; kode pemulihan di-hash dan dikonsumsi atomik, rahasia TOTP dienkripsi dengan kunci terpisah. Lindungi jalur token agar tidak menjadi bypass. Login lokal hwadmin dan pemulihan tetap tersedia. Uji empat kombinasi ON/OFF dengan penyedia OIDC tiruan, tanpa Google sungguhan.

Gerbang periode 24 jam/10.000 host, pemulihan VM Ubuntu/OMV dan kesetaraan fungsional Ultimate masih terbuka. UI mengikuti kebutuhan workflow dengan desain HWMonitoring yang berbeda. Semua uji di lab terisolasi, bukan Checkmk Raw 8081, agen atau OMV produksi. Tidak ada merge, rilis atau deployment dalam tahap ini.

## Bukti tahap A · checkpoint 24 Desember 2026

- HWMonitoring commit `8629db1`: [Rust and Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51501535626), [push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51501521537), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51501535588) dan [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51501535580) lulus.
- Agen sumber commit `7184ff2`: [CI Linux](https://github.com/Dot-Dodik/cmkagent-rust/actions/runs/51264726588/job/158478181530) mencatat unit test TLS dan build x86_64 lulus. Workflow melewati upload ke Actions artifact; staging pre-release sementara dibersihkan. Bukti ini belum menguji interoperabilitas binary dengan HWMonitoring.
- `tests/test-cmkagent-binary.py` adalah probe opt-in untuk binary agen asli yang sudah tersedia secara lokal. Self-test menguji frame sintetis valid, versi framing salah, nama host salah, truncation, trailing data dan batas dekompresi. Probe menolak mulai di luar container non-root, rootfs read-only dan antarmuka loopback saja. Full probe belum dieksekusi karena binary terverifikasi tidak tersedia di workspace/Actions artifact.

### Jalankan full probe pada lab kosong

Siapkan image lab lokal berisi Python 3.12 dan OpenSSL serta binary Linux x86_64 yang dibangun dari commit sumber terkunci. Gunakan SHA-256 yang dicatat terpisah dari build tepercaya atau manifest terverifikasi, bukan checksum yang baru dihitung untuk file yang asalnya tidak diketahui. Jangan memakai binary dari agen terpasang atau tag mutable tanpa bukti SHA sumber.

```sh
# Di checkout HWMonitoring yang bersih pada mesin lab, bukan produksi.
# LAB_IMAGE = image lokal tepercaya dengan Python+OpenSSL, dipin digest.
# AGENT_BIN = path absolut binary executable yang dapat dibaca UID 65534.
# AGENT_SHA256 = digest yang dicatat dari build sumber 7184ff2.
: "${LAB_IMAGE:?}" "${AGENT_BIN:?}" "${AGENT_SHA256:?}"
docker run --rm --pull never --network none --read-only \
  --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges \
  --pids-limit 64 --memory 256m --cpus 1 \
  --tmpfs /tmp:rw,nosuid,nodev,size=64m,mode=1777 \
  -v "$PWD/tests:/tests:ro" -v "$AGENT_BIN:/input/cmkagent:ro" \
  --entrypoint python3 "$LAB_IMAGE" /tests/test-cmkagent-binary.py /input/cmkagent "$AGENT_SHA256"
```

Probe membuat CA dan registry sintetis di /tmp, menonaktifkan import legacy, renewal, ping, push, update dan bagian hardware. Tetap wajib gunakan container disposable tanpa perangkat host atau mount selain yang ditunjukkan, karena agen desktop memiliki worker cleanup legacy saat startup. Probe memeriksa transfer positif, UUID SNI yang salah, sertifikat klien hilang, CA klien asing, CN UUID klien dan pull positif setelah penolakan. Probe tidak melakukan registrasi/renewal jaringan atau menguji receiver Rust. Simpan keluarannya dan hash binary bersama bukti commit. Jangan menandai tahap A penuh atau mengaktifkan tahap B sebelum uji sumber aktual ini lulus.

### Checkpoint `3c7ec03` dan sumber binary

[CI PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51503014936), [CI push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51503009055), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51503014793) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51503014800) lulus.

Dua run sumber agen yang checkout commit `7184ff2a2c987ceec99f07ed43304e03a22e9337` mencatat checksum Linux x86_64 yang sama dalam output `sha256sum` sebelum publikasi: [build pertama](https://github.com/Dot-Dodik/cmkagent-rust/actions/runs/51275523044/job/158393554823) dan [build kedua](https://github.com/Dot-Dodik/cmkagent-rust/actions/runs/51264726588/job/158482001975). Nilai SHA-256: `0c9373547c6d6510abb2584ec1934e566f766a6d74aee3fc2edf9ef7e889441f`. Keduanya mencatat publikasi aset ke repo publik `Dot-Dodik/public-rilis`. Tag sumber unduhan dapat berubah, sehingga hash ini wajib cocok sebelum eksekusi.

Workflow kandidat `cmkagent-acceptance.yml` melakukan unduhan publik tanpa kredensial dan menyiapkan image Ubuntu 24.04 sebelum lab dimulai. Digest base dan ID image dicatat; binary diperiksa lagi di dalam probe. Container probe berjalan tanpa jaringan, non-root, read-only, tidak diberi rahasia, dan hanya memakai dua skrip uji serta binary sebagai mount read-only. Workflow gagal bila asset berubah atau tidak dapat diambil. Tidak ada unduhan atau komunikasi keluar saat binary dijalankan. Hasil eksekusi actual binary belum diketahui saat checkpoint ini dibuat.

### Checkpoint `0720c6c`: uji binary nyata lulus

[Job acceptance](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51505416480/job/159173812055) mengonfirmasi checkout SHA lengkap `0720c6cb3dc371ab134060a79e59997395ce29da981f97a882ed90439272f950`, checksum file cocok, image lab Ubuntu base `sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09`, image hasil build `sha256:9914735f66ce3d133670e7f1fd9660ca75353ddce1d104464dc7e7957786d3c0` dan enam hasil probe: transfer sah, penolakan SNI salah, tanpa sertifikat klien, CA klien asing dan CN UUID klien, serta transfer sah setelah penolakan. CI [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51505424187), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51505416383), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51505424044) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51505424031) lulus.

Probe berikutnya menambahkan dua registrasi site dengan CA dan UUID berbeda, memeriksa sertifikat server dari CA yang keliru, lalu merekam apakah sertifikat klien site kedua dapat mengakses SNI site pertama dan sebaliknya. Akses silang yang diterima adalah temuan trust store upstream, bukan keberhasilan isolasi. Kedua koneksi sah wajib tetap berfungsi setelah uji negatif. Base image dipin ke digest yang teruji. Hasil cross-site masih menunggu CI, tahap A belum ditutup.

### Checkpoint `bc339a0`: tahap A selesai

[Acceptance binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506405639/job/159177047007) lulus dengan hash agen yang dipin di atas. Dua site, dua UUID dan dua CA bekerja untuk koneksi yang sah. CA server asing ditolak. Agen menerima sertifikat klien lintas site pada kedua arah ketika kedua CA berada dalam trust store yang sama. Temuan ini mengharuskan pembatasan CA dan identitas target pada poller HWMonitoring. Tahap H tidak boleh ditutup hanya berdasarkan audit ini.

CI [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506411296), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506405704), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506411286) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506411291) lulus untuk HEAD `bc339a06d6112540b9c814df6361ec8f63196e8212a058edfcca334a3be14183`. Audit tahap A selesai; receiver dan pull native belum diuji.

### Tahap B: fondasi CA offline

Modul `src/agent_pki.rs` menggunakan rcgen 0.13.2 (ring), dengan versi dan checksum rcgen/yasna dari lockfile sumber agen yang telah dipin. CA ECDSA P-256 per site dibatasi untuk menandatangani sertifikat dan CRL, path length 0, masa berlaku 10 tahun. Identitas site diikat ke CN SHA-256 dan organisasi HWMonitoring Agent CA. Sertifikat UI/Caddy dan Checkmk tidak dipakai.

- Untuk lab Linux, parent direktori harus telah dibuat dengan mode 0700 dan dimiliki akun layanan; seluruh ancestor harus berada di bawah kendali administrator. Path tidak boleh bersumber dari permintaan browser. Setiap generasi adalah direktori baru mode 0700 berisi DER dan PKCS#8 mode 0600, bukan file yang ditimpa. Key tidak diserialisasi melalui API. Penyimpanan memakai izin Unix; enkripsi backup dan pengelolaan kunci operasional masih perlu diuji.
- `provision` mengembalikan SHA-256 sertifikat; catat pin terpisah di penyimpanan konfigurasi tepercaya. `verify` memeriksa pin, identitas, waktu berlaku, self-signature, constraint, key usage, kecocokan public key dan izin file. Symlink, hardlink, data berlebih, generasi parsial dan pin yang salah ditolak.
- `restore` memeriksa backup terhadap pin yang sudah diketahui lalu menulis generasi baru. `stage_rotation` membuat CA baru setelah memverifikasi generasi lama. Fungsi ini tidak mengubah CA aktif, tidak mempercayai dua root secara otomatis, dan tidak memutus koneksi. Pergantian pin aktif, penerbitan sertifikat per peran, kebijakan trust transisi dan uji restore melalui instalasi nyata tetap terbuka.
- Pengujian Rust menyiapkan direktori sementara, dua CA independen, backup dan restore setelah penghapusan sumber, rotasi staged, serta penolakan pin/site/kunci/izin/symlink yang salah. Tidak ada listener, database, penggunaan data produksi atau perubahan Compose. Validasi manifest dan referensi lockfile lulus secara statis; kompilasi MSRV, Clippy, unit test dan CI regresi masih menunggu Actions.

Checkpoint `f7c964b`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514349545/job/159203021196) dan [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514356551) gagal kompilasi E0639 karena `CertificateParams` non-exhaustive di rcgen 0.13.2; lockfile dan format telah diterima. [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514356606) serta [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514356545) lulus. Perbaikan memakai konstruktor `CertificateParams::new` dan pengaturan field publik, tanpa mengubah kontrak CA. CI ulang diperlukan.

Checkpoint `fae76a4`: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514922100/job/159204870236), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514915253), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514922096) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514922106) lulus. Kedua unit test CA (restore/rotasi staged dan penolakan izin, symlink, pin serta kunci yang salah) lulus.

### Tahap B: sertifikat peran lokal

Penerbitan offline receiver dan poller memakai CA site yang sudah dipin. Receiver hanya serverAuth, SAN DNS/IP dari konfigurasi tepercaya dan CN yang sesuai SAN. Poller hanya clientAuth, CN non-UUID khusus site tanpa SAN. Keduanya ECDSA P-256, CA:FALSE, hanya digitalSignature, berlaku paling lama 90 hari dengan toleransi jam 5 menit dan tidak melewati kedaluwarsa CA. File generasi baru `leaf.der` dan `leaf.pkcs8` mode 0600 di direktori 0700; pin disimpan terpisah. Verifikasi memakai root publik yang dipin, identitas peran, fingerprint leaf, signature, validity, EKU dan kecocokan key. Tidak perlu membaca kunci CA saat memverifikasi leaf.

Rcgen 0.13.2 membutuhkan objek issuer untuk signing; parameter CA yang sudah dipin direkonstruksi dari site dan waktu berlaku, lalu signature leaf diperiksa terhadap DER CA asli sebelum disimpan. Tidak ada dependensi baru atau perubahan port. Unit test mencakup penerbitan setelah restore, nama DNS/IP, pertukaran peran, CA/site salah, pin salah, nama wildcard/UUID, larangan overwrite dan penolakan leaf lama oleh CA baru. CI perubahan baru belum diketahui. Penerbitan CSR agen RSA dan pengujian HTTPS/mTLS native tetap terbuka. Aktivasi pin, distribusi leaf, pembatasan trust serta revocation tidak diaktifkan.

Checkpoint `6638331`: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51521790539), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51521785088/job/159227088514), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51521790600) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51521790733) lulus. Tiga unit test CA, termasuk `local_leaf_roles_pins_and_restore`, lulus. Receiver/poller offline dapat diterbitkan dan diverifikasi; belum diaktifkan.

### Tahap B/C: profil CSR agen offline

`issue_agent_csr` memverifikasi PEM PKCS#10 maksimal 8 KiB, RSA 4096 eksponen 65537, signature RSA-SHA256 dan CN tepat satu UUID v4 kanonik yang sudah diotorisasi pemanggil. Kunci privat agen tidak dibuat, dibaca atau disimpan di server. Extension request tidak disalin: leaf baru selalu CA:FALSE, hanya digitalSignature, EKU serverAuth (pull) dan clientAuth (renewal), SAN DNS UUID, maksimum 90 hari dan tidak melewati CA yang dipin. Signature, SPKI dan identitas leaf diverifikasi terhadap root nyata sebelum DER publik dikembalikan. Fixture public CSR sintetis dibuat secara offline dengan OpenSSL; key sementara sudah dihapus. Uji mencakup signature rusak, CN berbeda, RSA 2048, PEM ganda, pin/site salah, dan CSR yang meminta CA:TRUE/SAN asing (harus tetap menghasilkan profil agen tetap). Tidak ada listener, konsumsi token, penyimpanan registrasi, renewal atau perubahan port. Belum diuji dengan CSR dari binary agen asli; CI perubahan ini masih menunggu.

Checkpoint `cd8e3a8`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51523428551/job/159232393057) dan [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51523437027) gagal pada `cargo fmt --all -- --check`; kompilasi dan uji CSR belum berjalan. [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51523436850) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51523436904) lulus. Lima hunk format yang dilaporkan rustfmt diterapkan tanpa perubahan logika. Perlu CI ulang sebelum tahap berikutnya.

Checkpoint `893a219`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51530967762/job/159256953545) dan [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51530976780) gagal pada pemeriksa paket yang melarang semua berkas `.pem` tracked. Format, Clippy, 29 unit test (termasuk `agent_csr_proof_uuid_role_and_site_pin`) dan probe wire sintetis lulus pada push. [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51530976794) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51530976784) lulus. OpenSSL offline mengonfirmasi tiga fixture hanyalah CSR publik dengan signature valid, termasuk RSA 2048 dan extension request CA:TRUE untuk uji negatif. Gunakan ekstensi `.csr` sesuai jenis datanya; pemeriksa tetap melarang `.pem`, `.key` dan jenis kunci lain, serta memeriksa format CSR tunggal tanpa blok tambahan. CI ulang masih diperlukan; tahap C belum aktif.

Checkpoint `e9ed63d`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51532320649/job/159261331465), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51532331715), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51532331863) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51532332092) lulus. Format, Clippy, 29 unit test, profil CSR RSA 4096, fixture wire dan pemeriksa paket 0.3.0 lulus. Tahap B diterima untuk provisioning dan restore offline; rotasi trust aktif dan pemulihan instalasi tetap terbuka pada E dan gerbang rilis.

### Tahap C: transaksi registrasi internal

Migrasi 28 menambahkan `agent_enrollments` dan `agent_registrations`. Belum ada endpoint, listener atau perubahan transport. Fungsi stage hanya untuk pemanggil internal yang kelak harus berotorisasi Admin; site, host, revision, status enabled, mode pull/hybrid dan pin CA divalidasi. Token acak dari dua UUID CSPRNG (244 bit acak) dikembalikan sekali, hanya SHA-256 disimpan, TTL 1–900 detik. Token pengganti membatalkan token lama. Fungsi consume menerima digest dan sertifikat DER publik yang sudah diperiksa signer tepercaya, bukan DER dari klien langsung. UUID v4 unik global, fingerprint leaf dihitung DB, satu identitas per host. Lock host dan transaksi insert/delete menghindari konsumsi token pada konflik; kedaluwarsa diperiksa kembali setelah kemungkinan wait pada unique index. Hak EXECUTE fungsi dicabut dari PUBLIC. Kunci privat tetap di penyimpanan PKI lokal.

Uji PostgreSQL sementara menggunakan marker DER sintetis di lapisan transaksi (profil kriptografi diuji terpisah), token salah/site silang, rotasi token, TTL, revision lama, replay, dua konsumen satu host serta UUID sama dari dua site. Restore kandidat membandingkan checksum kedua tabel, menghapus semua token enrollment dari salinan sebelum startup, mempertahankan identitas dan memeriksa sumber tidak berubah. Pemulihan operasional wajib membatalkan token enrollment sebelum mengaktifkan receiver agar snapshot lama tidak menghidupkan token yang sudah digunakan. Sintaks Python diperiksa lokal; migrasi, race dan restore menunggu Actions karena PostgreSQL/Rust tidak tersedia di workspace. Receiver HTTPS, token melalui HTTP, rate limit, audit serta penerimaan binary agen asli masih terbuka.

Checkpoint `4d37ff4`: [isolated-benchmark PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51541393065/job/159290930245) lulus, termasuk `PASS agent enrollment: bound digest, TTL, revision, replacement, replay, same-host and cross-site UUID races` dan `PASS restored agent identities preserved and enrollment tokens cleared`. [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51541393054) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51541393105) lulus. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51541386431/job/159290910331) dan [job test PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51541393065/job/159290929805) gagal hanya pada pemeriksaan rustfmt untuk blok migrasi; format persis dari log diterapkan tanpa perubahan logika. Perlu seluruh Actions lulus kembali sebelum integrasi receiver.

Checkpoint `3555ff6`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51542593368), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51542599921), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51542599807) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51542599803) lulus. Format migrasi, transaction dan restore diterima.

### Tahap C: handler registrasi internal Rust

`EnrollmentAuthority` mengikat site dan pin CA dari konfigurasi tepercaya. Header CMK-TOKEN dan JSON agen diperiksa sebelum kerja kriptografi; input dibatasi 16 KiB dengan CSR 8 KiB. Hanya token aktif dengan site, host, revisi, mode dan pin yang cocok dapat mencapai penandatanganan. Empat slot per authority membatasi pekerjaan; slot tetap dipegang saat penandatanganan berjalan meski pemanggil membatalkan future. Respons PEM root dan leaf mengikuti kontrak agen asli, tetapi hanya dikembalikan setelah SQL consume berhasil. Timeout database bukan izin untuk retry otomatis karena token mungkin sudah terpakai. Pengaturan listener wajib menetapkan statement timeout database dan membatasi koneksi sebelum membagikan authority yang sama; penanganan token terpakai tanpa respons termasuk tahap E. Dependensi data-encoding memakai versi yang sudah tercatat dalam Cargo.lock.

Uji integrasi Rust opt-in di isolated-benchmark membuat klaster PostgreSQL sekali pakai dengan Unix socket privat tanpa listener TCP. Uji token salah site/host, CSR gagal, dua koneksi berlomba menggunakan token yang sama, pemeriksaan signature leaf dan pin root, replay, konflik UUID lintas site serta kecocokan DER yang tersimpan. Cakupannya belum menguji socket HTTPS, registrasi binary agen asli, otorisasi penerbit token melalui Admin, konfigurasi listener atau rate limit jaringan. Tidak ada perubahan Compose, paket, atau jalur produksi. Kompilasi dan hasil pengujian menunggu Actions.

Checkpoint `a51d8cb`: [isolated-benchmark PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51553064294/job/159329558660) lulus. Build Rust MSRV 1.88 berhasil, `registration_signs_only_bound_token_and_commits_once` 1/1 lulus dalam 2,23 detik pada klaster sintetis Unix socket, regresi transaksi dan restore identitas juga lulus. [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51553064186) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51553064172) lulus. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51553057100/job/159329538066) dan [Rust PR test](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51553064294/job/159329559257) gagal pada rustfmt (empat hunk pada tes baru). Terapkan perubahan format persis log tanpa mengubah logika; tunggu CI ulang sebelum receiver.

Checkpoint `37c4667`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51554223543), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51554230307), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51554230225) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51554230227) lulus. Handler internal siap untuk pengujian transport.

### Tahap C: HTTPS loopback

`AgentReceiver` memakai rustls/tokio-rustls dengan versi yang sudah terkunci, ring, sertifikat receiver bertipe serverAuth yang dipin dan kunci yang telah diverifikasi. Tidak ada client certificate pada tahap bootstrap (token di dalam TLS menjadi autentikasi); renewal mTLS tetap tahap E. Listener eksplisit hanya menerima loopback pada checkpoint ini, belum diluncurkan oleh server atau Compose. Satu request per koneksi, jalur POST exact per site, limit 16 KiB dan 32 header, batas 16 koneksi bersamaan dan 32 penerimaan per detik, handshake 3 detik, koneksi maksimal 15 detik. Respons JSON tanpa cache, tidak merefleksikan token atau detail PKI/database. Tidak ada fallback HTTP atau Basic. PG harus memakai koneksi khusus dengan statement timeout; operasi yang sudah committed tetapi respons hilang tidak boleh diulang otomatis.

Uji transport memakai TLS client Rust dengan root site dipin dan klaster PG socket privat: CA asing, HTTP plain, path site salah, Basic, ukuran body, CSR cacat, registrasi sukses dan replay. Bukti test/build masih menunggu CI. Tahap C belum selesai: uji pendaftaran binary agen asli di container network-none, konfigurasi receiver port 8001 yang dapat diaktifkan secara eksplisit, otorisasi penerbit token dan audit masih perlu diselesaikan. Tidak ada perubahan port default, deployment, versi paket, atau trust produksi.

Checkpoint `2108835`: [isolated-benchmark PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51555963333/job/159339177183) lulus build MSRV 1.88, dua tes transaksi dan HTTPS (2/2, 1,05 detik), regresi enrollment dan restore identitas. [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51555963250) dan [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51555963179) lulus. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51555951480/job/159339140071) dan [Rust PR test](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51555963333/job/159339176716) gagal pada tiga hunk rustfmt. Log build juga memperingatkan bahwa provider ring yang sudah terkunci (rustls 0.23.49) tidak menyediakan KEM post-kuantum. Untuk lab kandidat ini tetap memakai ring dan pengecualian deprecation dibatasi pada dua pemanggilan provider yang eksplisit; tidak mematikan lint lain. Pemilihan provider production-ready, dukungan PQ dan kebijakan transisi tetap perlu ditinjau. CI ulang wajib.

Checkpoint `41b9051`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51557360456), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51557367738), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51557367355) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51557367360) lulus. Transport HTTPS loopback diterima untuk fixture Rust, belum merupakan bukti registrasi binary agen asli.

### Tahap C: registrasi binary cmkagent-rust

Workflow kandidat `cmkagent-registration.yml` menyiapkan binary agen asli yang sudah dipin pada tahap A, native Rust integration test dan runtime Ubuntu+PostgreSQL sebelum eksekusi. Container network-none, non-root, read-only, hanya /tmp sekali pakai dan mount input read-only; test kembali memeriksa rootfs, antarmuka lo saja dan checksum agen. PostgreSQL hanya Unix socket privat. Subprocess agen memakai perintah register, site dan port loopback eksplisit; token melalui environment sementara, tidak lewat argumen dan log. Test tidak memakai --trust-cert: hanya mengonfirmasi prompt jika fingerprint receiver yang dicetak agen cocok dengan pin independen. Setelah registrasi periksa UUID, receiver_port, CA, DER terdaftar dan token telah dihapus, tanpa menampilkan registry/kunci. CI sintetik standar melewati test binary khusus ini karena runner tersebut bukan container network-none. Hasil workflow baru belum tersedia. Jangan aktifkan endpoint nyata, tahap C masih parsial.

Checkpoint `1bf78b0`: [registrasi binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51559086006/job/159349547646) lulus 1/1 dalam 2,39 detik. Fingerprint receiver diperiksa sebelum agen mengirim token. Bukti meliputi UUID, CA dan DER yang cocok di registry agen dan PostgreSQL serta konsumsi token. CI: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51559085779), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51559092304), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51559092262) dan [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51559092510).

### Tahap C: konfigurasi receiver di proses server lab

Server Unix dapat mengaktifkan receiver hanya jika variabel `HWMON_AGENT_RECEIVER_LAB` diisi JSON. Field wajib `site`, `ca` dan `leaf` (path absolut generasi PKI), serta `ca_pin` dan `leaf_pin` (SHA-256 hex lowercase). Field `bind` opsional, default `127.0.0.1:8001`, hanya menerima alamat loopback. SAN sertifikat receiver harus cocok dengan IP bind. Server menolak konfigurasi yang salah, dan poller standalone tidak menerima pengaturan ini. Koneksi database receiver terpisah dan memakai statement timeout 4 detik. Gunakan hanya di lab terisolasi. Otorisasi Admin, audit dan pengujian melalui entry point server masih menjadi pekerjaan tahap C.

Checkpoint `e31eb81`: [build dan benchmark lab](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51560319913/job/159353655962) lulus. Pemeriksaan [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51560308227/job/159353617665) dan Rust PR gagal pada urutan deklarasi modul menurut rustfmt. Koreksi format diterapkan tanpa perubahan perilaku.

Checkpoint `e9cf6e8`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51561621196), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51561628479), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51561628472) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51561628780) lulus.

### Tahap C: penerbitan token oleh Admin

`POST /api/hosts/{id}/agent-enrollment` menerima `revision` dan `ttl_seconds` (1–900). Hak Admin diperiksa melalui autentikasi yang sudah ada. Endpoint memerlukan receiver lab aktif dan menurunkan site serta pin dari konfigurasi server. Identitas host terkunci berdasarkan ID dan revisi sebelum fungsi staging. Respons sukses memuat token satu kali dengan `Cache-Control: no-store`. Audit standar mencatat aktor, peran, rute dan status tanpa membaca isi respons. Pengujian integrasi menjalankan executable server dengan PostgreSQL privat dan sertifikat sintetis, memeriksa penolakan anonim dan Viewer, penerbitan Admin, digest yang tersimpan, audit dan startup listener. Hasil menunggu CI.

Checkpoint `aca7dca`: [bench lab](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51563015654/job/159362639145) lulus tiga uji registrasi, termasuk penerbitan token oleh Admin dan audit. [Binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51563006930) lulus. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51563006885) gagal pada format satu assertion dalam tes baru. Koreksi format diterapkan dan status tahap C menunggu CI lengkap.

Checkpoint `74e8cfa`: tahap C lulus di lab. [Registrasi binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51564114815), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51564114915), [Rust PR termasuk uji Admin dan audit](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51564121979), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51564122092) dan [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51564122172) lulus. Listener dibatasi loopback dengan aktivasi eksplisit.

### Tahap D: decoder data pull

Decoder Rust menerima satu frame dengan awalan `00 00 01` dan satu stream zlib. Batas frame dan hasil dekompresi masing-masing 2 MiB. Stream wajib selesai dan mengonsumsi seluruh masukan. Uji mencakup checksum rusak, truncation, stream ganda, versi frame, UTF-8 invalid, batas tepat dan hasil melebihi batas. Dependensi miniz_oxide dipin ke versi sumber agen. TLS client, pin sertifikat, pencocokan UUID/host dan integrasi poller masih terbuka.

Checkpoint `13b37ba`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51565462560), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51565469229), [registrasi binary](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51565462567), Windows dan Android lulus.

### Tahap D: pull dengan TLS client dan pin sertifikat

Klien lab menerima preamble ASCII `16` lalu memakai UUID sebagai SNI. Verifier memeriksa pin leaf sebelum melanjutkan validasi rantai, nama dan tanda tangan melalui WebPKI dengan root site yang dipin. Klien mengirim sertifikat poller dan membatasi koneksi, handshake dan pembacaan ke total delapan detik. Pengujian binary asli memakai registry hasil registrasi, menolak pin salah dan memeriksa hostname yang dikembalikan oleh pull sah. Kode masih dibatasi ke loopback dan belum terhubung ke scheduler atau parser data host. Hasil menunggu CI.

Checkpoint `108cc54`: [binary agen asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51566878588/job/159375595105) lulus registrasi, penolakan pin yang keliru, dan pull dengan hostname lab. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51566878553) gagal pada pembungkusan satu ekspresi menurut rustfmt. Koreksi format diterapkan tanpa perubahan perilaku.

Checkpoint `10a65a0`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51568110510), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51568117565), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51568117579) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51568117552) lulus.

Klien pull kini menuntut satu baris Hostname di bagian header yang cocok dengan target terkonfigurasi. Probe binary menguji penolakan SNI UUID dan hostname yang keliru sebelum pull sah. Perubahan klien pull kini memicu ulang workflow binary. Pengaitan identitas ke scheduler masih terbuka.

Checkpoint `c867a54`: [binary agen asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51569454321), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51569454354) dan [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51569460221) lulus. Android dan Windows juga lulus.

### Tahap D: jalur poll dan scheduler di lab

Gunakan `PULL_TARGETS=site/host=cmkagent-mtls:127.0.0.1:6556` bersama JSON `HWMON_AGENT_PULL_LAB` yang berisi `site`, `ca`, `ca_pin`, `poller`, `poller_pin`. Konfigurasi Unix lab menerima satu site per proses, alamat loopback literal, path PKI absolut dan pin SHA-256 hex lowercase. Pull manual dan scheduler memakai target yang sama. Query memerlukan registrasi dengan site, host, revisi dan CA yang cocok sebelum membuka socket. Payload sah masuk ke parser local check dan jalur ingest yang ada. Penyimpanan menguji kembali pin registrasi dan revisi host. Mode hybrid belum didukung oleh ingest local check ini. Tidak ada fallback plaintext untuk target mTLS.

Uji integrasi server menolak pull yang belum terdaftar dan membuktikan tidak ada koneksi ke socket target. Penerimaan scheduler sampai ke baris check dengan binary asli tetap perlu dibuktikan. Menunggu CI.

Checkpoint `4179f0b`: [build lab](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51571172502/job/159389991267) gagal E0282 pada tipe kunci target. Pemeriksaan format juga meminta dua penyesuaian. Koreksi menegaskan tipe target dan menerapkan format yang diminta. Menunggu CI ulang.

Checkpoint `16b611a`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51571952911), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51571963620), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51571963566) dan [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51571963558) lulus. Pengujian lab API menolak pull agen yang belum terdaftar sebelum membuka socket.

Probe timbal balik binary kini menjalankan migrasi melalui server kandidat, mendaftarkan cmkagent-rust asli dan menjalankan scheduler terhadap registry yang sama. Bukti positif mensyaratkan baris local check tersimpan dengan status penemuan `new` dari agent real. Keduanya dieksekusi di container tanpa jaringan eksternal. Workflow dipicu ulang ketika sumber scheduler, ingest local check atau entry point server berubah. Menunggu CI.

Checkpoint `7fd21f2`: [penerimaan scheduler](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51573486955) berhenti selama menunggu check. Fixture baru mewarisi `next_poll` 60 detik ke depan, sedangkan batas uji 20 detik. Fixture kini langsung jatuh tempo dan memeriksa layanan `Agent_Status` secara spesifik. Jadwal default aplikasi tetap berlaku.

Checkpoint `c4b323b`: [uji binary asli dan scheduler](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51574504258/job/159401048858) lulus 1/1 dalam 3,15 detik dengan check `Agent_Status` tersimpan. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51574504435), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51574513356), Windows dan Android lulus. Tambahan uji WebPKI memeriksa penolakan sertifikat kedaluwarsa dan CA asing meski pin leaf cocok. Tahap D tetap terbatas ke lab dan menunggu hasil uji tambahan.

Checkpoint `2af6975`: tahap D lulus untuk konfigurasi loopback opt-in. [Binary asli dan scheduler](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51575654470), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51575654526), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51575661993), Windows dan Android lulus. Tes verifier mengonfirmasi penolakan rantai CA asing dan sertifikat kedaluwarsa dengan pin leaf yang cocok.

### Tahap E: transaksi rotasi leaf

Migrasi 29 menambahkan fungsi rotasi internal yang mengunci host dan mencocokkan site, CA, UUID, revisi dan pin aktif. Pergantian DER dan catatan pin lama dipersistenkan dalam satu transaksi. Audit rotasi mencatat fingerprint publik dan waktu, tanpa token atau kunci privat. Uji PostgreSQL memakai penanda DER sintetis untuk konflik lintas site, CA dan revisi, persaingan dua renewal, replay dan penolakan pin lama. Uji pemulihan membandingkan riwayat pin yang terisi. Pemanggil kelak wajib mengautentikasi leaf TLS dan memvalidasi CSR serta sertifikat yang diterbitkan. Endpoint renewal, revocation Admin, kebijakan pemulihan perangkat, dan uji binary renewal masih terbuka.

Checkpoint `ad29eff`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51577029452), [PostgreSQL rotasi dan pemulihan](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51577037326), [binary agen asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51577029391), Windows dan Android lulus.

### Tahap E: renewal mTLS di receiver lab

`POST /{site}/agent-receiver/renew_certificate/{uuid}` memerlukan sertifikat klien yang diverifikasi dengan CA site dan pin aktif yang tercatat untuk UUID. Registrasi awal masih bisa memakai token tanpa sertifikat klien. Renewal menerima CSR baru dan mewajibkan perubahan kunci publik. Slot signing dibagi dengan enrollment. Respons PEM diberikan setelah transaksi rotasi berhasil dan tidak boleh diulang otomatis jika status commit tidak diketahui. Probe binary mencoba `renew-cert --force`, mencocokkan registry baru dengan pin database dan riwayat pin lama. Tes HTTP meminta penolakan untuk renewal tanpa sertifikat klien. CI masih berjalan. Revocation Admin dan pemulihan bila respons hilang tetap terbuka.

Checkpoint `2b9c615`: [renewal binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51578286924/job/159413670355) dan [benchmark serta pemulihan lab](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51578294480/job/159413694049) lulus. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51578286922) dan Rust PR berhenti pada format receiver. Koreksi mengikuti keluaran rustfmt tanpa perubahan perilaku. Revocation Admin dan pemulihan perangkat tetap terbuka.

Checkpoint `d080dbd`: [renewal binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51599868766), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51599868800), [Rust PR dan pemulihan](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51599877928), Android dan Windows lulus.

### Tahap E: pencabutan identitas aktif

`POST /api/hosts/{id}/agent-enrollment/revoke` memakai otorisasi Admin dan konfigurasi receiver lab. Permintaan menyertakan revisi host dan fingerprint leaf aktif. Transaksi mengunci host, mencocokkan site dan CA, lalu mencatat aktor serta waktu pencabutan. Pull dan renewal memeriksa status sebelum membuka socket atau menandatangani CSR. Ingest mengambil lock host sebelum membaca status leaf sehingga pencabutan dan penyimpanan hasil punya urutan yang tegas. Baris identitas dan riwayat tetap dipertahankan untuk pemulihan lab. Reaktivasi atau penerbitan token pengganti untuk baris yang dicabut belum tersedia. Tes API mencakup penolakan Viewer, revisi lama, replay dan pembuktian bahwa pull yang dicabut tidak membuka socket. Menunggu CI.

Checkpoint `c524a46`: [API pencabutan dan lab](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51601128102/job/159489886376) serta [binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51601117657) lulus. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51601117625) dan Rust PR meminta pembungkusan satu assertion. Koreksi hanya mengubah format.

Checkpoint `5bd08ef`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51602258859), [revocation API dan pemulihan lab](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51602270164), [binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51602258871), Android dan Windows lulus.

### Tahap E: pemulihan dengan identitas pengganti

`POST /api/hosts/{id}/agent-enrollment/recover` memerlukan Admin, host enabled, revisi, pin leaf tercabut dan TTL. Transaksi mengarsipkan UUID lama beserta pin dan audit, melepas baris aktif, lalu menerbitkan token sekali pakai. Konsumsi token dan recovery memakai urutan lock host lalu UUID yang sama. UUID atau pin yang diarsipkan ditolak tanpa menghabiskan token baru. Audit dan arsip tidak memuat token atau kunci privat. Uji lab memeriksa penolakan recovery terhadap identitas aktif, rotasi setelah cabut, replay UUID lama, pemasangan identitas pengganti dan checksum arsip sesudah pemulihan PostgreSQL. Dump lama yang mendahului pencabutan perlu penanganan terpisah sebelum receiver bisa diaktifkan. Menunggu CI.

Checkpoint `a58c00d`: tahap E lulus di lab. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51603538272), [API, arsip dan restore PostgreSQL](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51603547627), [binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51603538265), Android dan Windows lulus. Pemulihan dump lama sebelum pencabutan dan uji Ubuntu/OMV tetap menjadi gerbang rilis terpisah.

### Tahap F: status identitas agen

`GET /api/hosts/{id}/agent-enrollment` memerlukan Operator dan site receiver lab yang cocok. Response membaca status dan waktu kedaluwarsa jika leaf terdaftar dapat diparse. Admin menerima juga revisi host, UUID dan fingerprint leaf untuk aksi pencabutan atau pemulihan. API tidak mengembalikan DER, token enrollment atau kunci. Pengujian server mencakup penolakan Viewer, status tanpa registrasi serta token pending dengan akun Operator, penolakan mutasi Operator dan metadata pencabutan Admin. CI masih berjalan. Tampilan manajemen agen dan pengujian UI masih terbuka.

Checkpoint `4c94795`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51604813841), [status API dan ulang job lab](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51604822152/job/159505656502), [binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51604813772), Android dan Windows lulus. Percobaan pertama job lab telah lulus tes API agen, lalu gagal menyambung ke listener HA lokal; job ulang lulus.

### Tahap F: tampilan identitas pada Discovery

Tombol Identitas agen mTLS tersedia untuk target pull cmkagent bagi Operator dan Admin. Operator melihat status dan masa berlaku. Admin dapat menerbitkan token 300 detik, mencabut leaf aktif dengan konfirmasi, atau menerbitkan token pengganti untuk identitas tercabut. Token dalam dialog dikosongkan saat muat ulang, kembali, menutup dialog, atau sebelum aksi berikutnya. Tes DOM dengan respons sintetis memeriksa batas hak Operator, recovery Admin serta pembersihan token. Uji sintaks JS lokal lulus; CI masih berjalan.

Checkpoint `3264afd`: tahap F lulus di lab. [Rust push dan tes DOM](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51607049519), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51607061025), Android dan Windows lulus. Uji DOM memakai respons API sintetis; RBAC server diuji terpisah.

### Tahap G: Discovery dari binary asli

Probe membuat host melalui API, mendaftarkan agen nyata, lalu menjalankan dua rescan, Ignore pada check status agen, dan Accept All untuk layanan baru yang tersisa. Uji memeriksa satu baris per ID dan nama, keputusan Ignore yang bertahan setelah rescan, dan status akhir di API. Tempat pengujian tetap container tanpa jaringan eksternal. Menunggu CI.

Checkpoint `e3bc7a0`: [uji binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51608588656/job/159514862176) lulus penambahan host, dua rescan, Ignore, dan Accept All. [Benchmark lab](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51608597759/job/159514892595) lulus. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51608588658/job/159514862356) berhenti pada tiga penyesuaian rustfmt. Koreksi hanya menyentuh format tes dan menunggu CI ulang sebelum tahap H.

Checkpoint `9e30a63`: tahap G lulus di lab. [Binary asli dan discovery](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51610205072), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51610205060), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51610216191), Windows dan Android lulus.

### Tahap H: isolasi dua site

Probe membuat dua server kandidat pada loopback dengan PostgreSQL sementara bersama, CA, receiver, poller dan UUID berbeda. Agen Linux yang sama memakai hostname yang sama dan dua entri registry. Site B menolak token milik site A. Keduanya harus berhasil menarik data sebelum revocation. Setelah Admin mencabut A, pull A harus menghasilkan 409 dan tidak memperbarui last_seen. Pull B harus tetap berhasil dengan pin yang sama. API status A juga harus menolak ID host B. Tes dijalankan serial di container tanpa jaringan eksternal. Implementasi tetap satu site per proses server. Hasil menunggu CI.

Checkpoint `c9d801f`: [probe dua site dan probe discovery/renewal](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51611861222/job/159525836588) lulus 2/2 dalam 6,81 detik. [Benchmark lab](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51611874232/job/159525878060) lulus. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51611861096) dan Rust PR berhenti di lima penyesuaian rustfmt pada tes. Koreksi tidak mengubah perilaku. Tahap H menunggu CI penuh.

Checkpoint `87183a6`: tahap H lulus di lab. [Dua site dan binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51613197889), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51613197871), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51613210104), Windows dan Android lulus. A–H mencakup konfigurasi loopback opt-in. Gerbang 10.000 host selama 24 jam, pemulihan Ubuntu/OMV, dan otorisasi rilis tetap terbuka.

### Kandidat 0.3.2: kebijakan autentikasi dan primitif offline

Migrasi 32 membuat dua flag persisten independen dengan default OFF. Endpoint Admin membaca status dan revisi tanpa cache. Belum ada API pengaktifan atau perubahan jalur login. Modul Rust membuat state, nonce dan verifier PKCE acak serta challenge S256, dan memverifikasi TOTP enam digit dengan window berjalan dan satu window sebelumnya. API verifikasi mengembalikan step untuk dikonsumsi atomik oleh integrasi sesi. Uji memakai vektor publik [RFC 7636](https://www.rfc-editor.org/rfc/rfc7636) dan [RFC 6238](https://www.rfc-editor.org/rfc/rfc6238), tanpa layanan Google sungguhan. Callback, validasi token OIDC, penyimpanan rahasia TOTP terenkripsi, konsumsi atomik dan perubahan kebijakan dengan autentikasi ulang masih terbuka. Versi paket masih 0.3.0.

Checkpoint `904d751`: [binary mTLS](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51614688770) serta Windows dan Android lulus. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51614688772) meminta format satu kueri. [Benchmark PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51614698257/job/159535377092) lulus tes registrasi dan revocation lalu berhenti karena proses fixture SNMP lokal sudah berhenti. Koreksi format diterapkan. Gerbang CI penuh tetap wajib sebelum langkah autentikasi berikutnya.

### Checkpoint autentikasi 0.3.2

- Fondasi `53fe40b`: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51615477881) dan [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51615470902) lulus. Kebijakan Admin menyimpan toggle Google OIDC dan TOTP independen, keduanya OFF. Login yang aktif masih memakai alur lama.
- Percobaan OIDC menyimpan verifier PKCE dan nonce terenkripsi dengan kunci khusus. Pengambilan mengikat browser, kedaluwarsa, dan revisi kebijakan, lalu menghapus percobaan sekali pakai secara atomik. Salinan pemulihan membersihkan percobaan tertunda.
- Tahap berikutnya mencakup pengaturan operator, validasi ID token, pemetaan identitas, pembuatan sesi, serta pendaftaran dan verifikasi TOTP. Gerbang Google OIDC dan TOTP masih terbuka. Paket tetap 0.3.0.

- [Rust push `b90c807`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51617300570/job/159544123029) berhenti di pemeriksaan format. Koreksi ini mengikuti keluaran rustfmt. Verifikasi Rust, migrasi, dan pemulihan menunggu run koreksi.

- [Rust `fa4d4be`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51617466891/job/159544685266) lulus unit Rust untuk enkripsi, binding, dan penolakan perubahan ciphertext. [Lab PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51617472604/job/159544705468) lulus uji penyimpanan, kedaluwarsa, dan replay OIDC. Lab berhenti pada ekspektasi regresi polling: dua batch masing-masing 16 harus tetap berjumlah 32, terpisah dari nomor migrasi 33. Koreksi mengembalikan ekspektasi polling. Gerbang pemulihan kandidat menunggu run koreksi.

- Checkpoint `32f8ca3` lulus [Rust dan lab PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51618769702), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51618758441), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51618769644) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51618769610). Migrasi 33 dan pemulihan PostgreSQL sintetis lulus setelah ekspektasi polling dikoreksi.

### Daftar izin identitas Google

Migrasi 34 memakai issuer Google kanonis dan subject yang peka huruf besar-kecil. Daftar izin memberi peran Viewer atau Operator pada subject yang terdaftar dan aktif. Kueri mengharuskan toggle Google aktif pada revisi yang dipakai percobaan login. Pemulihan sintetis membandingkan daftar izin bersama kebijakan autentikasi. Callback, validasi ID token, pengelolaan daftar oleh Admin, dan penerbitan sesi tetap menjadi pekerjaan berikutnya.

[CI `7cd49b7`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51620138765/job/159553682914) lulus kompilasi dan regresi Compose. Job lab berhenti pada pembatas blok SQL dalam fixture penolakan peran Admin. Koreksi memakai pembatas bernama supaya pemeriksaan batasan peran berjalan di PostgreSQL.

Checkpoint `1850a77` lulus [lab PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51621262468/job/159557406189), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51621254738), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51621262419) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51621262429). Lab memeriksa daftar izin, revisi kebijakan, dan pemulihan PostgreSQL sintetis.

### Validasi ID token Google secara offline

Verifikator Rust memakai kunci publik JWKS tepercaya dan RS256. Token harus cocok dengan satu client ID, issuer Google, nonce percobaan dan jendela waktu. Subject hasil verifikasi memakai issuer kanonis untuk pencarian peran. Fixture memakai kunci publik sintetis dan menguji tanda tangan yang diubah, issuer dan audience salah, token kedaluwarsa, nonce salah, serta header yang menunjuk sumber kunci lain. Pengambilan JWKS melalui HTTPS, pertukaran authorization code, dan integrasi sesi masih terbuka.

[Rust push `2ff7c94`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51622601567/job/159561897558) berhenti pada urutan impor rustfmt. Koreksi mengikuti urutan yang diminta dan menjalankan ulang CI.

Checkpoint `27c3f84` lulus [uji unit token dan Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51622821613/job/159562614065), [benchmark dan pemulihan sintetis](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51622821613/job/159562614764), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51622810710), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51622821597) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51622821634).

### Transport Google OIDC

Klien Rust membentuk redirect PKCE dan pertukaran authorization code dengan [endpoint Google](https://developers.google.com/identity/openid-connect/openid-connect). Pertukaran kode dan pengambilan JWKS masing-masing memakai HTTPS dengan verifikasi nama host, batas waktu, penolakan redirect dan batas ukuran respons. Uji memakai server TLS loopback dan kredensial sintetis. Endpoint aplikasi dan pengaktifan kebijakan masih terbuka. Kedua toggle tetap default OFF dan paket 0.3.0.

[Rust push `6dca21a`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51623983110/job/159566543525) meminta format dua pemanggilan. Koreksi mengikuti keluaran rustfmt. Uji transport dan regresi tetap menjadi gerbang sebelum rute login.

[Rust push `ca40b79`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51624184034/job/159567217226) berhenti karena Clippy memperlakukan deprecation provider ring sebagai error. Klien Google dan fixture TLS memakai provider ring yang sama dengan agen, dengan pengecualian lint setempat seperti pada jalur mTLS. Benchmark PR terisolasi pada SHA tersebut lulus. Gate CI lengkap tetap wajib.

Checkpoint `10ffa17` lulus [Rust push dan uji TLS loopback](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51657554077/job/159678563855), [Rust PR dan lab](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51657562605), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51657562624) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51657562682).

### Handoff browser dan sesi Google

Migrasi 35 menyimpan digest handoff sekali pakai dan sesi Google. Handoff terikat browser, berlaku satu menit, dan dikonsumsi dalam transaksi yang membuat sesi 30 menit. Pencarian sesi memeriksa ulang status akun dan revisi kebijakan. Jalur ini menolak penerbitan dan penggunaan sesi saat TOTP aktif sampai verifikasi faktor kedua terintegrasi. Uji PostgreSQL mencakup penukaran serentak, browser salah, kedaluwarsa dan perubahan kebijakan. Salinan pemulihan laboratorium membersihkan sesi dan handoff setelah pembandingan snapshot. Endpoint Google dan pengaktifan operator masih terbuka. Versi paket tetap 0.3.0.

Checkpoint `031f63d` lulus [uji lab PostgreSQL](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51658604280/job/159682004443), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51658595216), [registrasi agen asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51658595155), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51658604278) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51658604250).

### Rute browser Google

Rute Google menyiapkan PKCE, memvalidasi callback, lalu menukar handoff melalui POST dengan Origin yang sama dengan callback terkonfigurasi. Browser menerima cookie sementara Secure dan HttpOnly. Token sesi diterima melalui respons JSON dan dipakai di header Authorization seperti sesi lain. Tombol Google muncul hanya pada HTTPS saat konfigurasi tersedia dan kebijakan efektif aktif. Variabel opsionalnya adalah `GOOGLE_OIDC_CLIENT_ID`, `GOOGLE_OIDC_CLIENT_SECRET`, `GOOGLE_OIDC_REDIRECT_URI` dengan jalur `/api/auth/google/callback`, dan `GOOGLE_OIDC_STATE_KEY` berupa 32 byte acak dalam Base64url tanpa padding.

Fixture loopback tidak mengikuti redirect Google. Fixture menguji kebijakan OFF, pembuatan redirect, penolakan Origin lain, cookie duplikat, handoff sekali pakai, izin Viewer, logout dan pencabutan sesi. Pertukaran kode dengan penyedia tiruan dalam alur browser penuh, pengaturan operator, dan 2FA pada semua metode login masih terbuka. Paket tetap 0.3.0.

[Rust push `d086b13`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51659765177/job/159685848248) meminta penyesuaian format pada rute dan konfigurasi. Koreksi mengikuti seluruh perubahan yang dilaporkan rustfmt. Verifikasi perilaku rute masih menunggu CI.

Checkpoint `af9e001` lulus [regresi login loopback dan pemulihan](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51659936312/job/159686411216), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51659929928), [registrasi agen](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51659929987), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51659936304) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51659936326).

### Material TOTP dan kode pemulihan

Migrasi 36 menyiapkan faktor terenkripsi yang terikat metode login, subject, dan generasi enrollment. Verifikator menyimpan langkah TOTP terakhir dan menolak langkah yang sudah dipakai atau di luar dua jendela yang diizinkan. Kode pemulihan 128-bit disimpan sebagai digest dan dikonsumsi atomik per generasi. Fungsi konsumsi memeriksa toggle TOTP dan revisi kebijakan. Salinan pemulihan sintetis mempertahankan ciphertext, penanda langkah, dan digest. Modul penyimpanan menerima kunci khusus TOTP. Pendaftaran, sambungan faktor ke sesi, pemisahan kunci pada konfigurasi server, kebijakan Admin, dan matriks empat kombinasi belum terintegrasi. Toggle tetap default OFF dan paket 0.3.0.

[Rust push `6c83b79`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51661075519/job/159690175805) meminta penyesuaian format modul TOTP. Koreksi mengikuti keluaran rustfmt. Uji faktor, replay, dan pemulihan tetap menunggu CI lengkap.

Checkpoint `8b55be1` lulus [unit Rust faktor dan kode pemulihan](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51661224252/job/159690662109), [PostgreSQL dan pemulihan](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51661230093/job/159690680803), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51661230119), dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51661230185). Dua klien yang memakai langkah atau kode pemulihan sama hanya menghasilkan satu konsumsi.

### Pendaftaran TOTP

Server dapat membuka pendaftaran dengan `TOTP_STORAGE_KEY`, yaitu 32 byte acak dalam Base64url tanpa padding dan berbeda dari kunci Google. Rute pendaftaran memerlukan sesi interaktif yang dibuat dalam lima menit terakhir. Faktor baru disimpan setelah kode pertama terbukti pada sesi yang sama. Konfirmasi mengembalikan delapan kode pemulihan dan menyimpan digest-nya. Restore PostgreSQL sintetis mempertahankan faktor aktif dan menghapus pendaftaran tertunda. Pendaftaran berjalan sementara enforcement masih OFF. Challenge untuk login, antarmuka pendaftaran, perubahan kebijakan Admin, dan matriks Google/TOTP masih terbuka.

[Rust push `0514a8f`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51662199846/job/159693924315) meminta format pada modul pendaftaran. Koreksi mengikuti keluaran rustfmt. Uji pendaftaran dan pemulihan menunggu CI.

Checkpoint `9b644c0` lulus [lab enrollment, regresi dan restore](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51662372016/job/159694489257), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51662366859), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51662372008), dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51662371784).

### Faktor kedua untuk login lokal dan LDAP

Migrasi 38 menautkan sesi lokal dan LDAP ke revisi kebijakan. Saat TOTP aktif, login meminta TOTP atau kode pemulihan setelah kata sandi sah. Pembentukan sesi dan konsumsi faktor terjadi dalam transaksi yang sama. Satu akun diberi lima percobaan faktor dalam lima menit sebelum faktor berhasil. Token statis untuk dashboard ditolak selama TOTP aktif. Form login mengikuti status kebijakan dan tombol keluar membatalkan sesi Google maupun sesi lokal dan LDAP. Pengujian memakai kebijakan yang diatur langsung di PostgreSQL sintetis. UI pengaturan Admin, faktor kedua pada sesi Google, dan empat kombinasi dengan penyedia tiruan masih terbuka. Paket tetap 0.3.0.

[Rust push `ee0e78a`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51663281611/job/159697508476) menerapkan pemeriksaan format sebelum unit. Koreksi mengikuti seluruh hunk rustfmt pada sesi dan verifikasi faktor. CI ulang diperlukan.

Checkpoint `7f99af1` lulus [login lokal dan LDAP dengan TOTP](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51663498769/job/159698217190), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51663491169), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51663498772), dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51663498820). Lab memeriksa replay, batas percobaan, pencabutan sesi, dan penolakan token statis saat TOTP aktif.

### Faktor kedua pada handoff Google

Migrasi 39 mengizinkan handoff Google ketika kedua kebijakan aktif. Handoff menunggu bukti TOTP atau kode pemulihan dan mengonsumsi bukti dalam transaksi pembentukan sesi. Sesi Google mencatat bahwa faktor kedua telah diverifikasi. Antarmuka menampilkan formulir kode jika server memerlukannya. Lab dapat mengatur empat kombinasi kebijakan langsung di basis data sintetis dan memakai handoff yang disiapkan tanpa jaringan Google. Callback dari penyedia tiruan secara penuh, pengaturan Admin dengan autentikasi ulang, dan UI pendaftaran TOTP tetap terbuka. Toggle default OFF dan versi paket tetap 0.3.0.

[Rust push `7707127`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51664683882/job/159702136205) meminta format pada handler handoff Google. Koreksi mengikuti keluaran rustfmt. Uji faktor kedua Google dan regresi tetap menunggu Actions.

Checkpoint `34b860a` lulus [lab handoff Google dan TOTP](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51664866249/job/159702729639), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51664859159), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51664866233), dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51664866230). Lab memakai handoff sintetis di batas identitas terverifikasi. Callback penyedia tiruan secara penuh tetap terbuka.

### Perubahan kebijakan autentikasi oleh Admin

Migrasi 40 menyediakan perubahan kedua toggle melalui API Admin. Perubahan memerlukan sesi interaktif dan verifikasi ulang kata sandi lokal atau LDAP. Jika kebijakan lama mewajibkan TOTP, transaksi juga memverifikasi konsumsi faktor saat perubahan disimpan. Revisi mencegah perubahan bersamaan dari menimpa satu sama lain dan membuat sesi revisi lama tidak berlaku. Aktivasi TOTP memerlukan faktor lokal hwadmin yang dapat dibuka dengan kunci aktif serta faktor Admin LDAP jika ia yang mengaktifkan. Audit merekam identitas pelaku, jalur, dan status HTTP. Kedua toggle masih default OFF, paket tetap 0.3.0, dan UI pengaturan serta UI pendaftaran tetap terbuka.

[Rust push `99bf7d4`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51665954076/job/159706379073) berhenti pada pemeriksaan format. Koreksi ini mengikuti rustfmt. Uji perubahan toggle dan autentikasi ulang menunggu run koreksi.

Checkpoint `4e081a2` lulus [perubahan kebijakan Admin dan audit](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51666111870/job/159706895749), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51666102902), [registrasi agen](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51666103082), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51666111864), dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51666111861).

### Antarmuka kebijakan dan pendaftaran TOTP

Sesi Admin interaktif menampilkan dialog Autentikasi untuk dua toggle, kata sandi ulang, dan faktor saat kebijakan saat ini mewajibkannya. Jika perubahan menaikkan revisi, dialog meminta pengguna masuk kembali. Sesi interaktif juga menampilkan 2FA saya untuk melihat status dan mendaftarkan aplikasi autentikator dengan kunci manual. Konfirmasi menampilkan kode pemulihan sekali. Menutup dialog membersihkan isinya, termasuk jika respons pendaftaran datang terlambat. Uji DOM menyimulasikan respons pengaturan. Daftar izin Google lewat API Admin dan uji callback utuh dengan penyedia tiruan masih terbuka.

[Rust push `c5b7c3b`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51667406646/job/159711140805) meminta format pada rute pendaftaran. Koreksi mengikuti rustfmt dan menjalankan ulang verifikasi UI serta lab.

Checkpoint `8f2d6e9` lulus [uji UI dan lab](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51667651798), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51667642314), [registrasi agen](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51667642343), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51667651695), dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51667651708).

### Pengelolaan akses Google

Migrasi 41 mengikat handoff dan sesi Google ke revisi identitas. Admin mencari subject Google dan mengatur status aktif serta peran Viewer atau Operator. Penyimpanan meminta autentikasi ulang dan faktor kedua sesuai kebijakan. Perubahan hanya mencabut sesi dan handoff identitas terkait. Mengaktifkan kembali identitas memerlukan login baru. Fixture PostgreSQL menguji revisi basi, pencabutan dan pembatasan peran. Alur lengkap dengan penyedia tiruan, uji 24 jam, pemulihan VM Ubuntu/OMV dan penerimaan Checkmk Ultimate tetap terbuka.

[Rust push `054f664`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51705993547/job/159838402078) meminta format handler identitas dan autentikasi ulang. Koreksi mengikuti rustfmt. Uji pengelolaan identitas masih menunggu hasil CI.

[Lab `3c44426`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51706177686/job/159839005682) menerima HTTP 422 saat fixture mencoba peran Admin. Helper Python kemudian keliru membaca respons teks sebagai JSON. Koreksi membedakan tipe respons untuk status kegagalan.

Checkpoint `f5169ca` lulus [pengelolaan akses dan pencabutan sesi Google](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51706837688/job/159841175830), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51706830386), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51706837727) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51706837784).

### Uji callback Google lengkap di loopback

Job PR khusus membangun binary penerimaan dengan fitur `oidc-loopback-lab`. Jalur fixture hanya bisa dipilih di Linux non-root dengan satu antarmuka loopback, tanpa kapabilitas efektif, dan rootfs read-only. Binary paket memakai konfigurasi standar. Penyedia TLS sementara menerbitkan authorization code satu kali, memeriksa PKCE, dan menandatangani ID token sintetis. Uji menjalankan callback, JWKS, nonce salah, browser salah, penolakan replay, enkripsi faktor, dan empat kombinasi toggle dengan PostgreSQL sementara. Uji memakai Docker `--network none`. Kedua toggle tetap OFF secara default, versi paket tetap 0.3.0, dan gerbang infrastruktur serta penerimaan Ultimate tetap terbuka.

[Rust push `965275d`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51708080099/job/159845307108) meminta format adapter lab. Koreksi ini mengikuti rustfmt. Bukti callback lengkap menunggu Actions.

[Lab `b8e10e8`](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51708202112/job/159845718195) mencapai callback dan menerima 503. Fixture berikut membuat CA dan sertifikat server localhost terpisah, membingkai respons HTTP dengan panjang yang eksplisit, dan mencatat nama rute sintetis bila terjadi kegagalan. Uji ulang menentukan hasilnya.

Checkpoint `59127ba` lulus [callback Google lengkap dan empat kombinasi toggle](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51708490901/job/159846663968), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51708490856), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51708484684), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51708490860), dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51708490841).

### Pemulihan akses dari salinan PostgreSQL

Uji lanjutan menyalin database autentikasi sintetis ke database baru di kontainer loopback. Uji membandingkan ciphertext dan digest pemulihan, membersihkan percobaan sementara serta sesi pada salinan, lalu memulai server salinan tanpa kunci TOTP. Uji memeriksa penolakan kode yang sudah habis dan pemulihan akses Admin dengan kode tersisa. Skenario memeriksa konsistensi aplikasi dan database. Pemulihan mesin Ubuntu/OMV secara penuh dan uji 10.000 host selama 24 jam tetap terbuka.

### Ringkasan penerimaan kandidat · 25 Desember 2026

- Auth `f9db71e` lulus [callback Google lengkap, empat keadaan kebijakan, dan pemulihan Admin](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51709437804/job/159849817257), [Rust and Compose untuk PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51709437712), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51709432468), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51709437735), dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51709437721). Penerimaan Google memakai penyedia TLS tiruan di kontainer tanpa jaringan eksternal.
- Dalam konfigurasi lab, isi `GOOGLE_OIDC_CLIENT_ID`, `GOOGLE_OIDC_CLIENT_SECRET`, `GOOGLE_OIDC_REDIRECT_URI`, dan `GOOGLE_OIDC_STATE_KEY` untuk menyiapkan Google. Kunci TOTP memakai `TOTP_STORAGE_KEY` yang berbeda. Kedua kunci penyimpanan berupa 32 byte acak dalam Base64url tanpa padding. Redirect Google memakai HTTPS dengan jalur `/api/auth/google/callback`.
- Admin mengatur subject Google terverifikasi dari menu Autentikasi → Identitas Google. Pengguna mendaftarkan autentikator dari 2FA saya sebelum TOTP diwajibkan dan menyimpan kode pemulihan yang ditampilkan sekali. Admin mengubah toggle setelah memasukkan kata sandi dan faktor sesuai kebijakan berjalan. Perubahan kebijakan meminta login kembali.
- Checkmk mendokumentasikan konfirmasi kode saat pendaftaran autentikator dari menu pengguna. HWMonitoring mengikuti alur konfirmasi melalui 2FA saya dengan pengaturan kunci manual dan kode pemulihan. Referensi federasi Checkmk mendokumentasikan SAML. Kandidat menggunakan Google OIDC dan daftar izin issuer serta subject. Pengujian penerimaan pada Checkmk Ultimate masih terbuka. [Pengguna dan 2FA Checkmk](https://docs.checkmk.com/latest/en/wato_user.html) · [Federasi SAML Checkmk](https://docs.checkmk.com/latest/en/saml.html)
- Gerbang kapasitas masih memerlukan runner sintetis terisolasi yang dapat menjalankan 10.000 host selama 24 jam kontinu sesuai `UPGRADE1-STATUS.md`. Gerbang pemulihan mesin masih memerlukan VM lab Ubuntu dan OMV beserta snapshot yang dapat dipulihkan. Bukti PostgreSQL saat ini hanya mencakup konsistensi data autentikasi, pencabutan sesi pada salinan, dan pemulihan Admin. Versi paket tetap 0.3.0.

## Restore dua site dengan binary cmkagent terpin v20 · 29 Desember 2026

[CI 58b992e](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52370533122) lulus lima workflow; [benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52370533122/job/161985266494) meluluskan 4/4 integrasi registry (5,54 detik), termasuk restore TLS peer sintetis, dan seluruh rangkaian sesudah timeout job disesuaikan. [Regresi cmkagent asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52367549594) lulus pada commit kode identik 4df1d5d. SHA-256 server `3f45b29d02f118132e2458e1d7f0fa5a90a92315165709f31fdb068312a6c998`, smoke binary_checked=true hanya 100 host/3 putaran, bukan endurance.

Perluas fixture networkless binary cmkagent asli terpin SHA-256 `0c9373547c6d6510abb2584ec1934e566f766a6d74aee3fc2edf9ef7e889441f`: dua site independen, satu revoked dan satu registered. Aktifkan hasil discovery B dan simpan histori pra-backup. Hentikan server sumber, bukan agen; backup PostgreSQL melalui socket private serta CA/receiver/poller kedua site. Pulihkan ke cluster baru tanpa re-enrollment, verifikasi registry, host, check dan sampel identik, UUID kedua site dan status pencabutan. Site A wajib menolak pull dan last_seen tidak berubah; site B wajib pull melalui binary asli yang masih hidup dan menambah satu sampel per check aktif, histori lama dan registry tetap identik. Cabut B pada salinan, kedua pull ditolak; sumber utuh dan registry agen byte-identik. Semua dijalankan dalam kontainer non-root, read-only, loopback-only; input binary acuan tetap read-only. Pemeriksaan diff lokal lulus, eksekusi CI masih diperlukan. Tidak mencakup agen Windows setelah restore, 10.000 agen mTLS, pemulihan VM/operator, paritas Ultimate atau endurance v9.
