# PRD HWMonitoring · RustMon

**Dokumen kebutuhan produk · Revisi 1.1 (baseline 16 Desember 2026) · Status kandidat 27 Desember 2026**

Kandidat aktif: [PR #36](https://github.com/Dot-Dodik/HWMonitoring/pull/36), hanya `agent-mtls-v031`, paket 0.3.0; migrasi kandidat 47, berbeda dari baseline di bawah. [UPGRADE2.md](UPGRADE2.md) memuat matriks v11–v20 terbaru dan bukti per SHA. Atas instruksi terbaru pemilik, fokus pengembangan v19–v20; endurance v9 kembali menjadi gerbang terbuka sampai runner lab khusus tersedia. Gerbang kapasitas belum lulus; perlu satu runner lab terisolasi yang dapat bertahan lebih dari 24 jam. Penerimaan VM Ubuntu/OMV dan keputusan rilis tetap terpisah; tidak boleh ada akses ke produksi dalam pengembangan.

| Identitas | Nilai |
|---|---|
| Produk | Sistem monitoring perangkat dan layanan terpusat milik Dot-Dodik |
| Asal kode | [HWMonitoring PR #34](https://github.com/Dot-Dodik/HWMonitoring/pull/34) · `native-stabilization-v30` |
| Baseline | [553f5476ef](https://github.com/Dot-Dodik/HWMonitoring/tree/553f5476ef889171de23a6474b742eb389cc13295ace5bcbc858cc045aa92e20) ditambah perubahan preset grafik dan ekspor v8 di cabang ini |
| Versi | Paket Rust 0.3.0, migrasi database sampai 27. v3.2–v10 adalah penanda roadmap, bukan nomor rilis paket. |
| Status | Kandidat lab. Belum ada persetujuan produksi atau pembuktian 10.000 host aktif selama 24 jam. |
| Pemilik keputusan | Pemilik HWMonitoring menetapkan prioritas, kapasitas, toleransi risiko dan izin transisi lingkungan |
| Acuan | Alur kerja Checkmk Ultimate dan Community, [AddOn-cmk-Rust](https://github.com/Dot-Dodik/AddOn-cmk-Rust) dan [cmkagent-rust](https://github.com/Dot-Dodik/cmkagent-rust) |

**Keputusan produk.** Satu server harus mampu mengelola banyak site dan menurunkan pekerjaan operator. Jalur utama untuk agen custom adalah **Add host → Rescan → Accept All**. Operator perlu membedakan gangguan nyata, perangkat yang sedang tidak dipakai, data terlambat, dan periode tanpa pengukuran. Keberhasilan mencakup ketepatan status, keamanan tindakan, biaya sumber daya dan pemulihan data.

## Isi

1. [Mandat dan sasaran](#1-mandat-dan-sasaran)
2. [Pengguna dan hak akses](#2-pengguna-dan-hak-akses)
3. [Arsitektur dan bahasa](#3-arsitektur-dan-bahasa)
4. [Minimum requirements dan kapasitas](#4-minimum-requirements-dan-kapasitas)
5. [Instalasi dan konfigurasi lab](#5-instalasi-dan-konfigurasi-lab)
6. [Host dan discovery](#6-host-dan-discovery)
7. [Agen dan kontrak data](#7-agen-dan-kontrak-data)
8. [Core Rust dan penyimpanan](#8-core-rust-dan-penyimpanan)
9. [Dashboard dan NOC](#9-dashboard-dan-noc)
10. [Insiden dan eskalasi](#10-insiden-dan-eskalasi)
11. [Histori SLA dan ekspor](#11-histori-sla-dan-ekspor)
12. [Matriks API](#12-matriks-api)
13. [Keamanan dan privasi](#13-keamanan-dan-privasi)
14. [Operasi dan pemulihan](#14-operasi-dan-pemulihan)
15. [Pengujian dan bukti](#15-pengujian-dan-bukti)
16. [Roadmap dan gerbang rilis](#16-roadmap-dan-gerbang-rilis)
17. [Referensi dan pengendalian perubahan](#17-referensi-dan-pengendalian-perubahan)

## 1. Mandat dan sasaran

Tim mengelola server, perangkat jaringan, PC, laptop dan PDA dengan jadwal hidup berbeda. Perangkat infrastruktur diharapkan tersedia terus. Endpoint boleh dimatikan di luar jam kerja. Operator perlu mengetahui layanan terdampak, umur data, penanggung jawab dan tindakan terakhir.

Skenario regresi meniru distribusi 68 host dan 1.515 layanan, terdiri atas 1.339 OK, 68 WARN, 98 CRIT dan 10 UNKNOWN. Dalam fixture, 24 host mempunyai data baru dan 44 mempunyai data lama. Ini data buatan. Stale tidak membuktikan perangkat mati.

| ID | Prioritas | Kebutuhan | Ukuran penerimaan |
|---|---|---|---|
| OBJ-01 | P0 | Monitoring independen | Dashboard, API, polling, DB, NOC dan ekspor bekerja tanpa proses Nagios, Checkmk, CGI atau NOC eksternal |
| OBJ-02 | P0 | Melindungi instalasi aktif | Tidak ada akses atau perubahan ke Checkmk Raw port 8081, OMV, data, volume atau agen produksi |
| OBJ-03 | P1 | Registrasi singkat | Target custom terdaftar dapat dipindai dan diterima sekaligus tanpa memilih layanan satu per satu |
| OBJ-04 | P0 | Status dapat dipercaya | Replay tidak memulihkan kesegaran secara keliru, data kosong bukan OK, layanan ignored tetap ignored |
| OBJ-05 | P0 | Beban satu server | Selesaikan gerbang 24 jam dan ulangi dengan komposisi yang mewakili pengguna |
| OBJ-06 | P0 | Pemulihan | Pulihkan salinan ke database terpisah, verifikasi tabel dan API, sumber tetap utuh |
| OBJ-07 | P1 | Operasi terpadu | Pengguna dapat menelusuri site → host → layanan → bukti → tindakan → hasil |

P0 menghalangi tahap terkait bila gagal. P1 adalah fungsi utama operator yang kekurangannya harus diterima secara eksplisit. P2 memuat peningkatan berikutnya. Istilah **tersedia** berarti sudah ada implementasi. **Parsial** berarti masih ada skenario terbuka. **Target** berarti perlu dibuktikan atau dikembangkan. Aturan proses dan kriteria kelulusan tidak otomatis menjadi fitur aplikasi.

Tidak termasuk dalam mandat ini adalah penyalinan aset komersial, kompatibilitas seluruh plug-in Checkmk, pemindahan RRD produksi, pemasangan agen jarak jauh, pengiriman ke penerima nyata, merge, deployment atau rilis. Repositori acuan hanya dibaca.

## 2. Pengguna dan hak akses

Peran manusia bersifat kumulatif dan berlaku global. Site merupakan filter operasional. Jika dua organisasi tidak boleh melihat data satu sama lain, kandidat belum memenuhi kebutuhan tersebut dalam satu instalasi.

| Aktor | Diizinkan | Batas |
|---|---|---|
| Tanpa login | Halaman awal, healthz serta status aktivasi dan formulir login | Tidak membaca data monitoring terlindungi |
| Viewer | Dashboard, host, inventaris, detail, grafik, worker, notifikasi dan laporan termasuk unduhan | Tidak mengubah data, melihat kontak atau menyetujui layanan |
| Operator | Hak Viewer, ACK, downtime, Cardbook baca, Rescan, tandai notifikasi dibaca | Tidak mengedit konfigurasi, aturan atau keputusan discovery |
| Admin | Hak Operator, host, riwayat, profil, Cardbook tulis, aturan, discovery, audit, ringkasan pengiriman | Tidak otomatis berwenang mengelola OS atau merilis aplikasi |
| Agen push | Ingest, replay dan inventaris dengan kredensial agen | Tidak mengakses API pengelolaan manusia |
| Worker | Polling sesuai target terdaftar dan identitas worker | Proses worker tidak menyajikan dashboard |

Alur Viewer berakhir pada bukti atau laporan. Operator memeriksa waktu data dan revisi sebelum bertindak. Admin meninjau konflik, memulihkan konfigurasi dan menilai batas cakupan. QA wajib menguji setiap jalur termasuk penolakan akses langsung melalui API.

## 3. Arsitektur dan bahasa

| Komponen | Bahasa dan teknologi | Tanggung jawab |
|---|---|---|
| Server dan worker | Rust edisi 2021, Axum 0.8, Tokio 1, Hyper 1, Serde | HTTP, autentikasi, penjadwalan, validasi, pembatasan kerja dan ekspor |
| Pustaka bersama | Rust | Identitas, normalisasi JSON v1/v2, unit, threshold dan profil |
| Penyimpanan | PostgreSQL 16, SQL, PL/pgSQL, tokio-postgres 0.7 | Status, transaksi, trigger, antrean, agregasi, audit dan migrasi |
| Antarmuka | HTML, CSS dan JavaScript di `web/index.html` | Disertakan dalam binary. Perubahan tampilan memerlukan build server baru. |
| Agen desktop | Rust, antarmuka OS Linux dan Windows | Pengumpulan, buffer, push dan pull |
| Android | Java, Rust melalui JNI, Gradle | Pratinjau, pembacaan seluler dan antrean HTTPS |
| Operasi dan QA | Shell, Python, Node.js, Dockerfile, YAML, GitHub Actions | Paket, simulator, regresi, DOM, benchmark dan pemulihan |

Bahasa panduan dan alur utama adalah Bahasa Indonesia. Label seperti All Hosts, ACK, Rescan dan Accept All dipertahankan untuk operator. Kunci JSON, enum dan jalur API menggunakan nama teknis stabil. Format tanggal lokal pada UI harus dibedakan dari UTC pada ekspor.

**Aliran data**

1. Agen atau simulator menghasilkan snapshot site dan host.
2. API atau worker memeriksa identitas, izin, batas, waktu dan konfigurasi.
3. Writer menulis ke PostgreSQL. Aturan menentukan status, layanan baru, sampel dan perubahan keadaan.
4. Browser meminta data per halaman. Preferensi lokal dan draf bukan sumber kebenaran konfigurasi.
5. Pekerja menangani pengambilan pekerjaan, laporan, pemeliharaan dan antrean pengiriman. Tujuan luar kosong dalam lab.
6. Operator melihat hasil tindakan dan bukti. Mutasi divalidasi kembali di server.

**Topologi.** Embedded menjalankan API dan penjadwal pull pada proses yang sama. Central menjalankan API tanpa penjadwal pull tertanam. Worker menjalankan polling atas daftar targetnya. Gunakan identitas worker unik. Uji beberapa replika pada satu host tidak membuktikan ketahanan terhadap hilangnya mesin, gateway, DB atau storage.

## 4. Minimum requirements dan kapasitas

### 4.1 Minimum fungsional dan lingkungan acuan

| Lingkungan | Persyaratan atau baseline pengujian |
|---|---|
| Compose | Linux, Docker Engine dan plugin Compose dengan healthcheck, profiles dan `up --wait`. Runtime Debian Bookworm slim dan PostgreSQL 16 Bookworm. Rust host tidak wajib untuk build Docker. |
| Ubuntu | Ubuntu Server dengan Docker dan Compose yang berfungsi. Paket agen DEB menargetkan Ubuntu 24.04 amd64. Dukungan server dan paket agen dinilai terpisah. |
| OpenMediaVault | Kandidat platform Docker pada mesin lab terpisah. Direktori privat lokal, volume persisten, ruang cadangan dan port bebas. Versi minimum OMV belum disertifikasi. |
| Build native | Rust/Cargo 1.88.0 sebagai baseline server dan desktop. Gunakan Cargo.lock serta --locked. Linker sesuai platform. |
| Lab integrasi | Linux x86_64 non-root, Python 3.11+ sebagai baseline panduan, PostgreSQL 16 dengan initdb, pg_ctl, psql, pg_dump, pg_restore di PATH dan riwayat Git lengkap untuk migrasi. |
| Web | Node.js 22+ dan npm untuk uji. Browser dengan JavaScript modern, Fetch, dialog HTML dan CSS responsif. Batas versi per browser belum disertifikasi. |
| Windows | Agen ZIP x64. Variasi versi OS, izin layanan dan sensor masih memerlukan uji fisik. |
| Android | Android 8+ ARM64. Build Linux x86_64 dengan JDK 17, SDK 35, NDK, Gradle 8.11.1, Rust 1.91.1 dan target aarch64-linux-android. |
| Waktu dan jaringan | Jam server, DB dan agen sinkron. Simulator memakai loopback dengan ruang jaringan yang terisolasi. |

### 4.2 Usulan awal mesin lab

**Minimum hardware produksi belum terukur.** Angka berikut adalah hipotesis untuk merencanakan lab terpisah, bukan hasil sertifikasi atau jaminan kapasitas. RAM menghitung seluruh sistem termasuk PostgreSQL.

| Skenario | CPU | RAM | Ruang SSD kosong awal | Catatan |
|---|---:|---:|---:|---|
| Eksplorasi fungsi | 2 vCPU | 4 GiB | 30 GiB | Pisahkan build bila mengganggu uji |
| Regresi, upgrade dan pemulihan | 4 vCPU | 8 GiB | 80 GiB | Sediakan ruang dua database, dump, WAL dan image |
| Eksperimen 10.000 host | 8 vCPU | 16 GiB | 200 GiB | Ukur pertumbuhan aktual sebelum uji panjang, naikkan bila perlu |

Mesin acuan pengguna mempunyai 2 core fisik, 4 thread dan sekitar 7,6 GiB RAM bersama aplikasi lain. Satu cuplikan CPU atau RAM tidak cukup untuk menyimpulkan kapasitas tersisa. Mesin produksi tersebut tidak dipakai sebagai lab.

### 4.3 Model kapasitas

- Laporan per detik = host / interval detik. Pada 10.000 host setiap 120 detik diperlukan sekitar 83,33 laporan/detik. Interval 60 detik memerlukan 166,67 laporan/detik.
- Sampel per hari = host × metrik numerik aktif × 86.400 / interval. Pada interval 120 detik, tiga metrik menghasilkan 21,6 juta titik dan 20 metrik menghasilkan 144 juta titik.
- Pada polling 10.000 host setiap 60 detik, 32 slot perlu rata-rata pekerjaan kurang dari 192 ms untuk satu worker dalam kondisi ideal. Tambahkan overhead, timeout dan antrean. Kapasitas push tidak membuktikan kapasitas pull.
- Ukur pertumbuhan DB, indeks, WAL, log, laporan, agregat, backup dan ruang restore. Pantau CPU, swap aktif, RSS, I/O, latensi p95/p99, usia data, laju penolakan dan backlog. RSS binary Rust tidak mencakup DB.

## 5. Instalasi dan konfigurasi lab

1. Siapkan VM atau mesin kosong, checkout bersih cabang kandidat dengan SHA terverifikasi dan direktori yang tidak diekspor lewat SMB/NFS. Jangan memakai volume, proyek atau .env yang digunakan instalasi berjalan.
2. Siapkan image kandidat dan PostgreSQL dalam lingkungan build. Untuk lab tertutup, sediakan dependensi dan image terlebih dahulu. Build standar `docker compose build server` dapat memerlukan registry dan repositori paket.
3. Di checkout lab baru jalankan `sh scripts/init.sh`. Skrip mempertahankan .env lama bila sudah ada. Simpan file privat. Set `PORT=18080` bila bebas dan biarkan semua tujuan luar, direktori, worker dan target nyata kosong.
4. Jalankan pemeriksaan berikut hanya di lab dengan image lokal dari SHA yang sudah diperiksa.

```bash
git branch --show-current
git rev-parse HEAD
docker compose -p hwmonlab34 config --quiet
docker compose -p hwmonlab34 up -d --no-build --pull never --wait
docker compose -p hwmonlab34 ps
curl --fail --silent --show-error http://127.0.0.1:18080/healthz
```

5. Harapkan HTTP 200. Buka `http://127.0.0.1:18080/` dari mesin lab. Aktifkan hwadmin sesuai [login pertama](README.md#login-pertama-di-lab). Pastikan `local/collector` melapor. Collector container bukan pengukuran lengkap mesin fisik.
6. Uji hak Viewer dan Operator, discovery, ACK, downtime, ekspor serta restore. Simpan bukti tersanitasi. Hentikan hanya proyek lab dengan `docker compose -p hwmonlab34 stop`. Pertahankan volume untuk investigasi.

| Parameter | Aturan |
|---|---|
| PORT, BIND_ADDR | Compose menerbitkan 127.0.0.1 pada port host default 8080 menuju port 8080 container. Binary langsung default 127.0.0.1:8080. |
| DB_PASSWORD, DATABASE_URL, pgdata | Compose memakai db:5432 dan volume permanen. Mengubah .env tidak mengubah sandi database yang sudah dibuat. |
| ADMIN_TOKEN, AGENT_TOKEN | Wajib berbeda untuk server API. Agen tidak menerima token admin. |
| VIEWER_TOKEN, OPERATOR_TOKEN | Opsional dan unik. Nilai kosong menonaktifkan jalur token peran terkait. |
| POLL_ROLE, SERVER_ID, WORKER_ID | embedded, central atau worker. Gunakan ID unik pada proses aktif. |
| PULL_TARGETS, WORKER_TARGETS, PULL_TOKEN | Daftar target manual dan worker. Token pull HTTP harus terpisah. |
| DB_WRITERS, MAX_PENDING_PUSH | 1–16 writer per proses, default 4. Slot push 1–1.024, default 64. Compose dasar belum meneruskan MAX_PENDING_PUSH. |
| SITE, MONITOR_HOST, INTERVAL | Identitas dan frekuensi. Desktop default 60 detik dengan batas 5–120. Collector Compose 15 detik. |
| AGENT_MODE, AGENT_PROTOCOL, SERVER_ADDR, PULL_BIND | Default push, protokol 2 dan bind pull desktop 127.0.0.1:9876. |
| AGENT_PROFILE, PLUGIN_DIR, BUFFER_DIR, HW_INVENTORY | Profil, sumber data plugin, antrean persisten dan inventaris tambahan. |
| LDAP_URL, LDAP_BASE_DN, LDAP_ROLES | LDAPS opsional, pemetaan uid=role. |
| WEBHOOK_URL, WEBHOOK_ID, WHATSAPP_URL, TELEGRAM_URL, SMTP_URL, SMTP_FROM | Nonaktifkan pengiriman nyata selama lab. Gunakan simulator lokal. |

## 6. Host dan discovery

### HOST-01 · Identitas dan konfigurasi

Identitas host adalah pasangan site dan host. Nama sama di dua site tetap berbeda. Gunakan ID internal untuk tindakan. Site dan host native menerima 1–100 byte huruf ASCII, angka, titik, tanda hubung dan garis bawah. Alias dibatasi 200 byte pada API, 100 karakter pada formulir.

Admin meninjau selisih sebelum menerapkan. Kembali mempertahankan draf di dialog, Batalkan membuangnya. Simpan dengan revisi yang dibaca. Identitas ganda atau revisi lama harus ditolak. Perubahan kelompok 1–50 host memakai penguncian berurutan. Satu ketidakcocokan membatalkan seluruh kelompok. Riwayat maksimum 20 revisi sebelumnya per host. Memulihkan alias, mode dan status menghasilkan revisi baru, tanpa memulihkan DB, kontak atau keputusan discovery.

| Status | Makna |
|---|---|
| enabled | Pemantauan aktif sesuai mode |
| paused | Monitoring ditangguhkan, tetap di inventaris |
| archived | Dikeluarkan dari pemantauan rutin, histori mengikuti retensi |
| pending / online / stale | Kesegaran terpisah dari konfigurasi. Belum melapor, segar atau melewati 180 detik. |

### DISC-01 · Aturan layanan

| Kondisi | Respons |
|---|---|
| Host push baru dengan laporan sah | Jalur native dapat membuat host push. Evaluasi batas identitas agen sebelum perluasan. |
| CPU, Memory, Filesystem / pada laporan native | Langsung aktif saat pertama masuk |
| Metrik tambahan native atau nama baru cmkagent-rust | Keputusan awal new, menunggu persetujuan |
| Accept | Aktifkan satu layanan setelah memeriksa keputusan, waktu observasi dan jumlah kehilangan |
| Accept All | Hanya daftar layanan baru yang terdeteksi, maksimal 512 ID unik, waktu seen sejajar dan revisi host cocok. Satu konflik membatalkan seluruh daftar. |
| Ignore | Status ignored tetap dipertahankan saat rescan. Untuk memulihkan, lakukan perubahan individual. |
| Hilang sekali dari snapshot lengkap | Tambah penghitung, jangan hapus layanan atau metrik |
| Hilang dua kali berturut-turut | Vanished kecuali ignored. Nilai status menjadi UNKNOWN. |
| Muncul kembali | Reset penghitung kehilangan tanpa membatalkan keputusan admin |
| Snapshot parsial atau agen gagal dibaca | Jangan menganggap seluruh layanan menghilang. Kesegaran tetap dihitung. |

Layanan baru di luar daftar yang ditinjau tetap pending. Setelah sukses, muat ulang tabel dan jumlah. Histori layanan tambahan dimulai dari laporan aktif berikutnya.

### INV-01 · Inventaris

Inventaris memuat model, CPU, RAM KiB, OS dan pasangan nama/versi paket bila tersedia. API membatasi badan sampai 256 KiB dan 4.096 pasangan paket. Bidang teks inventaris terkait maksimal 256 byte tanpa karakter kontrol. RAM yang diberikan harus positif. Inventaris lebih tua dari 48 jam ditandai basi secara terpisah dari heartbeat host. UI menyediakan kategori, pencarian dan pagination paket. Ketiadaan inventaris bukan alasan menjadikan layanan CRIT.

## 7. Agen dan kontrak data

### AG-01 · RustMon native

| Jalur | Perilaku | Batas |
|---|---|---|
| Push | POST /api/ingest | Token agen, status dan mode sesuai |
| Pull | HTTP GET /v1/report pada target terdaftar | Respons 200, maksimum 16.384 byte dan identitas cocok |
| Hybrid | Push rutin, pull cadangan | Polling saat belum pernah melapor atau terlambat lebih dari 125 detik. Token pull dan push berbeda. |
| Replay | POST /api/replay | Waktu sampel asli wajib. Tidak mengubah kesegaran, ACK, discovery atau status saat ini. |
| SNMPv3 | Uptime perangkat lab terdaftar | Net-SNMP dan konfigurasi baca terbatas. Belum ada katalog SNMP penuh. |

**v1.** CPU, memory dan disk berupa persentase 0–100. Hingga 64 layanan tambahan. Jika services tidak disertakan, daftar tambahan dianggap tidak lengkap.

**v2.** Snapshot memuat version, site, host, complete dan 1–67 metrik dengan ID unik. Nilai numerik harus terbatas dan sesuai domain, atau null untuk data tidak tersedia. Ambang warn dan crit tidak boleh sama. Metrik inti memakai percent.

```json
{
  "version": 2,
  "site": "lab",
  "host": "node-01",
  "complete": false,
  "metrics": [
    {"id":"CPU","unit":"percent","value":42,"limits":{"warn":80,"crit":95}},
    {"id":"Battery","unit":"percent","value":null,"limits":{"warn":25,"crit":10}}
  ]
}
```

| Unit JSON | Tampilan | Domain |
|---|---|---|
| percent | % | 0–100 |
| celsius | °C | −273,15 hingga 10.000 |
| dbm | dBm | −200 hingga 100 |
| ms | ms | 0 hingga 10¹⁵ |
| seconds | s | 0 hingga 10¹⁵ |

### AG-02 · Platform dan jaringan terputus

- Linux mengumpulkan metrik inti dan sensor yang tersedia. Tekanan sumber daya, inode, layanan dan paket bergantung OS, konfigurasi dan izin.
- Windows mengumpulkan CPU, RAM, drive sistem, uptime dan baterai bila tersedia. Sensor dan izin perlu uji fisik.
- Android memerlukan HTTPS. CPU yang tidak terbaca dapat dihilangkan. Antrean memori menampung hingga 120 laporan. Penutupan aktivitas dapat menghilangkan antrean. Belum ada jaminan layanan latar belakang permanen.
- Buffer desktop opsional menyimpan hingga 120 laporan privat dan mencoba maksimal delapan laporan lama per putaran pemulihan. Pada interval 60 detik, kapasitas tersebut hanya sekitar dua jam.
- Bila header `x-hw-sample-ms` diberikan, waktu epoch milidetik tidak boleh lebih dari 60 detik ke depan. Laporan langsung berumur maksimal 180 detik dan replay maksimal 24 jam. Replay menambah sampel numerik layanan aktif dengan unit cocok tanpa menciptakan transisi baru.

### AG-03 · Profil dan plugin

Profil Bakery versi 1 memuat site, host, mode, interval 5–120 detik, revisi positif dan maksimal 12 nama plugin unik. Nama setiap plugin 1–32 karakter huruf kecil ASCII, angka, garis bawah atau tanda hubung. Tidak ada token atau perintah dalam profil. Pembuatan profil memerlukan host aktif dan revisi tepat.

Contoh validasi offline adalah `agent --check-profile lab node-01 2 < profile.json`. Pemeriksaan menolak payload lebih dari 4.096 byte. Saat startup, agen memeriksa semua konflik konfigurasi sebelum menerapkan nilai. Plugin memakai berkas data lokal. Distribusi otomatis bertanda tangan dan pencabutan perangkat individual masih menjadi target.

### AG-04 · cmkagent-rust

1. Daftarkan simulator seperti `PULL_TARGETS=lab/PC-99=cmkagent:agent-lab:6556`. Pada worker terpisah, atur WORKER_TARGETS sesuai penempatan. Browser tidak menentukan tujuan TCP bebas.
2. Pilih Add host, site lab, host PC-99, Pull dan Enabled. Tinjau dan terapkan. Mode Hybrid tidak diterima untuk target ini.
3. Rescan membaca satu respons TCP plain tanpa mengirim perintah atau token. Timeout 8 detik, ukuran maksimal 2 MiB dan 512 nama unik. Harus ada header check_mk, Hostname cocok tanpa membedakan kapitalisasi dan penutup baris terakhir.
4. Parser hanya mengambil `<<<local:sep(0)>>>` dan `<<<local:cached(epoch,ttl):sep(0)>>>`. Section mentah tidak otomatis menghasilkan layanan baru. Nama maksimal 255 byte, perfdata 4.096 byte dan ringkasan disimpan hingga 2.048 karakter.
5. Kode 0–3 berarti OK, WARN, CRIT dan UNKNOWN. Cache kedaluwarsa menjadi UNKNOWN. Komponen numerik pertama yang didukung dipakai untuk grafik. Bila tidak sesuai, kode status menjadi nilai cadangan. Perfdata asli tersedia di detail.
6. Pilih Accept All. Rescan berikutnya mempertahankan Ignore. Nama host salah, nama ganda, respons kosong atau baris akhir terpotong ditolak tanpa menghapus layanan lama.

**Batas transport.** TCP plain tidak mengautentikasi identitas secara kriptografis. Gunakan simulator di lab tepercaya dan terisolasi. Pendaftaran mTLS Checkmk Raw serta HTTP push cadangan dari agen custom belum didukung oleh pembaca ini. Jangan menonaktifkan mTLS, mencabut registrasi atau memasang ulang agen aktif.

## 8. Core Rust dan penyimpanan

### CORE-01 · Transaksi

- Validasi dilakukan sebelum penulisan. Saat slot push penuh, kembalikan 429. Klien terputus tidak boleh membebaskan slot sebelum kerja SQL selesai.
- Writer menggunakan prepared statement. Snapshot memperbarui host dan layanan melalui operasi SQL atomik. Kunci host mengoordinasikan perubahan mode dan status.
- Layanan diidentifikasi oleh site, host dan nama. Perubahan status mengubah timestamp dan membersihkan ACK. Status yang tetap mempertahankan ACK pada laporan biasa.
- Poller mengklaim hingga 16 host per kueri dengan `FOR UPDATE SKIP LOCKED`, lalu menjadwalkan ulang sekitar 60 detik kemudian. Tersedia 32 slot per proses yang juga dipakai pull manual. Worker dengan heartbeat lebih lama dari 45 detik tidak dinilai online.
- Pemeliharaan dapat mengubah layanan aktif pada host enabled menjadi UNKNOWN bila seen melewati 180 detik. Transisi mengikuti giliran pemeliharaan.

### CORE-02 · Status dan ambang

Tanpa nilai, status native UNKNOWN. Metrik v2 bernilai tanpa limits menghasilkan OK sebelum aturan server. Untuk warn < crit, nilai ≥ crit adalah CRIT dan nilai ≥ warn yang belum mencapai crit adalah WARN. Untuk ambang terbalik, bandingkan menggunakan ≤. Contoh CPU 80/95 menghasilkan WARN pada 80 dan CRIT pada 95. Baterai 25/10 menghasilkan WARN pada 20 dan CRIT pada 10.

Kedua ambang harus terisi dan berbeda, atau keduanya kosong untuk menghapus override. Gunakan revisi aturan dan unit yang cocok. Jangan mencampur unit pada seri. Kode custom tetap dipakai untuk state tanpa metrik numerik dan UNKNOWN. Untuk angka yang didukung, aturan eksplisit dapat mengganti status.

### DATA-01 · Entitas

| Entitas | Isi dan integritas |
|---|---|
| host_observations | Status eksplisit, waktu penerimaan server, aktor, host dan revisi. Pembersihan bertahap setelah 25 jam. |
| monitored_hosts, host_config_history | Identitas, revisi, status, last_seen, next_poll dan konfigurasi sebelumnya |
| checks | Layanan, seen, changed, unit, state, decision, aturan, downtime, ACK, ringkasan dan perfdata |
| samples, sample_rollups | Nilai per waktu dan agregat per layanan, unit, resolusi dan status |
| host_inventory | Data inventaris per host dan umur penerimaan sendiri |
| events, notifications | Jejak peristiwa serta transisi yang layak diberitahukan |
| bulk_actions | Aktor dan request_id unik beserta payload dan hasil |
| host_cardbook, contact_policy, contact_queue | Kontak, revisi, jadwal, kanal dan percobaan |
| report_schedule | Check dan rentang unik, zona, generasi, due, kegagalan dan workbook terakhir |
| directory_sessions, access_audit | Digest sesi, masa berlaku, aktor, jalur tindakan dan hasil |
| poll_workers, rustmon_migrations | Heartbeat, penghitung pekerjaan dan nomor migrasi |

## 9. Dashboard dan NOC

| ID | Layar | Perilaku penerimaan |
|---|---|---|
| UI-01 | Navigasi | Lokasi halaman, pencarian, menu sesuai peran, konteks kembali dan akses keyboard |
| UI-02 | Services | Cari host atau layanan, pilih site dan status, lihat masalah yang diakui maupun belum |
| UI-03 | All Hosts | Baris per host, nama, alias, umur laporan, jumlah layanan per status dan drill-down tanpa mencampur site |
| UI-04 | Host management | Edit, pratinjau, pemulihan, discovery, pilihan kelompok dan profil |
| UI-05 | Detail | State, waktu, nilai, grafik, SLA, keluaran agen, aturan dan tindakan sesuai izin |
| UI-06 | Tampilan tersimpan | Hingga 30 per konteks browser. Kunci berdasarkan akun lokal, akun LDAP atau peran token bersama. Tidak tersinkron lintas perangkat. |
| UI-07 | Laporan | Ringkasan site, CSV halaman dan XLSX layanan. Pintasan XLSX dari baris layanan memfokuskan pemilih rentang tanpa langsung mengunduh. |
| UI-08 | Wallboard | Pertahankan site, halaman, filter dan waktu pembaruan. Keluar lewat tombol atau Esc ketika dialog tertutup. Gunakan Viewer pada layar bersama. |

Dashboard dan NOC menampilkan 50 entri per halaman mulai indeks 0. Daftar administrasi mengambil 51 untuk mengetahui halaman berikutnya. Laporan site memakai langkah 100. Refresh UI sekitar 15 detik terpisah dari waktu pengambilan sampel. Data kosong, kegagalan jaringan dan belum pernah melapor harus dapat dibedakan. Jangan mengandalkan warna saja. Validasi fokus keyboard, keterbacaan ponsel dan tampilan TV tetap diperlukan.

### NOC-01 · Prioritas

- INFRA mendeteksi token seperti router, mikrotik, ruijie, reyee, unifi, omada, switch, firewall, server, srv, ap, sw dan fw. ENDPOINT mengenali pc, laptop, pda, desktop dan notebook. Batas token berupa titik, tanda hubung, garis bawah atau batas nama. Angka tambahan didukung. INFRA diprioritaskan. Sisanya UNCLASSIFIED.
- Hitungan INFRA kritis dan jumlah data terlambat terpisah. Endpoint dimatikan tidak dianggap kegagalan jaringan. Nama host merupakan petunjuk, bukan klasifikasi perangkat terverifikasi.
- Untuk baterai dan storage UNKNOWN dengan data terlambat lebih dari 180 detik, tampilkan petunjuk status terukur terakhir dalam 24 jam bila ada. Kenali nama model seperti Health_Storage (SSD). Jangan mengubah status aktual berdasarkan kartu historis.
- Filter kartu tidak boleh mengubah jumlah global site pilihan. Kartu memprioritaskan CRIT, WARN, UNKNOWN dan OK. Ringkasan site memakai CRIT, UNKNOWN, WARN dan OK. Tema gelap, terang dan kontras tinggi tidak mengubah hak akses.

## 10. Insiden dan eskalasi

### INC-01 · ACK dan downtime

1. ACK tunggal berlaku untuk state non-OK dengan changed cocok. Catatan maksimal 500 byte. Catatan kosong setelah trim menghilangkan ACK tunggal.
2. Pilih 1–50 ID unik untuk aksi massal. Gunakan catatan tidak kosong maksimal 500 byte tanpa karakter kontrol dan request_id 16–64 karakter heksadesimal. Sertakan changed dan, untuk downtime atau cancel, revisi yang sesuai.
3. Durasi 1–10.080 menit. Start nol berarti sekarang, selain itu epoch detik maksimal 365 hari ke depan. Satu jendela saat ini atau mendatang per layanan. Batas awal inklusif dan akhir eksklusif.
4. Downtime menahan notifikasi transisi baru. Pengukuran, event dan SLA tetap berjalan. Pesan yang sudah mengantre tidak otomatis dibatalkan.
5. Aktor, request_id dan payload sama mengembalikan hasil terdahulu. Payload berbeda dengan ID sama ditolak. HTTP sukses dapat berisi hasil campuran.

| Hasil | Respons operator |
|---|---|
| applied | Periksa status akhir |
| unavailable | Periksa status host dan layanan |
| stale | Muat ulang sebelum membuat pilihan baru |
| ok / acknowledged | Masalah pulih atau telah ditangani |
| overlap | Tinjau jendela maintenance terdahulu |

### INC-02 · Cardbook dan pemberitahuan

Cardbook dibaca Operator dan diubah Admin dengan revisi. Peran kontak adalah pic, it_ops dan supervisor. Kanal mencakup webhook, perantara WhatsApp, Telegram dan email. Status pesan dibaca berbeda dari pengakuan masalah.

Jadwal memakai WIB Asia/Jakarta, WITA Asia/Makassar dan WIT Asia/Jayapura. Kebijakan hari kerja memerlukan jam harian dan melewati akhir pekan. Kalender libur nasional belum ditentukan. Delay maksimal 10.080 menit. Cooldown maksimal 1.440 menit dan tidak digabung dengan delay atau jam harian. Bila tujuan sama, pilih peran paling awal yang memenuhi syarat. Digest menyimpan transisi terakhir per layanan.

Validasi ulang kontak, revisi dan keadaan insiden untuk pekerjaan tertunda. Retry pada jalur pengiriman dibatasi hingga lima percobaan dengan jeda meningkat. Penerima harus siap menghadapi duplikasi. Uji hanya melalui loopback dan alamat fiktif.

## 11. Histori SLA dan ekspor

### HIST-01 · Masa simpan

| Data | Kebijakan |
|---|---|
| Mentah | Sekitar 24 jam sebelum agregasi |
| Bucket 5 menit | Sampai sekitar 30 hari |
| Bucket 1 jam | Sampai sekitar 1 tahun |
| Bucket harian | Sampai sekitar 5 tahun |
| Event dan notifikasi | Bersihkan setelah 30 hari |
| Audit akses | Bersihkan setelah 90 hari |
| Sesi lokal dan LDAP | Kedaluwarsa 30 menit |
| Konfigurasi host | Maksimal 20 revisi sebelumnya |

Pemeliharaan bertahap dapat membuat data bertahan melewati batas nominal. Retensi tersebut tidak otomatis berlaku pada semua tabel. Tetapkan kebijakan tambahan untuk kontak, inventaris, aksi massal, backup dan arsip.

### SLA-01 · Ketersediaan

Jendela bergulir 24 jam dibagi menjadi 24 bucket satu jam mengikuti waktu kueri. Sampel berstatus berlaku hingga sampel berikut atau maksimal 180 detik. Potong di batas jendela dan jam. Replay tanpa status tidak memperpanjang pengukuran. API mengurutkan jam terlama dahulu dan UI menampilkan terbaru dahulu.

- Tersedia = durasi OK + WARN. Gangguan = durasi CRIT. Terukur = tersedia + gangguan.
- Cakupan harian = 100 × terukur / 86.400 detik. Untuk per jam gunakan 3.600 detik.
- Ketersediaan = 100 × tersedia / terukur. Jika terukur nol, tampilkan belum ada data. UNKNOWN dan gap tidak dianggap tersedia.
- Contoh 20 jam tersedia, 1 jam gangguan dan 3 jam kosong memberikan cakupan 87,5% dan ketersediaan sekitar 95,238%. Selalu laporkan keduanya.

Jumlah per jam harus cocok dengan total harian. Jumlah sampel OK bukan SLA berbasis waktu. SLA bulanan, kalender layanan dan pengecualian maintenance merupakan target pengembangan.

### SLA-02 · Observasi host eksplisit

Di lab, Admin dapat mencatat satu observasi dengan `POST /api/hosts/{id}/observations` dan JSON `{"revision":1,"state":"UP"}`. Gunakan revisi aktual host enabled. Server menerima UP, DOWN, UNREACHABLE dan UNKNOWN. Server menetapkan waktu dan aktor. Kirim hanya hasil baru, tanpa replay atau pengulangan otomatis. Setiap permintaan sukses membuat observasi baru. Revisi atau status host yang tidak sesuai menghasilkan 409. Viewer dan Operator hanya boleh membaca laporan.

Ekspor `GET /api/reports/xlsx?site=fixture&scope=host_sla` menampilkan jendela bergulir 24 jam, hingga 500 host per permintaan. Tambahkan parameter host untuk memilih satu host. Durasi berlaku sampai observasi berikutnya atau 180 detik, mana yang lebih dahulu. Jeda atau pengarsipan host menghentikan observasi dengan UNKNOWN. Waktu terukur adalah UP + DOWN + UNREACHABLE. Cakupan memakai 86.400 detik sebagai penyebut. Ketersediaan memakai waktu terukur. Saat waktu terukur nol, persentase ketersediaan kosong. UNKNOWN dan celah termasuk waktu tidak terukur. Maintenance belum dikecualikan.

Tidak ada impor data lama atau inferensi dari keadaan layanan dan laporan agen. Perekaman otomatis oleh pengamat independen, pengujian skala, kebijakan pengiriman ulang dan kalender layanan tetap terbuka.

### REP-01 · Grafik dan Excel

Grafik dan XLSX langsung berbagi pemilih durasi. Kirim satu parameter days atau seconds. Empat belas rentang AddOn dipertahankan bersama opsi historis 1.825 hari. Durasi tetap tidak mengikuti panjang bulan kalender.

| Rentang | Resolusi | Parameter contoh |
|---|---|---|
| 5, 15, 30 menit dan 1 jam | 1 menit | `seconds=300` |
| 5 jam, 12 jam dan 24 jam | 5 menit | `seconds=18000` atau `days=1` |
| 7 dan 30 hari | 1 jam | `days=7` |
| 90, 180, 365, 730, 1.460 dan 1.825 hari | 1 hari | `days=1460` |

Lembar Data memakai UTC, rata-rata tertimbang, minimum, maksimum, jumlah pengukuran dan CRIT. Grafik memuat tiga seri. Laporan satu hari menambahkan 24 baris SLA. Jangan mengisi interval tanpa data sebagai nol. Maksimal dua ekspor bersamaan per replika dan pembatas terpisah untuk pembacaan seri.

Statistik metrik XLSX (`scope=rrd`) untuk satu host aktif menerima preset `range` atau pasangan `from` dan `through` YYYY-MM-DD (UTC inklusif, maksimum 31 tanggal), bukan keduanya. Rentang tanggal membaca sampel sejak tengah malam awal sampai sebelum tengah malam setelah tanggal akhir, dibatasi waktu kueri saat ini; tanggal mulai di masa depan tidak memiliki hasil. Gabungkan sampel mentah dan bucket arsip yang sepenuhnya berada dalam jendela dengan rerata berbobot jumlah observasi. Jangan mengisi Last dari nilai arsip. Tampilkan batas waktu aktual, tanggal yang diminta dan jumlah arsip pada workbook. Pertahankan 500 layanan, timeout kueri 12 detik, izin Viewer serta batas ekspor. Default 24 jam dan format preset lama tidak berubah. Matriks dan Grafik XLSX (`scope=rrd_matrix`) juga menerima pasangan tanggal UTC inklusif maksimum 31 hari yang telah selesai, dengan resolusi harian dan tanpa preset bersamaan. Gunakan rerata berbobot untuk sampel mentah dan bucket arsip yang utuh dalam satu hari; jangan membagi bucket yang melintasi batas hari atau mengisi celah dengan nol. Lembar Cakupan grafik mencatat tanggal dan resolusi. Preset yang ada tetap berlaku untuk data terkini. Ekspor SLA host dan layanan menerima pasangan tanggal UTC inklusif untuk 1–31 hari selesai, tanpa preset bersamaan. Durasi dinormalisasi terhadap jumlah detik periode; observasi yang melintasi batas dipotong, dan kondisi tanpa data tetap tidak terukur. Untuk layanan, hitung gabungan interval maintenance yang beririsan periode dan jangan menyimpulkan SLA dari bucket arsip metrik. Periode SLA mencatat tanggal dan durasi. Preset 5 menit–24 jam, batas 500 target dan timeout 12 detik dipertahankan. Kalender workbook gabungan belum didukung.

Jadwal hanya mendukung 1, 30, 365 atau 1.825 hari. Worker mengklaim pekerjaan dua menit dan menaikkan generasi. Hasil lama tidak boleh menimpa generasi baru. CSV halaman hanya meliputi halaman tersebut. Kesetaraan tujuh cakupan laporan dan perbandingan loss/latency multi-target belum diklaim.

## 12. Matriks API

Kontrak kandidat mengikuti router di [server.rs](src/bin/server.rs). Setiap baris menyebut peran minimum. Kredensial agen memiliki jalur otorisasi tersendiri. Gunakan ID yang dikembalikan API dan cek ulang keadaan objek sesudah mutasi.

| Metode | Path | Akses | Hasil yang diharapkan |
|---|---|---|---|
| GET | / | Publik | HTML konsol |
| GET | /healthz | Publik | Kesiapan database untuk menulis |
| GET | /api/local-admin | Publik | Status setup tanpa kredensial atau cache |
| POST | /api/local-admin | Kunci admin saat aktivasi, lalu kredensial lokal | Aktivasi satu kali atau autentikasi hwadmin |
| POST | /api/login | Publik | Sesi direktori jika diaktifkan dan identitas sah |
| POST | /api/logout | Pengguna | Akhiri sesi dinamis, hapus kredensial klien |
| POST | /api/ingest | Agen | Laporan saat ini |
| POST | /api/replay | Agen | Pulihkan histori tertunda |
| POST | /api/inventory | Agen | Kirim inventaris |
| GET | /api/dashboard | Viewer | Halaman hasil sesuai site, status, q dan mode NOC |
| GET | /api/hosts | Viewer | Daftar host untuk pengelolaan |
| GET | /api/hosts/{id} | Viewer | Inventaris dan layanan host |
| GET | /api/reports | Viewer | Ringkasan laporan |
| GET | /api/workers | Viewer | Kondisi worker |
| GET | /api/checks/{id} | Viewer | Detail pemeriksaan |
| GET | /api/checks/{id}/series | Viewer | Titik grafik menurut durasi |
| GET | /api/checks/{id}/xlsx | Viewer | Workbook langsung |
| GET | /api/checks/{id}/scheduled | Viewer | Artefak jadwal terakhir bila tersedia |
| GET | /api/notifications | Viewer | Daftar pemberitahuan |
| GET | /api/hosts/{id}/contacts | Operator | Kontak operasional |
| POST | /api/hosts/{id}/poll | Operator | Jalankan pemeriksaan ulang |
| POST | /api/checks/{id}/ack | Operator | Perbarui penanganan insiden |
| POST | /api/bulk | Operator | Aksi pada daftar pemeriksaan |
| POST | /api/notifications/{id}/read | Operator | Tandai telah dibaca |
| POST | /api/hosts | Admin | Simpan konfigurasi host |
| POST | /api/host-changes | Admin | Terapkan perubahan kelompok |
| GET | /api/hosts/{id}/history | Admin | Periksa revisi konfigurasi |
| POST | /api/hosts/{id}/contacts | Admin | Simpan kontak dengan kontrol revisi |
| POST | /api/hosts/{id}/profile | Admin | Buat profil agen |
| POST | /api/hosts/{id}/accept-all | Admin | Terima hasil discovery yang masih berlaku |
| POST | /api/hosts/{id}/services/{check} | Admin | Putuskan satu layanan |
| POST | /api/checks/{id}/rule | Admin | Simpan aturan |
| GET | /api/bulk | Admin | Riwayat operasi massal |
| GET | /api/delivery | Admin | Ringkasan antrean pengiriman |
| GET | /api/audit | Admin | Jejak aktivitas |

Batas body standar 16 KiB, inventaris 256 KiB, Accept All 64 KiB. Klien harus mengecek status sebelum mengurai respons. Unduhan sukses berisi berkas biner. Jangan menyimpan respons gagal sebagai workbook.

| Status | Perilaku klien yang disyaratkan |
|---|---|
| 400, 422 | Tandai input tidak sah dan pertahankan isian aman untuk diperbaiki |
| 401, 403 | Minta autentikasi baru jika sesi kedaluwarsa atau tampilkan pembatasan peran bila akses ditolak |
| 404 | Bedakan objek yang hilang dan artefak terjadwal yang belum tersedia |
| 409 | Muat revisi terkini dan minta tinjauan ulang sebelum menyimpan |
| 413 | Kurangi ukuran payload sesuai kontrak tanpa memotong snapshot secara diam-diam |
| 429 | Tunda pembacaan berikutnya dan batasi percobaan ulang |
| 500, 502, 503, 504 | Pertahankan konteks, periksa kesehatan dan hasil operasi sebelum mengulang mutasi |

## 13. Keamanan dan privasi

### AUTH-01 · Administrator lokal

- Pada instalasi baru atau hasil upgrade, tampilkan username tetap `hwadmin`. Wajib membuat kata sandi unik, minimal 15 karakter dan maksimal 1.024 byte. Verifikasi kunci pemilik `ADMIN_TOKEN`, pasangan password dan confirmation serta batas panjang pada server. Tidak ada kata sandi bawaan.
- Satu baris pada `local_admin` menyimpan salt acak 16 byte dan verifier PBKDF2-HMAC-SHA256 600.000 iterasi, 32 byte. Penyisipan bersamaan hanya boleh menghasilkan satu pemenang. Aktivasi berikutnya dengan kunci sah mengembalikan 409. Login biasa tanpa aktivasi gagal.
- Sesi 30 menit memakai aktor `local/hwadmin` terpisah dari LDAP. Simpan token sesi di memori halaman dan digest di basis data. Setelah berhasil, buka All Hosts dengan label peran dan nama akun. Logout membatalkan sesi. Uji akses audit sesudah logout harus mendapat 401.
- Login lokal dibatasi dua pekerjaan hash bersamaan per proses. Terapkan pembatasan tambahan di proxy sebelum membuka akses jaringan. Login token dan direktori tetap tersedia terpisah. Token admin lama tetap berwenang. Aktivasi bukan rotasi token.
- Uji pemulihan penuh perlu menyertakan tabel local_admin dan memastikan sesi lama tidak diaktifkan kembali. Reset lokal mandiri belum tersedia.

### Kontrol operasional

| ID | Aturan operasional | Bukti penerimaan lab |
|---|---|---|
| SEC-01 | Pisahkan token per peran dan agen. Gunakan nilai acak unik minimal 24 karakter ASCII alfanumerik, tanda hubung atau garis bawah. Contoh pembuatan lokal `openssl rand -hex 32` | Startup menolak nilai tak sah sesuai validasi. Periksa kredensial lama setelah rotasi |
| SEC-02 | Simpan konfigurasi sensitif di luar Git dengan izin terbatas. Larang token di URL, contoh, screenshot, log dan ekspor | Tinjau artefak dengan nilai dummy sebelum disimpan |
| SEC-03 | Validasi izin pada server untuk setiap aksi. Tampilan tombol mengikuti hak pengguna | Uji tiap peran melalui API dan UI, pastikan penolakan tidak mengubah objek |
| SEC-04 | Gunakan loopback dalam lab. Untuk rancangan akses lintas mesin wajib ada terminasi HTTPS, pembatas jaringan dan validasi sertifikat | Dokumentasikan batas TLS. Koneksi PostgreSQL NoTls dan TCP biasa agen custom masih membutuhkan isolasi |
| SEC-05 | Gunakan identitas individual untuk tindakan administratif yang memerlukan atribusi | Verifikasi sesi LDAPS, kedaluwarsa 30 menit, logout dan pencatatan aktor. Token statis bersama tidak membuktikan identitas personal |
| SEC-06 | Batasi pembacaan kontak dan perlakukan inventaris, ekspor, log serta backup sebagai data sensitif | Gunakan PIC fiktif. Periksa tampilan Viewer, akses Operator dan audit mutasi |
| SEC-07 | Tolak ukuran, durasi dan identitas tidak sah sebelum pekerjaan mahal. Batasi antrean serta paralelisme | Uji input batas, permintaan bersamaan dan pemulihan sesudah penolakan |
| SEC-08 | Gunakan simulator lokal untuk seluruh kanal. Jangan mengarahkan polling atau notifikasi ke infrastruktur aktual | Lampirkan konfigurasi tujuan yang sudah disamarkan dan bukti tidak ada pengiriman keluar |

Jejak POST terautentikasi perlu memuat aktor, peran, jalur dan hasil tanpa menyimpan isi rahasia. Cakupan audit GET, ketahanan terhadap perubahan log, pemisahan tenant dan enkripsi backup harus diverifikasi tersendiri. Saat ada indikasi kebocoran, hentikan uji, isolasi artefak, rotasi kredensial lab, periksa audit dan uji ulang akses sebelum melanjutkan.

## 14. Operasi dan pemulihan

1. Catat SHA, hash binary, versi skema, konfigurasi nonrahasia, volume dan ukuran awal. Pastikan ruang cukup untuk sumber, dump dan database pemulihan.
2. Buat titik pemulihan sebelum migrasi pada klaster sintetis. Catat waktu dan checksum. Jangan gunakan satu volume bersama untuk dua versi penulis.
3. Uji basis kosong dan fixture v1.0, v1.8 serta v2.3. Periksa migrasi kumulatif sampai 18, inventaris 19, operasi massal 20, histori konfigurasi 21, dukungan agen custom 22, akun lokal 23 dan riwayat observasi host 24. Restart kedua harus mempertahankan data.
4. Jalankan health check, ingest, discovery, pembacaan UI, ACK, grafik, unduhan serta satu skenario antrean lokal. Catat latensi, kesalahan, backlog, CPU, RSS, I/O dan ruang tersisa.
5. Pulihkan dump ke database baru. Cocokkan `rustmon_migrations`, `monitored_hosts`, `host_config_history`, `checks`, `samples`, `host_inventory` dan `events`. Bandingkan isi penanda dan baca API dengan proses baru.
6. Jika hasil berbeda, hentikan kandidat lab dan pertahankan sumber. Jalankan image lama terhadap salinan pra-migrasi yang kompatibel. Jangan mengarahkan binary lama ke skema baru tanpa uji kompatibilitas.
7. Catat kehilangan data maksimum yang teramati dan waktu sampai pembacaan serta penulisan kembali normal. Sasaran RPO dan RTO perlu ditetapkan pemilik sebelum penggunaan nyata.

Pada uji restore Compose, verifikasi checksum konfigurasi, dump dan volume TLS; uji penolakan salinan backup yang dimodifikasi sebelum restore. Bandingkan digest sampel sumber dan salinan, ID image container aktual, CA dan pembacaan nilai API tanpa mengirim ulang laporan. Catat waktu monotonic sampai DB, TLS dan HTTP siap; hasil tersebut bukan RTO/RPO produksi.

Pemulihan tujuh tabel belum membuktikan pemulihan semua volume, konfigurasi, rahasia, seluruh antrean atau lampiran. Uji terpisah harus mencakup pembatasan akses setelah restore dan pencegahan pengiriman ulang ke penerima nyata.

Untuk failover PostgreSQL fisik di lab, `scripts/test-db-failover.sh` harus membuktikan replay hingga WAL LSN yang ditargetkan, penolakan node read-only sebelum promosi, kesamaan jumlah dan digest SHA-256 seluruh baris sampel sebelum dan sesudah promosi, serta keutuhan sampel lama setelah ingest berikutnya. Gunakan port loopback sementara, periksa direktori data cluster, dan tampilkan tahap serta log diagnostik yang menyamarkan kredensial fixture jika gagal. Ini bukan bukti RPO nol untuk semua pola gangguan, failover otomatis produksi atau pemulihan VM. Uji terpisah pada cluster hasil promosi harus mencatat laporan HTTP 204 sebelum penghentian PostgreSQL mode immediate, memastikan kontrol cluster belum berstatus shutdown bersih, mencocokkan digest dan jumlah sampel setelah restart, membaca nilai melalui API tanpa pengiriman ulang, lalu membuktikan tiga sampel baru tanpa mengubah sampel lama. Catat waktu monotonic hingga database, pembacaan API dan penulisan baru terverifikasi; angka fixture bukan target RTO organisasi maupun simulasi kehilangan daya fisik.

## 15. Pengujian dan bukti

| Pengujian | Data dan kriteria utama |
|---|---|
| Unit Rust | Parser, batas parameter, hasil status, pembulatan dan penolakan durasi ambigu atau overflow |
| Integrasi PostgreSQL | Basis kosong, migrasi, replay, konkurensi, deduplikasi, SLA dengan gap dan konsistensi agregat |
| UI [dashboard.cjs](tests/dashboard.cjs) | Tiga lebar, fokus, filter, pilihan massal, pintasan XLSX dan semua durasi grafik |
| Laporan [test-delivery.py](scripts/test-delivery.py) | Buka workbook hasil API, cek isi, seri, rentang, jadwal, respons kesalahan dan kanal simulasi |
| Agen | Build Windows dan Android pada SHA sama. Uji fixture agen custom terpisah dari build agen bawaan |
| Resiliensi | Perpindahan gateway dan pemulihan data dalam lingkungan Compose sekali pakai |
| Kapasitas | Gunakan proses server yang sama sepanjang uji, ukur respons dan konsumsi sumber daya DB serta host |

### Bukti acuan sintetis

[Job baseline 553f5476ef](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49688269641/job/153055104818) mencatat tiga putaran 10.000 host dengan 16 klien HTTP. Durasi 3,476 / 3,561 / 3,675 detik dan p95 permintaan 7,65 / 8,11 / 7,91 ms. Pembacaan dashboard pada 200.000 layanan memerlukan 0,222 detik. Pemulihan terbatas tujuh tabel sekitar 0,70 detik. Angka tersebut hanya berlaku untuk konfigurasi job tersebut. Uji singkat 100 host dan 300 laporan selama 12 detik hanya memvalidasi mekanisme pengukuran.

### Gerbang v9

1. Siapkan runner terisolasi yang dapat hidup lebih dari 24 jam, PostgreSQL sementara, ruang terpantau, loopback dan data sintetis. Catat spesifikasi serta batas proses dan pastikan tidak ada tujuan produksi.
2. Ikuti [prosedur endurance](UPGRADE1-STATUS.md). Gunakan 10.000 host, tiga metrik, batch 100 dan 720 putaran berjarak 120 detik. Target 7.200.000 laporan dan 21.600.000 pengukuran.
3. Simpan log JSONL lengkap berisi pembukaan, 720 putaran dan penutupan. Jangan menggabungkan potongan dari sesi berbeda. Verifikasi dengan `python3 scripts/verify-endurance.py "$proof/endurance.jsonl" target/release/server`.
4. Wajib lulus seluruh pemeriksaan waktu, latensi, kapasitas disk, RSS, kontinuitas, jumlah laporan dan hash dengan `mode=24h`, `endurance_24h=true`, `binary_checked=true`, `runtime_identity_recorded=true`, `lab_telemetry_recorded=true`, `cpu_telemetry_recorded=true`, `final_inventory_checked=true` dan `retention_accounted=true` untuk log percobaan baru. Simpan hasil verifikasi, konfigurasi, SHA dan metrik PostgreSQL bersama bukti.
5. Jalankan `scripts/test-endurance-scale.py` sebagai uji terpisah pada lab dengan ruang disk memadai. Fixture 21,6 juta observasi dari SQL langsung mengukur skalabilitas audit akhir; gelombang HTTP tambahan mengukur ingest, daftar, filter, dashboard dan XLSX saat histori besar. Hasil satu gelombang bukan endurance kontinu.
6. Ulangi dengan profil layanan representatif, kueri interaktif, gangguan konektivitas, replay dan ekspor serentak. Laporkan selisih antara tiga metrik dan jumlah layanan nyata. Jangan menganggap tiga metrik setara dengan seluruh layanan satu host.

Uji Chrome v19 memakai 10.000 host/200.000 layanan sintetis dengan delapan penulis loopback pada site terpisah (hingga 1.000 host tambahan). Verifikasi bahwa setiap interaksi daftar/filter memiliki permintaan API yang beririsan dengan ingest yang diakui; ukur latensi API/render/interaksi, serta audit jumlah host, layanan, histori nilai dan nilai aktif terhadap laporan yang diakui. Uji singkat tidak menggantikan endurance.

## 16. Roadmap dan gerbang rilis

Angka di kolom pertama menandai urutan pekerjaan. Versi paket ditentukan oleh [Cargo.toml](Cargo.toml). Perubahan cabang kandidat tidak mengubah halaman default main atau GitHub Releases.

| Tahap | Hasil yang diuji | Syarat keluar |
|---|---|---|
| v3.2 | Navigasi konsol | Menu dapat dijangkau lewat keyboard, hak akses konsisten |
| v3.3 | All Hosts dan pencarian | Pencarian per host, site dan pemulihan filter tetap akurat lintas halaman |
| v3.4 | Layanan | Telusuri status ke detail tanpa mencampur host bernama sama |
| v3.5 | Grafik | Rentang, unit, interval kosong dan nilai agregat sesuai sumber |
| v3.6 | Inventaris | Identitas, atribut perangkat dan waktu pengamatan dapat dilacak |
| v3.7 | Filter dan laporan | Hasil ekspor sesuai cakupan dan zona waktu yang ditampilkan |
| v3.8 | ACK dan downtime | Peran, daftar sasaran, konflik dan histori dapat diperiksa |
| v3.9 | Performa | Kueri terbatas dan hasil paginasi konsisten pada fixture besar |
| v4 | Validasi | Regresi UI, API dan migrasi lulus pada kandidat yang sama |
| v5 | Setup dan agen | Registrasi, profil dan Add host → Rescan → Accept All lolos uji idempotensi |
| v6 | Core Rust | Polling, ingest, replay, worker dan transisi status pulih setelah gangguan |
| v7 | Histori SLA | Durasi per jam dan hari cocok, cakupan kosong dinyatakan eksplisit |
| v8 | Kesetaraan AddOn, parsial | Tutup matriks NOC, Cardbook, eskalasi, tujuh cakupan Excel, perbandingan multi-target serta histori |
| v9 | Endurance, terbuka | Lampirkan bukti kontinu yang lolos pemeriksa dan hasil profil representatif |
| v10 | Instalasi dan pemulihan, parsial | Instalasi bersih, upgrade, restore lengkap, rollback image dan penerimaan operator pada lab terpisah |

Sebelum uji fisik, catat seluruh penyimpangan, dampak dan keputusan pemilik. Hentikan proses bila data hilang, izin keliru, target produksi terjangkau, artefak berbeda SHA atau terjadi pengiriman di luar lab. Lulus CI tidak memberikan izin melakukan merge, rilis atau deployment.

## 17. Referensi dan pengendalian perubahan

- [Status dan langkah reproduksi](UPGRADE1-STATUS.md) menjadi acuan progres. [README](README.md) memuat panduan operator.
- [AddOn-cmk-Rust](https://github.com/Dot-Dodik/AddOn-cmk-Rust) menjadi acuan fungsi dan [cmkagent-rust](https://github.com/Dot-Dodik/cmkagent-rust) menjadi acuan data agen custom. Keduanya hanya dibaca.
- [Antarmuka](web/index.html), [ekspor](src/export.rs), [agregasi](src/export.sql) dan [router](src/bin/server.rs) menjadi rujukan kontrak aktual.
- [Perubahan v8](https://github.com/Dot-Dodik/HWMonitoring/commit/af29773144f48c562e85764fce1459f0a44b4a4e0e1bba1a5a8962aebce3ecf5) menutup rangkaian perubahan preset dan pengujian integrasi.

Sebelum setiap pekerjaan, cek status PR, HEAD, CI terakhir dan pekerjaan aktif. Bila HEAD berpindah, baca ulang perubahan dan hindari penimpaan. Bila PR ditutup atau pekerjaan selesai, berhenti. Simpan perubahan hanya pada cabang kandidat. Catatan serah terima minimal memuat SHA, cakupan perubahan, uji lulus atau gagal, tautan run, batas hasil dan langkah berikut. Perubahan kontrak API harus memperbarui UI, pengujian positif dan negatif, dokumentasi serta strategi kompatibilitas. Setiap perubahan skema memerlukan jalur pemulihan yang diuji.

## 18. Kandidat berikutnya (0.3.1 dan 0.3.2)

Lanjutkan dari versi 0.3.0 setelah PR #35. [Roadmap mTLS](AGENT-MTLS-ROADMAP.md) menetapkan tahapan A–H, sumber agen yang terkunci, fixture wire, gerbang penerimaan dan urutan autentikasi Google OIDC serta 2FA TOTP native Rust. Kedua fitur login memiliki sakelar independen default OFF. Jangan mengaktifkan fitur mTLS atau mengubah versi paket sebelum uji penerimaan. Kriteria v3.2–v20 yang masih terbuka tetap berlaku.

### Bukti kandidat autentikasi · 25 Desember 2026

PR #36 membuktikan callback Google OIDC dengan penyedia TLS tiruan di loopback, empat kombinasi toggle, registrasi TOTP, autentikasi ulang Admin, kontrol daftar izin dan pencabutan sesi di lab. Uji salinan PostgreSQL membuktikan bahwa kode pemulihan terpakai tetap ditolak dan kode tersisa memulihkan akses Admin saat kunci penyimpanan TOTP absen. Toggle default OFF dan versi paket tetap 0.3.0. Gerbang kapasitas kontinu, pemulihan mesin Ubuntu/OMV, dan uji penerimaan Ultimate mengikuti dokumen upgrade. [Roadmap](AGENT-MTLS-ROADMAP.md) · [Bukti CI](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51709437804/job/159849817257)




### Bukti rollback operasional v20 (lab, 28 Desember 2026)

Rollback image memakai dump pra-upgrade dan volume terpisah. Penerimaan minimal fixture: image baseline terpin benar-benar berjalan; data baseline dibaca tanpa resend dengan digest histori sama; laporan baru diterima HTTP 204 dan menghasilkan tiga sampel serta nilai dashboard yang benar; seluruh tabel sumber migrasi tetap sama. Laporan setelah titik backup harus tetap ada di sumber tetapi tidak muncul pada salinan rollback. Ukur waktu monotonic sampai verifikasi DB, baca dan tulis; jangan mengartikan selisih ini sebagai RTO/RPO fisik. Uji ini tidak menggantikan pemulihan VM Ubuntu/OMV atau keputusan rilis. Uji integrasi keputusan lulus berdasarkan Actions, bukan fixture stub lokal.

### Audit gelombang pendek v19 (28 Desember 2026)

Profil HTTP campuran 1.000/5.000/10.000 host hingga 200.000 layanan mesti memverifikasi setiap identitas layanan, jumlah sampel baru, nilai aktif dan nilai sampel yang memiliki timestamp gelombang. Digest kanonis sampel lama per layanan dibandingkan sebelum dan sesudah tahap. Fixture rollback-only wajib mendeteksi perubahan nilai baru/historis dengan jumlah baris tetap. p95 daftar host dan dashboard ≤1.500 ms, filter host dan pencarian persis ≤1.000 ms, pengiriman hingga terlihat ≤30.000 ms menjadi gerbang lulus lab; p95 XLSX dilaporkan tanpa ambang baru. Bukti ini khusus runner sintetis dan bukan pengganti endurance 24 jam atau keputusan penerimaan fisik.

### Penerimaan keamanan restore Compose v20 (lab, 28 Desember 2026)

Sumber, restart dan salinan restore harus menunjukkan binding aktual gateway hanya ke loopback lab serta tidak ada publikasi port database/server. Dengan CA arsip sebagai trust anchor tunggal dan verifikasi identitas aktif, dashboard HTTPS menerima admin fixture dan menolak tanpa token, token invalid dan token agen (401). Trust store kosong harus menolak koneksi sebelum HTTP; sampel baseline dan digest tetap utuh tanpa resend. Jangan mencatat credential, jangan menonaktifkan validasi TLS. Catat waktu verifikasi keamanan HTTPS secara terpisah dari pembacaan HTTP internal. Batas bukti: gateway dan volume Compose pada runner disposable, bukan kebijakan firewall VM, akses jaringan nyata atau persetujuan operator.

### Penerimaan browser Services skala v19 (28 Desember 2026)

Selain All Hosts, ukur paginasi dan filter Services sebagai Viewer pada 10.000 host/200.000 layanan aktif campuran. Pastikan urutan prioritas, jumlah hasil, host, layanan, nilai, site, tombol paginasi dan tidak muncul pilihan aksi massal. Ukur API daftar ≤1.500 ms, filter ≤1.000 ms dan render ≤1.000 ms (p95), interaksi dilaporkan terpisah. Pengamatan API harus overlap dengan laporan HTTP 204 pada site sintetis yang tidak mengubah inventaris yang dibaca; audit jumlah dan nilai histori per penulis wajib lulus. Fase host dan layanan dilaporkan terpisah, bukan gabungan sebagai endurance atau bukti jaringan fisik.

Gerbang kinerja harus tetap menolak pelampauan p95; CI 0413ee3 menemukan pencarian persis 1.054,583 ms pada profil 200.000 layanan. Optimasi dashboard melakukan agregasi site/host/state bersama tanpa materialisasi seluruh inventaris dan mempertahankan ringkasan site independen dari status/teks pencarian, snapshot satu statement, serta hasil dan urutan lama. Validasi ulang seluruh gerbang CI, termasuk ringkasan saat filter pada UI. Tidak memperlakukan hasil satu runner sebagai kapasitas produksi.

### Penerimaan browser NOC skala v19 (28 Desember 2026)

Pada fixture 10.000 host/200.000 layanan, kartu NOC Viewer harus konsisten dengan prioritas host, fokus layanan sesuai pencarian/status, hitungan per host dan ringkasan site yang independen dari filter. Sertakan paginasi, pencarian nama layanan, host persis ringan/padat dan ACK tanpa hasil. Semua pengamatan API harus overlap dengan ingest 204 pada site sintetis independen, dan histori setiap penulis diaudit. Ambang p95 daftar/filter API 1.500/1.000 ms, render 1.000 ms; waktu interaksi dilaporkan. Tidak menggantikan validasi hardware nyata, jaringan mesin fisik, penerimaan operator atau endurance v9.

CI 9d40249 gagal karena penulis mencapai batas keselamatan saat NOC. Optimasi pemilihan fokus harus menghitung kecocokan semua host dan memilih layanan dengan urutan prioritas/ACK/nama hanya untuk kartu pada halaman; status hardware dihitung dari subset layanan yang sah termasuk histori ketika stale. Pertahankan hasil dalam satu snapshot dan seluruh ambang, serta laporkan kegagalan probe sebelum kegagalan cleanup.

### Penerimaan sesi lokal restore Compose v20 (28 Desember 2026)

Buat akun lokal dan dua sesi asli melalui HTTPS loopback tervalidasi CA arsip. Cabut satu sebelum backup; restart dan restore harus mempertahankan sesi aktif dan menolak sesi yang telah dicabut. Pada salinan, password salah ditolak, logout sesi arsip dan sesi login baru harus menghasilkan 401 pada penggunaan ulang serta tidak menyisakan sesi aktif. Setelah salinan berhenti, sumber wajib tetap menerima sesi semula, menolak sesi tercabut dan mempertahankan digest tabel kredensial lokal/sesi serta histori sampel. Ukur waktu monotonic hingga pencabutan salinan, tanpa mencatat kredensial atau mengakses jaringan luar. Bukti fixture ini tidak mengizinkan penggunaan salinan di produksi; pencabutan dan rotasi kredensial operasional, VM Ubuntu/OMV serta penerimaan operator tetap diperlukan.

### Penerimaan workbook konkurensi v19 (28 Desember 2026)

Pada empat profil singkat hingga 10.000 host/200.000 layanan, ekspor gabungan per gelombang harus meliputi host yang sedang ditulis, tanpa mengabaikan batas 500 layanan. Profil campuran mencapai tepat 500 layanan (lima host ringan/15 padat), permintaan 510 ditolak 413. Validasi setiap identitas status serta SLA host/layanan, metadata cakupan, nilai/state/unit dan konsistensi aritmetika durasi 24 jam, cakupan serta ketersediaan kosong saat penyebut nol. Nilai CPU pada host dalam gelombang boleh sebelum/sesudah commit; host di luar gelombang harus sesuai tahap. Semua jendela unduhan wajib overlap dengan ingest terakui HTTP 204. Catat p95/p99/maksimum XLSX terpisah dari parsing lokal, pertahankan seluruh gerbang latensi yang telah disepakati. Hasil lab tidak membuktikan visual Excel, paritas reference, endurance atau ekspor seluruh inventaris dalam satu file.

### Penerimaan antrean dan sequence restore Compose v20 (28 Desember 2026)

Backup lab harus mencakup antrean kontak/webhook dengan pekerjaan overdue, delivered dan gagal terminal, termasuk attempts, due, response dan revisi Cardbook. Keduanya tidak boleh mengirim, termasuk pekerjaan yang sudah jatuh tempo: buktikan konfigurasi kanal nonaktif dan tidak ada URL tujuan pada container. Cocokkan digest kanonis sebelum/sesudah restart, restore dan tulis salinan. Bandingkan last_value/is_called seluruh sequence publik termasuk gap akibat alokasi ID; jangan mengganti dengan max(id). Setelah pembacaan tanpa resend serta pencabutan sesi lulus, satu laporan baru via HTTPS pada salinan harus 204 dan menghasilkan tiga sampel; ID baru harus melampaui high-water backup, antrean/histori lama tetap. Nyalakan kembali sumber setelah salinan dihentikan dan buktikan laporan baru tidak ada pada sumber, serta digest/sequence sumber identik. Catat waktu audit tulis salinan terpisah. Tidak menggantikan pemulihan VM, pengiriman aktif, RTO/RPO fisik atau persetujuan operator.

### Penerimaan kehilangan ACK transport v19 (28 Desember 2026)

Gunakan relay HTTP loopback sintetis pada database terpisah: putuskan 500 dari 1.000 laporan sebelum server dan buang 500 respons setelah server menyatakan HTTP 204. Seluruh klien harus mengalami putus koneksi tanpa respons; status HTTP gagal tidak boleh dianggap sebagai kehilangan ACK. Setelah transport pulih, kirim laporan terbaru semua host, lalu ulangi replay laporan lama dua kali. Validasi identitas host/layanan, timestamp, nilai, jumlah 6.000 sampel unik, digest histori committed, state/ACK aktif dan hitungan kejadian serta antrean yang tidak berubah oleh replay. Tidak menggantikan uji spool agen asli, koneksi fisik, endurance atau VM. Hanya loopback, tidak ada pengiriman eksternal.

### Penerimaan backup dan restore inventaris skala v20 (28 Desember 2026)

Pada Compose disposable, seed SQL 10.000 host, 100.000 layanan dan 300.000 sampel (tiga timestamp per layanan) dengan state, nilai, unit dan ACK yang ditetapkan. Oracle independen wajib memeriksa identitas, nilai, flag, timestamp, kardinalitas dan digest baris lengkap termasuk ID sebelum backup dan setelah restart, restore, tulis HTTPS di salinan, serta kembali ke sumber. Melalui HTTPS tervalidasi CA arsip, periksa total inventaris dan seluruh nilai layanan host batas sebelum/sesudah restore. Laporkan durasi dan ukuran pg_dump; ukur pemulihan DB hingga verifikasi, bukan hanya startup, dan pertahankan seluruh gerbang keamanan, checksum, sequence serta antrean tanpa pengiriman. Fixture ini menguji volume data, bukan ingest atau endurance; pemulihan Ubuntu/OMV VM dan penerimaan operator tetap merupakan gerbang berbeda.

### Konsolidasi agregat dan diagnostik NOC v19 (28 Desember 2026)

Ringkasan NOC harus tetap independen dari pencarian/filter dan menggunakan satu snapshot; agregat per host dan per state dapat berbagi GROUPING SETS agar tidak membaca inventaris berulang. Pertahankan distribusi state termasuk nilai legacy, stale, tier, jumlah CRIT/WARN/UNKNOWN, matching ACK/PROBLEM, urutan fokus dan hardware. Log waktu setiap kasus sintetis NOC (filter, status, halaman) sebelum mengevaluasi ambang p95 1.500/1.000 ms. Jangan mengurangi overlap atau melonggarkan ambang karena variasi runner; simpan bukti pengujian gagal dan lulus.

### Ringkasan dashboard pada profil padat v19 (28 Desember 2026)

Jika pencarian persis melebihi batas p95 1.000 ms, kurangi biaya ringkasan tanpa mengecualikan state atau mengubah substring pencarian. Agregasi check aktif per site/host/state sebelum join host enabled; hitung total layanan dari jumlah grup dan status host dari last_seen grup, host pending dari enabled tanpa layanan aktif. Pastikan site kosong, host disabled/orphan, nama sama lintas site dan state legacy tidak mengubah kontrak hasil. Uji ulang semua profil, layar NOC/Services/All Hosts, keamanan, backup dan audit; kegagalan sebelumnya tetap dicatat.

### Peak RSS observasi v9/v19 (28 Desember 2026)

Pembacaan procfs sendiri dapat berfluktuasi. Simpan VmHWM dan VmRSS asli per putaran dengan marker observed-peak-v1; peak yang dilaporkan harus persis maksimum kumulatif kedua observasi dari proses yang identitasnya terkunci. Verifier menghitung ulang, menolak peak palsu/kekurangan raw, mencatat frekuensi penurunan raw HWM. Bukti lama tetap tunduk pada validasi lama; jangan mengubah log. Peak ini bukan RAM fisik. Tidak mengubah jumlah putaran, identitas binary, CPU, timing, storage, sampel atau persyaratan endurance.

### Pemulihan kebijakan TOTP aktif v20 (28 Desember 2026)

Uji pemulihan Compose harus mencakup faktor TOTP yang telah aktif pada lab sintetis, sementara Google tetap OFF. Enroll dan konfirmasi via HTTPS terverifikasi, arsipkan storage key bersama data/kebijakan, dan buktikan salinan menerima kode TOTP baru tetapi menolak kode replay, recovery code yang sudah digunakan, login password saja dan token statis. Recovery code baru wajib sekali pakai; sesi salinan dapat dicabut, sesi dan faktor sumber tidak berubah. Bandingkan digest kebijakan/faktor/kode/sesi dan last_step tanpa mempublikasikan rahasia. Pertahankan pemulihan fleet 10.000 host serta seluruh gerbang sebelumnya; bukan pengganti uji VM/operator, provider Google nyata maupun endurance 24 jam.

### Gangguan kunci TOTP pada salinan pemulihan v20 (28 Desember 2026)

Pada lab disposable, uji salah kunci storage TOTP yang secara format valid tanpa mengubah arsip/sumber, dan buktikan login TOTP gagal tertutup (503) serta password saja/token statis tidak dapat melewati kebijakan aktif. Recovery code yang belum digunakan merupakan faktor kedua independen yang sah, wajib disertai password, sekali pakai, tunduk rate limit dan tetap tercatat setelah restart. Pulihkan kunci asli, pastikan faktor/kebijakan/sesi tidak berubah tanpa aksi sah, TOTP kembali berfungsi serta replay tetap ditolak. Ukur interval injeksi tersendiri, uji kembali fleet, HTTPS, antrean, audit dan isolasi sumber; jangan mengklaim kesiapan instalasi VM atau kelulusan 24 jam dari uji ini.

### Kegagalan penyimpanan serentak v19 (28 Desember 2026)

Uji storage terisolasi SQLSTATE 53100 berskala 1.000 laporan dengan 500 host lama dan 500 host belum terdaftar, delapan client loopback. Wajib menolak semua laporan dengan HTTP 503 tanpa mutasi parsial termasuk penemuan host, check, sampel, event dan antrean; dashboard committed tetap tersedia. Setelah fault dihentikan, 1.000 laporan baru dan dua replay atas gelombang tertolak harus menghasilkan 7.500 sampel unik termasuk baseline, dengan nilai dan timestamp benar serta histori committed, status aktif dan ACK tetap terjaga. Catat durasi dan p95 tanpa mengubah gerbang kapasitas. Trigger SQL hanya simulasi kegagalan penyimpanan, tidak mengisi disk fisik dan tidak membuktikan spool agen, pemulihan VM atau endurance kontinu.

### Kesiapan fixture worker v19 (28 Desember 2026)

Setup worker lab harus memeriksa kepemilikan cluster, kesiapan migrasi schema, API dan listener pull sebelum fixture ditulis, dengan port loopback sementara. Registrasi, polling dan failover memakai batas waktu serta pemeriksaan jumlah sampel/hasil aktual, bukan tidur tetap; duplikasi dan kegagalan tetap gagal. CI yang berhenti sebelum benchmark tidak boleh diklaim sebagai kelulusan storage atau kapasitas.

### Audit schema dan izin pemulihan v20 (28 Desember 2026)

Cadangan basis data lab harus menyertakan fingerprint pg_dump schema-only lengkap dengan definisi tabel, constraint, indeks, trigger, fungsi, owner dan ACL dalam lingkup database. Normalisasi hanya pasangan nonce pg_dump yang valid; tolak output terpotong, hash harus identik sebelum/sesudah restart, restore, tulis salinan dan sumber akhir. Deteksi perubahan indeks sintetis pada salinan disposable kemudian kembalikan schema asli, catat waktu probe tanpa membocorkan isi dump. Fingerprint database tidak membuktikan pemulihan role/password global PostgreSQL, hak akun OS, VM Ubuntu/OMV, penerimaan operator atau endurance 24 jam.

### Profil storage 10.000 host v19 (28 Desember 2026)

Selain profil 1.000, jalankan storage 10.000 laporan pada cluster loopback terpisah dengan 5.000 host lama/5.000 host baru dan delapan client. Wajib menolak seluruh 10.000 laporan saat SQLSTATE 53100, dashboard committed tetap tersedia, kemudian menerima 10.000 laporan terbaru dan dua replay per host; tepat 75.000 sampel unik dari baseline serta dua gelombang berikutnya. Cek hash seluruh baris host, checks, events, notifications, kedua antrean dan histori committed, serta nilai/timestamp/ACK. Catat SHA executable hidup, ukuran DB dan p95; tidak menurunkan gerbang, tidak menafsirkan SQL fault sebagai disk fisik penuh atau uji kontinu 24 jam.

## Gangguan transport loopback 10.000 host v19 · 28 Desember 2026

[CI 696daf4](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52290641427) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52290641427/job/161713074379) storage 10.000 HTTP 503, 10.000 recovery dan 20.000 replay HTTP 204, 75.000 sampel unik, hash baris penuh stabil, p95 recovery 4,837 ms, recovery/replay/audit 14,226 detik; exact_search p95 670,672 ms pada 200.000 layanan, lima gerbang kapasitas lulus. Smoke binary_checked=true, endurance_24h=false. Restore Compose schema dan sumber utuh, 71,555 detik hingga tulis/audit termasuk injeksi.

Pertahankan profil transport 1.000 host dan tambahkan profil 10.000 pada cluster loopback independen. Relay memutus 5.000 laporan sebelum forward dan membuang 5.000 balasan upstream HTTP 204; seluruh client mengalami ACK hilang. Setelah fault dilepas, terima 10.000 laporan terkini dan dua replay setiap laporan lama. Wajib tepat 60.000 sampel unik, nilai/timestamp sesuai oracle, hash histori committed dan gelombang terkini serta seluruh baris host, check, event, notifikasi dan antrean tetap stabil selama replay. ACK operator terjaga; SHA binary proses hidup, durasi dan ukuran database dicatat. Sintaks dan stub loopback batas host 9999 lulus lokal; integrasi menunggu CI. Bukan gangguan jaringan fisik, spool agen nyata, VM/operator, paritas atau endurance kontinu.

## Rollback image baseline dengan histori 10.000 host v20 · 28 Desember 2026

[CI fbaebd0](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52293103877) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52293103877/job/161721218888) transport 10.000 ACK hilang, 5.000 sebelum forward dan 5.000 upstream 204; recovery 10.000, replay 20.000 dan 60.000 sampel unik. Digest histori, baris aktif dan antrean utuh; 7,247 detik fault, 32,061 detik recovery/replay/audit. Storage 10.000 lulus kembali, 75.000 sampel unik. Exact_search p95 586,539 ms pada 200.000 layanan; smoke binary_checked=true, endurance_24h=false. [Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52293103877/job/161721218876) restore volume fixture dengan schema dan sumber utuh; 79,896 detik hingga tulis termasuk injeksi TOTP.

Perluas rollback baseline terpin a302e34 dengan fixture SQL pada schema baseline yang server-nya dihentikan: 10.000 host, 100.000 layanan, 300.000 sampel dengan identitas, nilai, timestamp, status, unit dan ACK deterministik. Validasi oracle seluruh host/check/sample dan hash SHA-256 baris histori asli sebelum migrasi, setelah migrasi kandidat, saat restore volume pra-upgrade, sebelum/sesudah write dengan image baseline dan pada sumber akhir. Pertahankan uji HTTP existing/new, isolasi salinan, serta checksum semua tabel dan arsip. Sintaks dan oracle 300.000 kunci unik lulus lokal, integrasi Compose menunggu CI. Ini bukan benchmark ingest, rollback VM Ubuntu/OMV fisik, endurance 24 jam, penerimaan operator atau paritas.

## Antrean native agent saat ACK replay hilang v19 · 28 Desember 2026

[CI 8f6aafb](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52295812249) lulus lima workflow. [Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52295812249/job/161730212938) rollback image baseline dengan 10.000 host/100.000 layanan/300.000 sampel, oracle/digest utuh, sumber kandidat tidak berubah; basis data 10,665 detik, baca 17,699 detik, tulis 20,771 detik. Restore volume kandidat 63,426 detik termasuk injeksi TOTP 31,009 detik. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52295812249/job/161730213022) 10.000 host pada transport/storage lulus kembali, exact_search p95 652,559 ms pada 200.000 layanan, smoke binary_checked=true dan endurance_24h=false.

Pertahankan uji native agent satu host, tambah 100 identitas sintetis melalui executable native HWMonitoring asli (protokol 1), sepuluh client paralel dan direktori spool terpisah per host. Dua putaran koneksi ditolak harus menyimpan 200 berkas tanpa sampel/host di DB. Relay loopback meneruskan laporan baru dan replay, sengaja membuang ACK HTTP 204 replay pertama untuk 50 host; kedua berkas pada host tersebut tetap utuh sampai proses berikutnya. Setelah restart, seluruh spool kosong; 150 laporan terkini dan 200 histori unik menghasilkan tepat 1.050 sampel (450 memiliki state). Ulang kirim seluruh 200 laporan lama dan verifikasi nilai, stempel waktu, digest histori serta baris aktif/antrean tidak berubah. Catat SHA executable agent sebelum/sesudah, identitas executable tiap proses, SHA binary server dan durasi. Sintaks dan oracle jumlah/kunci lulus lokal, integrasi menunggu Actions. Ini 100 identitas native pada satu runner, bukan 10.000 proses agen fisik, cmkagent produksi, gangguan jaringan fisik, endurance atau paritas.

## Diagnostik oracle pecahan metrik native v19 · 28 Desember 2026

[CI b870b0e](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52299423719) empat dari lima workflow lulus. [isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52299423719/job/161742295676) gagal setelah dua putaran spool, 50 ACK replay hilang, pemulihan semua berkas dan verifikasi jalur/kunci 1.050 sampel, pada perbandingan SQL nilai, timestamp, identitas dan state. Penyebab spesifik belum terbukti. Oracle berikut mem-parsing literal pecahan langsung sebagai float8, bukan melalui tipe numeric, serta mencatat jumlah per kategori mismatch dan delta absolut maksimum tanpa isi laporan atau token. Tetap wajib nol mismatch, tanpa toleransi tambahan. Sintaks lokal lulus, CI ulang diperlukan.

## Presisi round-trip JSON native v19 · 28 Desember 2026

[CI a6e16ae](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52301602932) empat workflow lulus, [isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52301602932/job/161749608914) mencatat mismatch missing=0, unexpected=0, value=5, timestamp=0, state=0; delta maksimum 2,220446049250313e-16 pada metrik pecahan agent. Perbaikan kandidat mengaktifkan fitur `float_roundtrip` pada serde_json yang tersedia sejak 1.0.54 ([rujukan maintainer](https://github.com/serde-rs/json/issues/536)). Uji unit wire Report v1 -> Snapshot memeriksa bit f64 persis untuk pecahan deterministik, tanpa perubahan protokol/wire, paket tetap 0.3.0. Oracle native 100 host tetap membandingkan nilai dengan nol mismatch; tidak ada penurunan sasaran kapasitas atau toleransi baru. Manifest terverifikasi lokal, build Rust/benchmark/mTLS/OIDC/TOTP menunggu Actions. Jangan menganggap regresi selesai sampai CI hijau.

## Inventaris discovery native v19 · 28 Desember 2026

[CI 7506110](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52303719265) lima dari enam workflow lulus, termasuk registrasi binary cmkagent asli, OIDC, Windows, Android dan push Rust. [Unit dan Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52303719265/job/161756688794) uji pecahan bit-exact lulus, rollback 10.000 host hingga tulis 20,178 detik. [isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52303719265/job/161756688576) telah melewati oracle 1.050 sampel/rincian nilai persis dan 300 layanan aktif, kemudian gagal pada asumsi total checks=300. Native Linux juga mengirim discovery CPU.iowait dan Swap apabila ada, sehingga jumlah semua checks tidak sama dengan layanan aktif. Oracle diperbaiki dengan set identitas layanan pending yang diperoleh dari laporan fresh aktual, validasi nama yang diperbolehkan serta decision=new, full join tanpa identitas tambahan/hilang dan tidak ada sampel pending. Tetap wajib 300 aktif, 1.050 sampel unik dan state/digest stabil. Sintaks lulus; CI ulang diperlukan.

## ENOSPC filesystem lab v19 · 28 Desember 2026

[CI ecb756a](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52305741991) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52305741991/job/161763517449) native 100 host/350 proses, 200 spool, 50 ACK replay hilang, 1.050 sampel unik dan 300 aktif/200 pending, tanpa sampel pending, nilai bit-exact dan digest utuh. Agent SHA 43169f9faad64292acea1150a748228235ec235de5fca370449356948aea4066; server SHA 3f45b29d02f118132e2458e1d7f0fa5a90a92315165709f31fdb068312a6c998. Storage/transport 10.000 host lulus, exact_search p95 944,418 ms pada 200.000 layanan. [Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52305741991/job/161763517396) rollback baseline fixture hingga tulis 31,193 detik, sumber utuh. Smoke binary_checked=true, endurance_24h=false.

Tambah uji ENOSPC kernel yang hanya boleh berjalan pada runner GitHub-hosted disposable. Mount tmpfs privat 64 MiB, validasi target/mount/ukuran, tempatkan hanya tabel samples PostgreSQL di tablespace tersebut; WAL dan data lain di luar mount. Alokasikan blok bebas pada filesystem terbatas dan konfirmasi ENOSPC OS; lakukan penulisan berbatas sampai PostgreSQL benar-benar mengeluarkan SQLSTATE 53100 dan server HTTP 503 bagi host lama serta baru (log diperiksa tanpa mencetak isi). Data sebelumnya, baris aktif/antrean dan dashboard harus tetap utuh di saat fault; lepaskan filler dan verifikasi dua ingest serta dua replay masing-masing, timestamp/nilai, deduplikasi, SHA executable hidup dan hash histori committed. Cleanup cluster dan mount wajib. Sintaks, guard non-runner, stub loopback dan parser digest lulus lokal; integrasi menunggu CI. Ini ENOSPC filesystem virtual khusus lab, bukan disk fisik atau kegagalan WAL, bukan endurance/VM/operator/paritas. Profil 1.000 dan 10.000 host dengan SQLSTATE sintetis tetap dipertahankan.

## Publikasi atomik inventaris fixture skala v19 · 28 Desember 2026

[CI 9f7fd95](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52309815500) empat dari lima workflow lulus. [Isolated benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52309815500/job/161777294807) **ENOSPC kernel lulus**: tmpfs 67.108.864 byte, filler 67.092.480 byte, dua SQLSTATE 53100 asli, masing-masing 503 pada host lama/baru, 34 report diterima sebelum ekstensi tabel membutuhkan ruang baru, rollback atomik dan dashboard baca tetap tersedia; dua recovery/empat replay HTTP 204, 117 sampel unik dan histori utuh, fault 1,117 detik/recovery 0,156 detik. Native spool 100 host lulus, lima gerbang kapasitas lulus; exact_search p95 566,529 ms pada 200.000 layanan. Bukan disk fisik penuh, WAL, endurance atau VM.

[Isolated audit scale](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52309815500/job/161777294871) gagal pada UPDATE checks setelah 21,6 juta observasi SQL fixture di-seed, karena deadlock PostgreSQL. Fixture lama menerbitkan host enabled sebelum menyegarkan check yang sudah berumur lebih dari 180 detik; worker stale dapat mengunci check di celah tersebut. Perbarui seen sebelum memasukkan host enabled dalam transaksi yang sama, tolak inventaris yang sudah terbit, cek jumlah host enabled dan freshness/state awal, lalu ANALYZE setelah commit. Tidak menonaktifkan worker, menambah retry, atau melonggarkan ambang kapasitas/endurance; sintaks dan mock urutan transaksi serta penolakan publikasi awal lulus, CI ulang diperlukan.

## Pemulihan transaksi restore yang gagal di post-data v20 · 28 Desember 2026

[CI 2cb0126](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52312111197) lulus lima workflow. [Audit skala](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52312111197/job/161785033941) deadlock publikasi fixture telah diperbaiki; audit 21.600.000 observasi SQL 1,639 detik, kehilangan/duplikasi seimbang ditolak; bukan endurance. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52312111197/job/161785034609) ENOSPC kernel 64 MiB menghasilkan dua SQLSTATE asli dan 503 pada host lama/baru; 117 sampel unik, dashboard dapat dibaca, histori utuh, recovery 0,186 detik. Exact_search p95 630,880 ms di 200.000 layanan; smoke binary_checked=true, endurance_24h=false. [Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52312111197/job/161785034480) restore kandidat 74,106 detik, rollback 10.000 host/300.000 sampel 25,733 detik hingga tulis.

Tambahkan pengujian arsip utuh yang sengaja gagal saat post-data restore, dalam database probe terpisah pada container salinan disposable. Buat tabel sentinel dan indeks bernama samples_recent (konflik dengan indeks arsip). Pg_restore --single-transaction --exit-on-error --verbose harus benar-benar memproses tabel samples sebelum konflik DDL; parser log privat menolak kegagalan lain atau urutan salah. Audit katalog publik dan sentinel identik sebelum/sesudah, tabel restore tidak tersisa, hapus database gagal dan pastikan target rustmon asli pada salinan tetap kosong. Validasi checksum arsip, lanjutkan restore normal beserta audit skema, 300.000 sampel, HTTPS, sesi/TOTP, antrean dan sumber. Catat waktu probe abort terpisah dari waktu pemulihan normal; tidak mengklaim state sequence/OID global bisa digunakan kembali. Sintaks dan fixture parser log lulus; CI menunggu. Ini pemulihan container sintetis, bukan VM fisik, operator, paritas atau endurance.

### Perbaikan verifikasi executable agen v19 · 28 Desember 2026

[CI e93f5eb](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52315214113) memperlihatkan probe v20 lulus: [restore Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52315214113/job/161795602806) konflik post-data 2,221 detik, katalog dan sentinel rollback, database gagal dibuang; pemulihan 64,659 detik sampai tulis (31,523 detik di luar probe abort dan salah kunci TOTP). Empat dari lima workflow lulus; [benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52315214113/job/161795602709) gagal pada pemeriksaan /proc/PID/exe dari agen berumur pendek, sebelum audit 100 host. Pemeriksaan tersebut berlomba dengan umur/eksekusi proses; bukan bukti gagal pengiriman.

Gunakan file ELF terbuka yang sama untuk seluruh 350 proses agen native melalui executable=/proc/self/fd/N dan pass_fds; verifikasi SHA-256 descriptor sebelum dan sesudah serta file path sesudah. Tetap wajib kode keluar, spool, ACK hilang, replay, audit sampel dan inventori yang sama. Uji lokal sintaks dan 350 eksekusi paralel binary /bin/true melalui descriptor lulus; bukan uji agen asli. CI kandidat baru diperlukan. Tidak mengubah paket, protokol, produksi, atau status endurance.

## Konsistensi backup online v20 · 28 Desember 2026

[CI 6016723](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52317461340) lulus lima workflow, termasuk [benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52317461340/job/161803324849): 350 proses native ELF terpin, 100 host, 1.050 sampel unik, 50 ACK hilang dan spool pulih; ENOSPC kernel tmpfs 64 MiB lulus, 117 sampel unik dan rollback atomik; storage sintetis 10.000 host pulih dengan 75.000 sampel. [Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52317461340/job/161803325423) konflik post-data rollback, probe 3,244 detik, total pemulihan 80,516 detik hingga tulis (44,921 detik di luar salah kunci dan probe). Smoke binary_checked=true, endurance_24h=false.

Perluas uji cold backup dengan pg_dump online terhadap cluster loopback baru. Seed 500 host / 1.500 sampel lewat HTTP server Rust; ekspor snapshot REPEATABLE READ, oracle SHA-256 seluruh tabel publik dari koneksi yang mengimpor snapshot. Tahan pg_dump pada lock tabel dashboard_layouts yang tidak dipakai ingest, konfirmasi sesi pg_dump benar-benar menunggu di pg_locks, kirim 1.000 laporan HTTP 204 (500 host lama dan 500 baru) saat dump berjalan. Setelah pelepasan lock, pulihkan arsip ke database disposable terpisah; wajib identik dengan oracle cutoff (500 host / 1.500 sampel, nol sampel pasca-cutoff), sumber 1.000 host / 4.500 sampel, checksum arsip, ID baru aman saat salinan menerima laporan lama/baru, sumber tetap identik, executable server SHA tetap. Sequence PostgreSQL tidak MVCC: jangan klaim counter identik dengan snapshot; uji keamanan ID secara terpisah. Sintaks dan oracle lokal lulus; integrasi menunggu CI. Bukan backup filesystem live, VM fisik, operator, paritas, atau endurance.

## Aktivasi antrean hanya loopback setelah restore v20 · 28 Desember 2026

[CI cc59de7](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52320670701) lulus lima workflow. [Benchmark online MVCC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52320670701/job/161814344099): 1.000 laporan HTTP 204 saat pg_dump terbukti menunggu lock, sumber 1.000 host/4.500 sampel, hasil restore 500 host/1.500 sampel tepat pada cutoff; semua digest tabel publik cocok, nol sampel pasca-cutoff di salinan, ID baru aman, sumber utuh. Backup 0,925 detik; restore sampai tulis 0,642 detik. SHA binary sama, bukan VM atau endurance.

Uji tambahan pada cluster disposable: 12 antrean kontak dan 4 webhook sintetis, masing-masing kelompok CRIT tertunda, WARN sudah terkirim, OK gagal terminal dan UNKNOWN dengan due masa depan. Backup saat sumber tanpa URL pengiriman; restore ke database terpisah dan cocokkan hash semua baris antrean. Start salinan tanpa kanal dan pastikan tidak ada panggilan dan antrean tak berubah. Aktifkan hanya simulator HTTP/SMTP yang baru dibuka di 127.0.0.1; tepat empat item pending harus sukses (email, WhatsApp, Telegram dan webhook), attempts sebelumnya dipertahankan, key idempotensi HTTP serta isi pesan dan alamat fiktif cocok. Hash 12 baris non-pending identik, restart salinan tanpa resend, sumber tetap tanpa kanal dengan hash utuh. Semua tujuan fiktif, tidak ada pengiriman eksternal. Sintaks dan oracle kardinalitas lokal lulus; integrasi menunggu CI. Tidak mengklaim exactly-once pada provider nyata, kehilangan ACK atau crash setelah provider menerima, paritas, VM atau endurance.

## Backup online 10.000 host dengan oracle per sampel v19–v20 · 28 Desember 2026

[CI a1dd552](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52323887337) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52323887337/job/161825244473): 16 antrean terpulihkan, nol panggilan ketika dinonaktifkan, empat pending sukses pada aktivasi simulator lokal, 12 baris non-pending persis sama, restart tanpa resend, sumber tetap disabled/utuh; 5,285 detik. Backup online 1.000 host lulus kembali (0,934 detik backup; 0,702 detik sampai tulis). Tidak ada pengiriman eksternal, bukan provider exactly-once, VM atau endurance.

Pertahankan profil backup online 1.000 host dan tambah profil 10.000 host (5.000 host cutoff, 15.000 sampel; 10.000 laporan HTTP ketika pg_dump terbukti menunggu lock, sumber 10.000 host/45.000 sampel). Seluruh data melalui ingest Rust, bukan seed SQL. Selain checksum seluruh tabel snapshot, full join oracle independen per host/layanan/sample_ms/value/ts/state non-null tanpa mismatch atau duplikasi di sumber dan salinan. Verifikasi satu laporan host lama dan satu host baru pada salinan, sequence ID aman, arsip dan sumber utuh; ukur waktu backup dan restore secara terpisah. Sintaks dan kardinalitas kedua profil lulus lokal, integrasi menunggu CI. Ini profil singkat tiga layanan per host, bukan backup VM, kapasitas 100.000–200.000 layanan, kesinambungan 24 jam atau paritas.

## Pemulihan titik waktu PostgreSQL melalui arsip WAL v20 · 28 Desember 2026

[CI f9ca432](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52326322924) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52326322924/job/161833686094) online backup overlap 10.000 laporan HTTP 204, sumber 10.000 host/45.000 sampel, cutoff 5.000 host/15.000 sampel, oracle persis dan digest tabel publik cocok, nol pasca-cutoff di salinan, ID baru aman; 6,394 detik backup, 2,723 detik restore sampai tulis. Profil 1.000 host dan aktivasi empat antrean simulator lokal lulus ulang tanpa resend atau pengiriman eksternal.

Tambah uji PostgreSQL PITR hanya pada runner GitHub-hosted disposable. Cluster sumber dan salinan loopback terpisah, password acak, arsip WAL ke direktori sementara melalui copy sementara dan rename atomik. Terima 100 host/300 sampel, ambil pg_basebackup dan verifikasi manifest menggunakan pg_verifybackup. Setelah backup terima 500 laporan (cutoff 500 host/1.800 sampel), catat restore point bernama dan pastikan segmen target tidak ada pada base backup. Terima 1.000 laporan pasca-cutoff (sumber 1.000 host/4.800 sampel), arsipkan dua segmen berbeda dan hash keduanya. Recovery salinan wajib membaca WAL target dari arsip, berhenti di restore point, promosi timeline baru, LSN di antara cutoff dan marker pasca-cutoff dengan archive_mode off. Audit seluruh tabel dan oracle persis cutoff; 3.000 sampel pasca-cutoff sengaja tidak ikut, uji tulis host lama/baru serta ID aman, hash arsip dan sumber tetap. Helper oracle dipindah tanpa perubahan semantik AST; sintaks dan kardinalitas lokal lulus, integrasi menunggu CI. Bukan pemulihan VM, listrik/disk fisik, RPO/RTO produksi, operator, paritas atau endurance.

## Penolakan base backup rusak dan WAL target hilang v20 · 28 Desember 2026

[CI 0b1c2ae](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52331466385) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52331466385/job/161851393152) PITR membaca arsip WAL cutoff 16 MiB yang tidak ada pada base backup, promosi timeline baru, cutoff 500 host/1.800 sampel, sumber 1.000 host/4.800 sampel; 3.000 pasca-cutoff tidak ikut, seluruh digest tabel dan oracle cocok, salinan dapat menulis, sumber utuh. Basebackup 0,451 detik, recovery baca 0,704 detik, tulis 1,066 detik. Backup online 10.000 host juga lulus ulang.

Perluas negative probe: salin base backup utuh ke direktori disposable, ubah satu byte halaman relasi samples tanpa mengubah ukuran dan pastikan pg_verifybackup benar-benar menolak checksum relasi tersebut. Salin base backup kedua dan arsip kecuali segmen cutoff; segmen setelah cutoff tetap tersedia dan hash sama. Recovery target bernama harus gagal dengan bukti segmen tidak ditemukan dan target belum tercapai; hot_standby off, tanpa promosi, tanpa listener, direktori gagal dibuang. Arsip dan base backup asli tetap utuh; jalankan PITR normal kemudian audit cutoff, tulis salinan dan sumber utuh. Ukur setiap probe terpisah. Sintaks dan fixture isolasi perubahan byte/segmen lulus lokal; CI menunggu. Tidak menggunakan produksi, tidak mengklaim pemulihan jika target tidak tercapai, bukan disk/VM fisik atau endurance.

## Backup online inventaris 200.000 layanan v19–v20 · 28 Desember 2026

[CI b75a171](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52334447496) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52334447496/job/161861564292): base backup rusak satu byte/ukuran tetap benar-benar ditolak pg_verifybackup (0,124 detik); WAL cutoff hilang meski WAL setelahnya tersedia ditolak tanpa promosi/listener (0,303 detik); arsip utuh kemudian menghasilkan timeline baru, oracle cutoff 1.800 vs sumber 4.800 sampel, recovery baca 0,341 detik/tulis 0,770 detik dan sumber utuh.

Pertahankan profil backup online 1.000/10.000 host tiga layanan, tambah profil padat 5.000 × 10 + 5.000 × 30 = 200.000 layanan. Discovery melalui 10.000 HTTP report, fixture hanya mengaktifkan 170.000 check pending via SQL (bukan seed sampel); layanan pending wajib tanpa sampel. Gelombang penuh sebelum cutoff menghasilkan 230.000 sampel; 10.000 laporan overlap pg_dump menambah 200.000 sampel, sumber 430.000. Audit full join seluruh identitas, nilai, timestamp, state non-null, checksum seluruh tabel snapshot, zero pasca-cutoff, tulis salinan pada host lama 10 layanan dan baru tiga layanan (230.013 sampel), ID aman, sumber/arsip utuh. Oracle lokal dan sintaks lulus; CI diperlukan. Profil pendek tiga core + layanan sintetis tidak membuktikan 24 jam, pemulihan VM, operator atau paritas.

## Koreksi oracle startup negatif PITR v20 · 28 Desember 2026

[CI 41f1002](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52337089851) empat dari lima workflow lulus. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52337089851/job/161870605756) membuktikan profil padat 10.000 host/200.000 layanan: 230.000 sampel cutoff, 430.000 sampel sumber, 10.000 laporan HTTP 204 selama pg_dump menunggu lock, seluruh tabel dan oracle sampel cocok, nol pasca-cutoff di salinan, ID aman, sumber utuh; backup 15,288 detik, restore hingga tulis 16,048 detik. Setelah itu probe WAL hilang gagal pada asumsi kode keluar awal pg_ctl start bukan nol, sebelum bukti akhir startup/recovery diperiksa. Penyebab akhir belum terbukti; CI keseluruhan belum lulus.

Ganti oracle startup negatif saja: satu pg_ctl start -W pada salinan dengan target WAL hilang dan hot_standby off, observasi bounded hingga log fatal target tidak tercapai dan postmaster.pid hilang. Setiap pg_isready harus rejecting/no response, tidak boleh ada log siap menerima koneksi, timeline baru, recovery selesai atau restore point tercapai. Wajib bukti segmen cutoff hilang, kegagalan target spesifik dan no listener setelah exit; timeout atau koneksi diterima adalah gagal. Tidak ada retry, tidak melonggarkan oracle kehilangan data atau kapasitas. Sintaks lokal lulus; CI ulang diperlukan.

## Uji pemulihan arsip retensi 10.000 host v19–v20 · 29 Desember 2026

[CI bd7517f](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52339922671) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52339922671/job/161880344517): backup online 10.000 host/200.000 layanan, 230.000 sampel cutoff vs 430.000 sumber, 10.000 HTTP 204 overlap dump, seluruh hash tabel dan oracle cocok, nol sampel pasca-cutoff di salinan, backup 18,165 detik, restore hingga tulis 19,473 detik. Probe base rusak ditolak (0,110 detik); WAL cutoff hilang ditolak fatal tanpa listener/promosi (0,732 detik). Pemulihan PITR normal menghasilkan timeline baru dan cutoff 1.800 vs sumber 4.800 sampel, baca 0,752 detik/tulis 1,167 detik. Binary SHA-256 benchmark `3f45b29d02f118132e2458e1d7f0fa5a90a92315165709f31fdb068312a6c998`.

Tambah acceptance retensi SQL sintetis 10.000 host/30.000 check aktif: 360.000 observasi historis, target 60.000 mentah, 180.000 baris rollup (270.000 observasi), 30.000 kedaluwarsa. Oracle per identitas, timestamp, resolusi 5 menit/jam/hari, unit, state termasuk UNRATED, jumlah, total, min/max. Backup logis, restore transaksi tunggal, hash seluruh tabel dan arsip, statistik XLSX berbobot 1460 hari pada tiga host terpilih sebelum dan sesudah restore; tambahan 30.000 sampel terlambat hanya di salinan wajib merge tepat, compaction ulang idempoten, sumber tetap. Tidak mengubah fitur v18. Sintaks dan aritmetika fixture diuji lokal; eksekusi PostgreSQL/Rust menunggu CI. Ini bukan uji durasi retensi sebenarnya, VM fisik Ubuntu/OMV, endurance v9, atau bukti paritas Ultimate.

[CI ba567a9](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52343482654) empat dari lima workflow lulus. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52343482654/job/161892542187) meluluskan backup online padat dan PITR positif/negatif ulang, namun berhenti pada INSERT fixture retensi: kolom value/state/unit tidak dikualifikasi ketika CROSS JOIN checks dan VALUES. Koreksi alias sumber fixture saja; tidak mengurangi jumlah data atau oracle. Sintaks Python dan diff lulus lokal; CI ulang diperlukan, retensi restore belum terbukti.

## PITR cutoff penuh 10.000 host v19–v20 · 29 Desember 2026

[CI d2d3353](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52345648247) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52345648247/job/161899929053) membuktikan retensi 10.000 host/30.000 check: 360.000 observasi awal, 30.000 kedaluwarsa, 60.000 raw dan 270.000 observasi rollup pada 180.000 baris. Hash seluruh tabel cocok; oracle tier/unit/state/statistik XLSX 1460 hari tepat; tambahan 30.000 observasi terlambat di salinan menghasilkan 300.000 observasi arsip, pemadatan ulang idempoten, sumber/arsip utuh. Backup 0,365 detik; restore dan verifikasi 4,374 detik; SHA-256 arsip `8c41b109821b7b9450af37c67efd86f30a5085c5dfaa4acce57bfacc56fdc823`. Backup online padat, PITR dan smoke lulus ulang; binary server `3f45b29d02f118132e2458e1d7f0fa5a90a92315165709f31fdb068312a6c998`. Smoke binary_checked=true hanya 100 host/3 putaran, bukan endurance.

Pertahankan PITR 100/500/1.000 host dan seluruh probe negatif. Tambah cluster disposable terpisah 1.000 host saat basebackup, cutoff 10.000 host/30.000 layanan/33.000 sampel, gelombang pasca-cutoff 10.000 HTTP report menghasilkan sumber 63.000 sampel. Wajib menolak base rusak satu byte dan WAL cutoff hilang meski WAL pasca-cutoff tersedia; recovery normal wajib timeline baru, exact snapshot seluruh tabel, hash WAL, 30.000 sampel pasca-cutoff tidak ikut, dua laporan salinan (host lama dan baru), ID aman, sumber utuh. Sintaks dan aritmetika lokal lulus; CI diperlukan. Tidak menggunakan VM/produksi, tidak mengganti endurance, tidak menjamin RPO/RTO produksi.

## Pemulihan klaim pull worker pada 1.000 host v19 · 29 Desember 2026

[CI 829edf3](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52348461023) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52348461023/job/161909602740) PITR cutoff penuh 10.000 host/30.000 layanan: base 3.000 sampel, cutoff 33.000 vs sumber 63.000, 30.000 pasca-cutoff tidak ikut. Base rusak ditolak 0,108 detik; WAL cutoff hilang ditolak tanpa listener/promosi 1,264 detik. WAL target dibaca dari arsip, timeline baru, seluruh hash/oracle cocok, tulis salinan dan ID aman, sumber utuh. Basebackup+verifikasi 0,497 detik, recovery baca 2,219 detik/tulis 4,385 detik; hash manifest base `76d747d7dbffcb4c9c31a1113794388a71c317cb95bc929da3ee9de34d4a9b00`. Retensi restore 10.000 host dan smoke lulus ulang. Binary server `3f45b29d02f118132e2458e1d7f0fa5a90a92315165709f31fdb068312a6c998`.

Tambah lab HTTP pull Rust dengan 1.000 host, 1.003 listener loopback unik dan empat host tidak eligible (paused, push, hybrid fresh, tidak ditugaskan). Tahan respons pada jendela penuh 32 klaim (dua batch 16), hentikan worker asli dengan SIGKILL, pastikan 32 TCP tertutup dan nol sampel. Dua worker surviving memakai target yang sama; tuntaskan 968 host lain terlebih dahulu, tunda hanya siklus regular berikut untuk host yang sudah selesai agar tidak mencampur siklus. Jangan ubah lease host terbengkalai; wajib menunggu 60 detik alami dan buktikan timestamp setiap retry sesudah deadline. Oracle 1.032 permintaan, 1.000 respons, 3.000 sampel unik tepat per identitas/nilai/state/unit; host tidak eligible tanpa sampel, counter worker gagal nol dan worker mati offline. Sintaks lokal dan fixture 1.003 listener dengan EOF/token/payload/retry lulus, eksekusi Rust/PostgreSQL menunggu CI. Bukan 10.000 pull host, pemulihan fisik, agent mTLS asli, atau endurance 24 jam; regresi mTLS/OIDC/TOTP tetap pada CI.

## Pemulihan worker pull 10.000 host dengan target bershard v19 · 29 Desember 2026

[CI 72d190d](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52353427148) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52353427148/job/161926654384) pull 1.000 host: 32 klaim terputus oleh SIGKILL, lease tidak diubah, 968 host lain selesai 0,322 detik setelah kill, 32 host pulih 60,299 detik. 1.032 request, 1.000 respons, 3.000 sampel unik, nol duplikasi, oracle tiap nilai/state/unit tepat, worker 504/496 sukses. PITR dan retensi 10.000 host lulus ulang. SHA-256 server `3f45b29d02f118132e2458e1d7f0fa5a90a92315165709f31fdb068312a6c998`.

Pertahankan skenario 1.000 host di cluster tersendiri. Tambah 10.000 host/10.003 listener unik, lima shard 2.000 host dengan tiga target pengecualian di shard terakhir; setiap string PULL_TARGETS wajib di bawah 120.000 byte. Worker pertama di shard awal dihentikan pada 32 klaim aktif, dua pengganti berbagi shard tersebut dan empat worker lain mengerjakan shard lain. Pastikan 9.968 host tidak terbengkalai selesai sebelum lease pertama, penundaan fixture hanya untuk jadwal reguler host yang sudah selesai, retry setiap host terbengkalai setelah deadline asli, 10.032 request/10.000 respons/30.000 sampel unik; seluruh oracle dan counter per shard tepat, worker mati offline, empat host pengecualian tetap tanpa sampel. Uji sintaks dan fixture lokal membuka 10.003 listener loopback, lima shard disjoint, payload/token/EOF; Rust/PostgreSQL menunggu CI. Ini satu siklus pull sintetis, bukan agent mTLS asli skala 10.000, 24 jam, VM fisik atau jaminan kapasitas produksi.

## Pulih dari gangguan transport pull 10.000 host v19 · 29 Desember 2026

[CI 16bb508](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52356304322) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52356304322/job/161936540130) membuktikan pemulihan worker pull 10.000 host: 9.968 host lain selesai 2,809 detik sesudah SIGKILL, 32 klaim terbengkalai pulih 61,696 detik menurut lease asli. Total 10.032 permintaan, 10.000 laporan, 30.000 sampel unik, nilai/state/unit tepat dan nol duplikasi; 6 worker surviving (1.024/976 di shard pertama, empat shard masing-masing 2.000). PITR cutoff dan retensi 10.000 host lulus ulang. SHA-256 server `3f45b29d02f118132e2458e1d7f0fa5a90a92315165709f31fdb068312a6c998`.

Pertahankan dua profil SIGKILL dan tambah klaster terpisah untuk gangguan transport pull 10.000 host: lima shard, lima worker tetap hidup, 16 koneksi ditutup sebelum respons dan 16 HTTP 503 pada percobaan pertama. Lease 60 detik tiap host tidak diubah; hanya siklus reguler host yang sudah berhasil ditunda oleh fixture. Wajib tepat 32 counter gagal (shard pertama), 9.968 host lain selesai sebelum lease kedaluwarsa, retry setiap host sesudah deadline asli, 10.032 request, 10.000 laporan dan 30.000 sampel unik. Empat host pengecualian tidak dipoll; oracle semua nilai/state/unit dan SHA binary proses tetap tepat. Sintaks lokal, 10.003 listener unik, EOF/503, token, retry dan payload lulus; Rust/PostgreSQL menunggu CI. Ini satu siklus HTTP sintetis, bukan jaringan fisik, mTLS 10.000 agen, VM operator, endurance v9 atau paritas Ultimate.

## Pemulihan identitas mTLS dan histori pull v20 · 29 Desember 2026

[CI 6c64188](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52359529262) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52359529262/job/161947575155) transport pull 10.000 host: 16 EOF sebelum respons + 16 HTTP 503, lima worker tetap hidup, tepat 32 poll gagal. 9.968 host lain selesai 2,406 detik, pemulihan total 62,176 detik dengan lease asli. 10.032 request, 10.000 laporan, 30.000 sampel unik, nol duplikasi, semua oracle nilai/state/unit dan empat pengecualian lulus. Kedua profil SIGKILL, PITR dan retensi 10.000 host lulus ulang. Binary SHA-256 `3f45b29d02f118132e2458e1d7f0fa5a90a92315165709f31fdb068312a6c998`; smoke binary_checked=true, endurance_24h=false.

Tambah uji restore mTLS dengan dua klaster PostgreSQL private Unix socket dan server Rust kandidat pada loopback. Peer TLS sintetis menggunakan kunci RSA-4096 sementara dan CSR yang diterbitkan receiver asli. Uji pull pra-backup, snapshot registry/host/check/sample, backup logis dan CA/receiver/poller, penolakan pin CA salah, restore ke klaster baru, hapus token enrollment pada salinan, buktikan token habis/pending ditolak dan identitas yang telah dicabut tidak membuka TCP. Peer memverifikasi pin sertifikat poller; candidate memverifikasi pin serta UUID dan hostname peer. Pull pada salinan menambah nilai 47% sesudah sampel 17%, lalu pencabutan salinan wajib menolak pull tanpa mengubah histori dan sumber. Sintaks diff dan profil CSR/PKCS8 OpenSSL lulus lokal; kompilasi Rust serta eksekusi restore menunggu CI. Tidak mencakup binary cmkagent asli setelah restore, 10.000 agen mTLS, mesin VM, operator, paritas Ultimate atau endurance kontinu; tidak menggunakan produksi.

[CI 7315a2b](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52364878745) belum hijau penuh: dua workflow Rust and Compose gagal pemeriksaan rustfmt. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52364878745/job/161965879157) selesai sukses, termasuk `m_tls_registry_and_pki_restore_preserves_pull_and_revocation` (4/4 uji integrasi registry lulus, total 4,87 detik); salinan menerima pull TLS yang sah, menambah histori 47% tanpa merubah sampel 17% sumber, menolak pin salah, token pending/terpakai dan identitas dicabut. [Regresi binary cmkagent](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52364868738), OIDC, Windows dan Android lulus. Koreksi berikut hanya mengikuti empat bagian diff rustfmt dan mencatat bukti; bukan perubahan logika atau pelonggaran acceptance. Tunggu CI ulang sebelum melanjutkan fitur.

[CI 4df1d5d](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52367560117): rustfmt/clippy, regresi binary mTLS, OIDC/TOTP, Windows dan Android lulus; lima workflow sukses, satu dibatalkan pada batas 15 menit job benchmark. [Log benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52367560117/job/161975055057) membuktikan ulang 4/4 uji registry (6,28 detik), termasuk restore mTLS baru, PITR dan retensi 10.000 host, profil campuran 200.000 layanan (p95 pencarian persis 942,74 ms), serta smoke 100 host binary_checked=true; belum mencapai akhir rangkaian. Perpanjang batas job benchmark dari 15 menjadi 25 menit karena profil lease alami dan restore bertambah; tidak mengubah deadline internal, jumlah host, oracle, ambang performa, atau durasi uji endurance. CI ulang diperlukan, tidak menandai kandidat hijau sebelum semua workflow selesai.

## Restore dua site dengan binary cmkagent terpin v20 · 29 Desember 2026

[CI 58b992e](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52370533122) lulus lima workflow; [benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52370533122/job/161985266494) meluluskan 4/4 integrasi registry (5,54 detik), termasuk restore TLS peer sintetis, dan seluruh rangkaian sesudah timeout job disesuaikan. [Regresi cmkagent asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52367549594) lulus pada commit kode identik 4df1d5d. SHA-256 server `3f45b29d02f118132e2458e1d7f0fa5a90a92315165709f31fdb068312a6c998`, smoke binary_checked=true hanya 100 host/3 putaran, bukan endurance.

Perluas fixture networkless binary cmkagent asli terpin SHA-256 `0c9373547c6d6510abb2584ec1934e566f766a6d74aee3fc2edf9ef7e889441f`: dua site independen, satu revoked dan satu registered. Aktifkan hasil discovery B dan simpan histori pra-backup. Hentikan server sumber, bukan agen; backup PostgreSQL melalui socket private serta CA/receiver/poller kedua site. Pulihkan ke cluster baru tanpa re-enrollment, verifikasi registry, host, check dan sampel identik, UUID kedua site dan status pencabutan. Site A wajib menolak pull dan last_seen tidak berubah; site B wajib pull melalui binary asli yang masih hidup dan menambah satu sampel per check aktif, histori lama dan registry tetap identik. Cabut B pada salinan, kedua pull ditolak; sumber utuh dan registry agen byte-identik. Semua dijalankan dalam kontainer non-root, read-only, loopback-only; input binary acuan tetap read-only. Pemeriksaan diff lokal lulus, eksekusi CI masih diperlukan. Tidak mencakup agen Windows setelah restore, 10.000 agen mTLS, pemulihan VM/operator, paritas Ultimate atau endurance v9.

### Perubahan endpoint Pull LAN yang sudah terdaftar

Admin dapat menyunting alamat IPv4/port atau alias host dinamis Pull yang tetap enabled tanpa melakukan registrasi ulang. Perubahan hanya berlaku untuk site/hostname dan revisi yang tepat setelah validasi target yang diotorisasi. Revisi host dan identitas registered saat ini diperbarui atomik; UUID, pin CA/leaf dan histori layanan dipertahankan. Identitas stale/revoked atau token pending tidak dinaikkan, dan transisi mode/status tetap mengikuti kebijakan semula. Tidak ada fallback plaintext atau perpindahan otomatis ke Push. Bukti penerimaan: agent Linux terpin tetap aktif di jaringan lab internal sewaktu alamatnya diubah, scheduler melanjutkan Pull tanpa upaya Push, dan server pengganti menggunakan endpoint baru; alamat terlarang, revisi stale dan polling revoked ditolak.
