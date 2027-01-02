# Upgrade 1 · Catatan serah terima v3.0–v10.0

[PR #34](https://github.com/Dot-Dodik/HWMonitoring/pull/34) sudah digabung ke main. Checkmk Ultimate menjadi acuan fitur. Target jangka panjang adalah 10.000 host pada satu server. Seluruh pengujian dilakukan di lab tanpa perubahan ke OMV produksi. Jangan menjalankan benchmark di sana.

## Akses awal dan tampilan · 16 Desember 2026

- [Panduan aktivasi](README.md#login-pertama-di-lab) dan [PRD](PRD.md). Akun lokal tetap `hwadmin`, migrasi 23. Kunci pemilik diperlukan untuk membuat kata sandi pertama. Token dan LDAP tetap jalur terpisah. ADMIN_TOKEN tidak otomatis dicabut. Belum ada reset kata sandi mandiri.
- Login lokal membuka All Hosts. Tampilan mengikuti foto referensi melalui navigasi kiri, breadcrumb, tabel rapat dan sel berwarna. Last report menampilkan ONLINE, STALE atau PENDING sesuai kesegaran data. Kesetaraan visual penuh dengan halaman login dan seluruh menu belum diverifikasi.
- [Build backend](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49717588388) lulus. [CI integrasi](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49718185504) untuk [41f10eb9f2](https://github.com/Dot-Dodik/HWMonitoring/commit/41f10eb9f249ff9ddf5f6cec3db5087815959789c73b21780992c51a44fe74ce) menambahkan pemeriksaan aktivasi, penolakan aktivasi ulang, logout, migrasi lama dan login setelah restore. Periksa hasil aktual pada run dan HEAD terbaru. Bukti yang dicari adalah `PASS hwadmin first-use` dan `PASS candidate recovery: eight table checksums`.
- Batas lab tetap berlaku. Uji 24 jam, pemulihan seluruh mesin dan pemeriksaan visual langsung masih terbuka.

## v8 · Rentang grafik dan Excel · 16 Desember 2026

Paket cabang kandidat masih 0.3.0. v8–v10 adalah tahap roadmap. Lihat [PRD](PRD.md) untuk persyaratan, kontrak API dan kriteria penerimaan.

- Pada [af29773144](https://github.com/Dot-Dodik/HWMonitoring/commit/af29773144f48c562e85764fce1459f0a44b4a4e0e1bba1a5a8962aebce3ecf5), [Rust and Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49715276600), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49715276644) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49715276665) lulus. [Log uji](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49715276600/job/153145382104) mencakup pintasan ekspor kontekstual, 15 rentang grafik, validasi durasi dan workbook.
- Pilih salah satu dari `seconds` atau `days` untuk grafik dan unduhan langsung. Empat belas rentang AddOn serta opsi lama 1.825 hari tersedia. Jadwal tetap 1, 30, 365 dan 1.825 hari.
- Berikutnya validasi tujuh cakupan laporan dan loss/latency multi-target dengan fixture sintetis. [Benchmark singkat](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49715276600/job/153145381597) lulus. Uji kontinu 24 jam dan rollback lengkap masih terbuka.

## Sebelum uji fisik · 16 Desember 2026

**Status kandidat masih di lab.** Ketiga workflow GitHub Actions pada SHA yang sama harus lulus. Periksa langkah uji NOC, XLSX, eskalasi dan pemulihan di Rust and Compose. Keterbatasan yang masih terbuka ada di matriks di bawah. Angka 10.000 host dalam pengujian SQL dan putaran singkat tidak membuktikan kapasitas berkelanjutan.

### v8 · NOC, eskalasi dan laporan

- NOC merangkum seluruh host dengan layanan aktif dalam site pilihan, termasuk host di luar halaman dan pencarian. Kelas berasal dari token nama yang dipisah titik, garis bawah atau tanda hubung. Contohnya `router-01`, `srv01`, `PDA-03` dan `PC-02`. INFRA diprioritaskan bila dua pola cocok. Nama yang belum dikenali menjadi UNCLASSIFIED. Verifikasi klasifikasi sebelum menggunakan ringkasan.
- Endpoint yang terlambat melapor tidak menaikkan hitungan kritis jaringan. Ketika layanan perangkat keras UNKNOWN dan datanya lebih tua dari 180 detik, NOC memakai sampel OK, WARN atau CRIT terakhir dalam 24 jam untuk Battery, Health_Battery, Health_Storage dan Storage_Health. Ini tidak menyimpulkan bahwa host mati. [Uji SQL](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49675206504/job/153009642231) dan [uji tampilan](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49675141217/job/153009419299) lulus.
- Tema terang dan kontras tinggi saling bergantian. Detail layanan menyediakan XLSX harian dengan lembar SLA per jam. Ketersediaan kosong bila cakupan nol. Durasi dan cakupan berasal dari kueri SLA yang sama dengan dashboard, dihitung pada waktu permintaan ekspor.
- Uji kebijakan PIC, IT Ops dan supervisor memakai alamat sintetis di transaksi yang dibatalkan. Tidak ada koneksi SMTP, Telegram atau WhatsApp dari skenario ini.

### v9 · Uji ketahanan berkelanjutan

Arahan pemilik 27 Desember 2026 mengaktifkan kembali v9. Gunakan hanya cabang kandidat `agent-mtls-v031` selama PR #36 terbuka. Pengujian 24 jam belum dimulai karena runner lab berumur lebih dari 24 jam belum tersedia.

Gunakan satu lab Linux x86_64 terisolasi, tanpa layanan produksi, sebagai pengguna biasa. Siapkan Git dengan riwayat lengkap cabang PR, toolchain Rust 1.88.0 dan dependensi Cargo lokal, Python 3.11+, PostgreSQL 16 beserta utilitas klien dan server di PATH. Siapkan ruang untuk 21,6 juta sampel, WAL, indeks dan dump. Hindari suspend, pembaruan otomatis dan dua benchmark bersamaan. Jangan memakai berkas konfigurasi atau cadangan produksi.

Dari root checkout bersih, simpan bukti per percobaan di direktori baru. Perintah ini tidak menyalakan stack Compose atau mengirim data ke luar lab.

```bash
set -euo pipefail
test "$(git branch --show-current)" = agent-mtls-v031
test -z "$(git status --porcelain)"
test "$(id -u)" -ne 0
export PATH="/usr/lib/postgresql/16/bin:$PATH"
export CARGO_TARGET_DIR="$PWD/target"
for tool in initdb pg_ctl pg_dump pg_restore psql python3 cargo; do command -v "$tool"; done
mkdir -p target
proof=$(mktemp -d "$PWD/target/evidence.XXXXXXXX")
echo "$proof"
git rev-parse HEAD > "$proof/commit.txt"
cargo +1.88.0 test --offline --locked --lib --bin agent --bin server
cargo +1.88.0 build --offline --locked --release --bin server --bin agent
sha256sum target/release/{server,agent} > "$proof/build.sha256"
python3 tests/endurance-evidence.py
python3 scripts/test-endurance-retention.py
python3 scripts/test-upgrade.py | tee "$proof/recovery.log"
python3 scripts/benchmark.py | tee "$proof/benchmark.log"
python3 scripts/endurance.py smoke > "$proof/smoke.jsonl"
python3 scripts/verify-endurance.py --smoke "$proof/smoke.jsonl" target/release/server | tee "$proof/smoke-result.json"
python3 scripts/endurance.py 24h > "$proof/endurance.jsonl"
sha256sum -c "$proof/build.sha256"
test "$(git rev-parse HEAD)" = "$(cat "$proof/commit.txt")"
python3 scripts/verify-endurance.py "$proof/endurance.jsonl" target/release/server | tee "$proof/result.json"
python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); assert r["mode"] == "24h" and r["endurance_24h"] is True and r["binary_checked"] is True and r["runtime_identity_recorded"] is True and r["lab_telemetry_recorded"] is True and r["cpu_telemetry_recorded"] is True and r["final_inventory_checked"] is True and r["retention_accounted"] is True' "$proof/result.json"
```

Mulai 17 Desember 2026, jalankan penghasil dan pemeriksa bukti dari revisi yang sama. Setiap baris memakai run_id yang sama. Setiap putaran harus mencatat verified_samples sebesar nomor putaran × 30.000, hingga 21.600.000 pada penutupan. Penghasil memeriksa sampel setiap putaran sebelum mencatat hasil. Pemeriksaan dengan binary menolak bukti lama tanpa identitas sesi atau jumlah sampel. Log lama masih bisa dibaca tanpa binary untuk analisis historis. Jangan menambahkan kolom secara manual atau menyambung log. Identitas sesi membantu mendeteksi pencampuran log, tanpa menjamin keaslian isi.

Acara akhir harus menunjukkan 720 putaran, 7.200.000 laporan dan sedikitnya 86.400 detik. Pastikan `binary_checked`, `runtime_identity_recorded`, `lab_telemetry_recorded`, `cpu_telemetry_recorded`, `final_inventory_checked` dan `retention_accounted` bernilai true untuk percobaan baru. Format proc-exe-v1 merekam hash executable proses pada awal dan akhir serta memeriksa identitas berkas setiap putaran. Pemeriksa memeriksa hash binary server, kontinuitas waktu, latensi, sisa disk dan puncak RSS proses server. Format `postgres-rss-v1` mencatat RSS PostgreSQL secara terpisah, jumlah proses teramati dan tersampel, RAM total dan tersedia runner, jumlah CPU logis, serta ruang kosong filesystem direktori data PostgreSQL. RSS PostgreSQL dapat menghitung halaman bersama lebih dari sekali; ini bukan pemakaian RAM fisik. Sampel RAM per putaran bukan puncak kontinu. Format `proc-cpu-v1` mencatat counter CPU Linux pada awal, setiap putaran dan akhir, termasuk waktu CPU proses Rust dan identitas waktu mulai proses. Ringkasan selama jendela beban (tidak termasuk audit akhir) memuat persentase waktu CPU runner di luar idle/iowait (termasuk steal), maksimum rerata per interval, detik CPU Rust dan rerata ekuivalen inti CPU Rust. Angka runner mencakup seluruh proses lab; ini bukan utilisasi khusus PostgreSQL, bukan persentase batas cgroup, dan bukan puncak sesaat. Setelah beban kontinu selesai, `retained-series-v2` mengaudit sampel mentah dan jumlah observasi dalam rollup pada satu snapshot PostgreSQL sementara. Pastikan 30.000 layanan aktif pada 10.000 host dan tepat 720 observasi per layanan (21.600.000 total), dengan jumlah mentah dan arsip terpisah. Pemadatan mentah ke bucket lima menit setelah 24 jam tetap aktif; jangan menganggap satu baris rollup sebagai satu observasi. Audit jumlah tidak membuktikan kembali setiap nilai historis yang sudah diagregasi. Batas waktu pernyataan SQL 120 detik; audit akhir dicatat terpisah dari durasi beban, maksimum 125 detik. Jika satu seri hilang atau jumlahnya berbeda, log tidak boleh lulus. Pemeriksaan dengan `--smoke` hanya menerima 100 host, tiga putaran dan 900 sampel, dengan binary dan telemetri lengkap; hasilnya selalu `endurance_24h=false`. Pemeriksaan default tetap menolak smoke. Mode 24h memakai tiga metrik per host dengan pengiriman bertahap, bukan 10.000 koneksi serentak. Jangan menyambung dua log. Jika percobaan gagal, simpan bukti, perbaiki penyebabnya dan ulangi dari awal.

Uji tambahan v19: setelah release binary dibangun, jalankan `python3 scripts/test-endurance-scale.py` hanya pada lab terisolasi dengan ruang bebas awal minimal 12 GiB. Fixture besar mengisi SQL secara langsung, lalu menguji 10.000 laporan HTTP bersamaan dengan daftar, filter, dashboard dan XLSX; audit akhir menolak distribusi sampel yang salah meski total sama. Output `profile=http-large-history` hanya mewakili satu gelombang HTTP. Output `profile=sql-scale-inventory` dan `endurance_24h=false` tidak boleh digunakan sebagai pengganti log endurance.

### v10 · Instalasi dan pemulihan kandidat

`scripts/test-upgrade.py` menjalankan server dari build lokal dengan basis data sementara dan port loopback dinamis. Uji pemulihan membaca dump buatan lab ke database baru, membandingkan delapan tabel termasuk local_admin, menghapus sesi lama khusus di salinan sebelum startup, menguji login ulang, memeriksa penanda khusus salinan dan 1.515 layanan melalui API, lalu memastikan sumber tidak berubah. Cari `PASS candidate recovery`. Pemulihan dump versi lama diuji terpisah. Ini belum membuktikan pemulihan seluruh mesin, konfigurasi rahasia atau volume Compose.

Hentikan evaluasi bila ada CI gagal, checksum berbeda, alarm keliru, laporan hilang, atau bukti ketahanan belum lengkap. Sebelum beralih ke uji fisik, tinjau ukuran basis data, latensi serta penggunaan memori terhadap kapasitas mesin tujuan. Mesin produksi dan agen aktif tetap di luar cakupan.

## Progres v3.3–3.6

[CI validasi v3.3–3.5](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49545966252) lulus untuk All Hosts, pencarian dan jumlah layanan per status, filter layanan per host, navigasi kembali dan grafik historis. Endpoint GET /api/checks/{id}/series?days=30 berbagi kueri agregasi dengan XLSX. Rentang yang tersedia 1, 30, 365 dan 1825 hari. Panel All Hosts menampilkan kesegaran laporan, bukan status ping.

## Inventaris v3.6

Skema 19 menambahkan tabel host_inventory setelah migrasi 18. Satu snapshot terbaru disimpan per ID host. Protokol metrik v1 dan v2 tetap. Validasi di lab menggunakan scripts/test-upgrade.py dengan PostgreSQL sementara, termasuk pergantian snapshot dan status kedaluwarsa.

- Untuk pengujian di Ubuntu atau Debian/OMV, gunakan agen Linux native pada mesin lab dengan SITE, MONITOR_HOST, SERVER_ADDR dan AGENT_TOKEN yang sudah disetel. Aktifkan hanya bila diinginkan dengan `HW_INVENTORY=1 agent --once`. Secara default tidak ada pengiriman inventaris.
- Agen push/hybrid mengirim setelah laporan metrik berhasil, lalu setiap 24 jam selama proses hidup. Kegagalan inventaris dicoba lagi setelah satu jam dan tidak menggagalkan laporan metrik. Periksa hasil inventaris di UI secara terpisah. Agen dalam kontainer hanya melihat lingkungan yang tersedia di kontainer.
- POST /api/inventory menerima host push/hybrid yang aktif. Model, CPU, RAM dalam KiB, OS dan daftar pasangan nama/versi paket bersifat opsional. Sumber paket adalah status dpkg. Jika lebih dari 4.096 paket atau laporan melampaui 256 KiB, daftar paket dihilangkan. Data yang hilang berbeda dari daftar kosong. Paket mungkin sensitif, gunakan hanya pada jaringan lab tepercaya. Token agen masih dibagi dan belum mengikat identitas per perangkat.
- Setup → Host dan discovery → Discovery → Inventaris. Waktu penerimaan inventaris memiliki indikator STALE setelah 48 jam, terpisah dari laporan metrik. Kelompok layanan tetap tersedia meski inventaris kosong. Daftar paket bisa dicari dan dibagi per 50 baris. Pengumpulan otomatis Windows, Android dan pull-only belum tersedia.

## Tampilan tersimpan dan laporan v3.7

Customize → Tampilan tersimpan menyimpan hingga 30 kombinasi site, status, pencarian dan mode Services/NOC pada browser yang sama. Nama akun LDAP atau peran token menentukan ruang penyimpanan lokal. Pengguna dengan peran token sama di profil browser yang sama berbagi filter. Tidak ada token yang disimpan. Hapus filter dari dialog bila memakai mesin bersama.

CSV halaman memuat hanya baris hasil terakhir yang tampil, maksimal 50 baris. Laporan site dan ekspor seluruh inventaris tetap terpisah. Belum ada sinkronisasi lintas browser atau pembatasan site per pengguna. Uji hak akses Viewer, Operator dan Admin sebelum menambah cakupan laporan. Periksa CI terbaru sebelum melanjutkan.

## Aksi massal v3.8

Skema 20 menambahkan src/bulk.sql. Uji migrasi di lab setelah skema 19. Jangan menggabungkan cabang atau menerapkan perubahan ke produksi.

- Operator atau Admin memilih maksimal 50 layanan pada halaman aktif, menentukan aksi dan alasan, meninjau daftar lalu mengonfirmasi. Pilihan tidak mencakup seluruh halaman hasil. Viewer tidak boleh melakukan aksi.
- ACK melewati layanan OK atau yang sudah diakui. Downtime dimulai sekarang atau pada waktu lokal pilihan sampai setahun ke depan, selama 1 menit sampai 7 hari. Satu layanan hanya dapat memiliki satu jadwal aktif atau mendatang. Batalkan jadwal sebelum menggantinya.
- Downtime menahan pembuatan notifikasi baru selama interval. Tidak ada pengiriman ulang otomatis saat interval berakhir. Antrean yang sudah ada, evaluasi status, histori dan SLA tetap berjalan. Jadwal tidak berlaku untuk seluruh host secara otomatis.
- POST /api/bulk menerapkan perubahan dengan pemeriksaan versi per layanan. Setiap hasil menyebut ID layanan dan status tindakan. Kunci permintaan yang sama per pelaku dengan muatan identik mengembalikan hasil lama. Konflik isi ditolak. Gunakan tombol yang sama untuk mencoba kembali jika koneksi terputus.
- Admin dapat membuka Setup → Riwayat aksi massal untuk melihat 100 aksi terakhir. Tabel bulk_actions menyimpan muatan dan hasil. Jangan menaruh informasi rahasia dalam alasan. Retensi audit dan kebijakan pembersihan kunci permintaan masih perlu ditentukan.

## Optimasi v3.9

Kueri dashboard hanya membawa kolom filter sebelum paginasi dan memuat detail untuk maksimal 50 baris. Uji regresi meliputi halaman kedua, site kosong, pencarian tanpa membedakan kapitalisasi, filter ACK dan data downtime. Periksa job isolated-benchmark untuk angka aktual. Perbandingan antar-runner hanya indikatif.

Pengaturan MAX_PENDING_PUSH membatasi permintaan ingest dan replay yang sedang diproses per proses server (1–1.024, bawaan 64). DB_WRITERS tetap mengatur jumlah koneksi penulis. Jika semua slot sibuk, klien menerima HTTP 429 dan harus mengulang dengan jeda. Ini bukan antrean persisten. Tanpa buffer di sisi agen, laporan yang ditolak bisa hilang. Slot dipertahankan sampai operasi tulis selesai sekalipun koneksi HTTP terputus.

Server memakai ulang prepared statement untuk dashboard dan NOC per koneksi. Hasil kueri tetap dibaca langsung sehingga perubahan status dan ACK terlihat pada permintaan berikutnya. Tidak ada klaim percepatan dari cache. Perlu uji A/B pada perangkat yang sama sebelum mengubah strategi kueri.

## v4.0 · Validasi operator di lab

Bukti pada 16 Desember 2026 WIB, commit [79ffaaf](https://github.com/Dot-Dodik/HWMonitoring/commit/79ffaafedbeedf92cbeef758b16a38c433ff96d67b70c0061889c2f7a304f5cf), [Rust and Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49609642416). Nomor tahap roadmap tidak mengubah versi paket atau menyatakan siap produksi.

| Pengujian | Hasil pada runner tersebut |
|---|---|
| API Operator, 1.000 host dan 25.000 layanan | 20 halaman, 100 CRIT, grafik, ACK dan pemulihan menjadi 99 CRIT lulus. |
| Dashboard bersamaan dengan 8 pengirim | 10 pembacaan, p95 108,95 ms. Sampel singkat, belum menjadi jaminan latensi. |
| Penulisan terkunci selama 1,5 detik pada PostgreSQL sementara | 8 dari 16 permintaan diterima dan 8 menerima HTTP 429. Seluruh pengulangan eksplisit berhasil. Waktu sejak kunci dilepas sampai selesai 14,46 ms. Tambahan tepat 400 sampel. |
| Sumber daya skenario API | Puncak memori proses server Rust 8.892 KiB, pertumbuhan database 20.529.152 byte. Angka tidak termasuk seluruh RAM mesin, WAL atau laju I/O. |
| DOM dengan Compose sementara | 1.000 host dengan 3 layanan inti per host, 20 halaman unik, CRIT → grafik → kembali ke filter halaman 20. Waktu tunggu halaman maksimum 51,3 ms termasuk polling tes. Bukan pengukuran rendering perangkat fisik. |
| Uji singkat terpisah | 3 putaran × 10.000 laporan dengan 16 klien. Satu kueri 200.000 layanan memerlukan 349 ms, lebih lambat dari satu pengamatan lama 228 ms. Tidak mengisolasi efek runner. |

Untuk mereproduksi jalur API, gunakan lingkungan lab terisolasi dan jalankan scripts/benchmark.py setelah build server release. Uji DOM armada hanya aktif pada job Compose GitHub Actions dengan TEST_PULL=1. Belum ada bukti uji ketahanan 10.000 host selama 24 jam, pengukuran CPU dan I/O jangka panjang, maupun tinjauan visual oleh operator.

## v5.0 · Setup dan agen

16 Desember 2026. Admin dapat meninjau selisih konfigurasi sebelum menyimpan. Kembali mempertahankan draf dan Batalkan membuangnya. Draf masih ada di browser. Di daftar host, pilih maksimal 50 host lalu tinjau perubahan status. Server mengunci baris berdasarkan urutan ID dan memeriksa identitas serta revisi seluruh kelompok. Bila satu revisi sudah berubah, muat ulang daftar dan tinjau ulang kelompok. Tidak ada sebagian perubahan yang disimpan.

Migrasi 21 menyimpan hingga 20 revisi sebelumnya per host. Buka riwayat di panel discovery, pilih revisi, periksa alias, mode dan status, lalu konfirmasi. Pemulihan membuat revisi baru. Riwayat ini tidak memulihkan metrik, kontak, keputusan discovery atau database yang hilang. Discovery menolak keputusan yang sama dan data yang sudah berubah.

| Agen | Pengumpulan di kode Rust | Cakupan validasi |
| --- | --- | --- |
| Linux | CPU, memori, disk, uptime, inode, tekanan sumber daya dan unit systemd jika tersedia | Parser dan pemilihan unit, integrasi Compose di lab |
| Windows | CPU, memori, drive sistem, uptime dan baterai jika tersedia | Perhitungan persentase dan pengambilan sampel native pada runner Windows |

Kedua agen memakai jalur push, pull atau hybrid yang sama. Profil JSON versi 1 dari server berisi identitas, mode, interval, nama plugin dan revisi. Saat startup, `AGENT_PROFILE` menunjuk ke file JSON lokal. Modul `plugins::init` memeriksa semua konflik dengan SITE, MONITOR_HOST, AGENT_MODE, AGENT_PROTOCOL dan INTERVAL sebelum menerapkan nilai. Profil yang memilih plugin memerlukan `PLUGIN_DIR`. Tidak ada pengiriman atau pemasangan otomatis.

`scripts/test-upgrade.py` menyimulasikan tiga kelompok pada loopback. Profil kelompok pertama diperiksa, konflik pada kelompok kedua menghentikan proses, dan konfigurasi awal kelompok pertama dipulihkan dengan pemeriksaan revisi. Kelompok ketiga harus tetap utuh. Tidak ada distribusi ke perangkat.

Gunakan `agent --check-profile fixture node-4 2 < profile.json` di shell Linux atau cmd.exe Windows untuk memeriksa profil sintetis. Argumen terakhir adalah revisi yang diharapkan. Pemeriksaan membaca maksimum 4 KiB ditambah satu byte untuk mendeteksi kelebihan ukuran. Proses keluar sebelum inisialisasi plugin, pengumpulan metrik dan koneksi jaringan. Pemeriksaan tidak mengubah konfigurasi maupun memastikan plugin terpasang.

[CI migrasi dan discovery](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49663516947) lulus pada 756fa0b66c. [Pengujian dashboard](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49663716119) lulus termasuk pemulihan dan pembatasan peran. [Simulasi profil](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49663939190/job/152969764050) berhasil menghentikan kelompok kedua dan memulihkan kelompok pertama. Periksa CI HEAD untuk batas 4096 byte dan perubahan startup agen.

[Linux](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49668546448) dan [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49668546417) lulus uji startup profil lokal dalam proses anak terpisah untuk push, pull dan hybrid. Konflik interval dan direktori plugin yang belum ditetapkan ditolak sebelum konfigurasi diterapkan. Tidak ada agen produksi yang digunakan.

## v6 · Penjadwal Rust

16 Desember 2026. Worker mengambil maksimal 16 host per kueri PostgreSQL dan mengisi kembali slot saat tersisa 16 tugas atau kurang. Batas serentak tetap 32 per worker, termasuk semaphore yang dipakai polling manual. [Uji Rust](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49668891463) menahan satu host lambat dan memeriksa pengisian ulang beserta jumlah hasil sukses dan gagal. Jika kelompok terakhir tidak penuh, worker menyelesaikan tugas yang tersisa dahulu. Ukuran kelompok lebih kecil berpotensi meningkatkan jumlah kueri. Dampaknya terhadap throughput perlu diukur.

Skenario SQL pada `scripts/test-upgrade.py` menyiapkan tabel sementara berisi 10.000 kandidat, lalu menguji dua pengambilan berurutan, masing-masing 16 host, dengan status dan mode berbeda. Kesalahan pembatas fungsi SQL pada uji awal diperbaiki di 8533081e49. Ini belum mengukur 10.000 host aktif, persaingan beberapa worker, atau ketahanan 24 jam.

## v7 · Histori SLA

Detail layanan menampilkan 24 interval satu jam terakhir dengan urutan terbaru dahulu dan waktu lokal browser. API menambahkan `sla.hours` berurutan dari yang terlama. Setiap interval mengikuti waktu permintaan. Durasi OK dan WARN, CRIT, serta waktu tanpa data ditampilkan terpisah. Perhitungan mengabaikan replay tanpa status dan memotong sampel setelah 180 detik. Cakupan nol menghasilkan ketersediaan null. Uji SQL memakai jam transaksi tetap untuk memeriksa pemotongan batas, gangguan lintas jam, jeda dan jumlah harian. Rentang SLA lebih panjang dari data mentah masih memerlukan desain retensi.

## v8 · Integrasi AddOn

NOC → Wallboard menyembunyikan navigasi dan mempertahankan site, filter, halaman, waktu pembaruan dan kontrol halaman. Keluar lewat tombol atau Esc ketika dialog tertutup. Pembaruan tetap mengikuti interval dashboard 15 detik. Mode ini hanya mengubah tampilan dan mempertahankan izin akun. Uji DOM mencakup 24 baris SLA serta fokus, refresh dan keluar dari Wallboard.

Periksa tiga workflow di HEAD untuk hasil akhir. Lanjutkan perbandingan matriks AddOn dan kumpulkan bukti beban serta pemulihan. Kesetaraan penuh, benchmark v9 dan pemulihan v10 belum terbukti.

## Navigasi v3.2

Perubahan hanya di cabang pengembangan. Jangan merge, deploy atau mengakses Checkmk Raw produksi pada port 8081. Versi paket masih kandidat 0.3.0. Nomor v3.2 menandai tahap roadmap.

| Menu | Perilaku yang harus diuji |
|---|---|
| Monitor | Semua layanan dan Masalah membersihkan filter teks sambil mempertahankan site. NOC, notifikasi dan laporan mengarah ke fungsi yang sudah ada. |
| Setup | Host, discovery dan poll workers dapat dilihat sesuai izin. Tambah host dan audit hanya muncul untuk Admin. |
| Customize | Ubah kontras dan panel ringkasan untuk sesi halaman ini. |
| Search | Tekan tombol garis miring di luar kolom input. Pilih hasil menu atau cari layanan di site terpilih dan host lintas site. Enter menjalankan hasil pertama, Esc menutup dialog. |

[Baseline v3.1](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49540918514) mencatat p95 API dashboard 4,70 ms untuk semua layanan dan 3,44 ms untuk masalah pada runner CI. Ketiga siklus menerima 10.000 laporan per siklus. Hasil ini tidak mengukur ketahanan 24 jam.

## Langkah verifikasi

1. Periksa workflow Rust and Compose pada commit terbaru. Pastikan job test dan isolated-benchmark lulus. Lihat langkah Exercise isolated clusters on loopback. Jangan memakai hasil commit lama sebagai bukti revisi baru.
2. Pada runner dengan riwayat Git lengkap, PostgreSQL 16 di PATH dan Rust 1.88, gunakan `cargo +1.88.0 build --locked --release --bin server` lalu `python3 scripts/test-upgrade.py` sebagai pengguna tanpa hak root.
3. Periksa hasil dua startup, ACK, histori, Cardbook, antrean dan XLSX. Pengujian memulihkan dump skema 15 ke database lain setelah dua startup kandidat 0.3.0. Uji ini belum membuktikan rollback seluruh aplikasi dengan image lama.
4. Simpan keluaran p95 enam filter dari log CI. Fixture berisi 68 host sintetis, 1.515 layanan (1.339 OK, 68 WARN, 98 CRIT, 10 UNKNOWN). Ada 44 host dengan data lama. STALE bukan bukti DOWN. Setiap filter diuji 20 kali melalui HTTP lokal, satu permintaan per waktu. Ini uji regresi kecil, bukan benchmark kapasitas.
5. Uji antarmuka melalui tests/dashboard.cjs dalam Compose sementara. Periksa juga secara visual pada lebar 390, 1024 dan 1440 piksel. Uji keyboard, ringkasan site, tombol kembali dari Hosts, kontras dan pemeliharaan filter. Panel memakai waktu pembaruan dashboard terakhir.
6. Periksa hasil Chrome headless pada tiga lebar di log tests/dashboard.cjs. Uji ini memakai fixture lokal dan memeriksa posisi, fokus serta navigasi. Tinjauan visual manual, rollback image lama dan pencatatan CPU, RAM serta I/O masih perlu dituntaskan.

## Matriks fungsi awal

Acuan [README AddOn](https://github.com/Dot-Dodik/AddOn-cmk-Rust) dan implementasi kandidat. Setiap baris mencantumkan bukti yang masih diperlukan untuk menyatakan kesetaraan.

| Area | Tersedia di kandidat | Skenario yang masih harus dibuktikan |
|---|---|---|
| NOC | Kartu per host, pencarian, akses detail dan ACK | Bandingkan urutan, klasifikasi infrastruktur 24 jam dan endpoint, alarm baterai serta penyimpanan saat offline. |
| Navigasi | Menu NOC, laporan, tema gelap dan kontras tinggi | Validasi wallboard dan tema terang pada layar besar, periksa pintasan ekspor dengan keyboard di layar fisik. |
| Cardbook | Kontak per host, revisi dan hak akses | Uji konflik edit dan tindakan manual per PIC tanpa pengiriman eksternal. |
| Eskalasi | Kebijakan, antrean, digest dan kanal email, WhatsApp, Telegram | Bandingkan jadwal WIB/WITA/WIT, akhir pekan, cooldown dan eskalasi per peran dengan penerima simulasi. |
| Excel | XLSX per layanan, 15 rentang langsung dan empat rentang jadwal | Bandingkan tujuh cakupan, data offline, SLA, histori dan loss/latency multi-target. Periksa nilai, zona waktu dan grafik. |
| Data historis | Sampel PostgreSQL dan agregat native | Uji impor contoh RRD terpisah bila dibutuhkan. Jangan membaca data produksi langsung. |
| Ultimate | Ringkasan site dan pembatasan tindakan menurut peran | Validasi dashboard per peran, distribusi agen massal, integrasi metrik aplikasi dan laporan kepatuhan pada tahap berikutnya. |

## Checkpoint kandidat mTLS

Baseline main 0.3.0 (`a302e34`), PR #34 dan #35 telah digabung. CI baseline Rust and Compose, Windows agent serta Android agent lulus. Pekerjaan baru dimulai pada cabang `agent-mtls-v031`, tanpa perubahan main atau deployment. [Audit dan roadmap mTLS](AGENT-MTLS-ROADMAP.md) mencatat tahap A parsial: fixture wire sintetis lulus lokal dan pembaca plain menolak preamble TLS. CI kandidat memeriksa fixture dan unit Rust; hasil kandidat belum diketahui saat commit. Tahap B berikutnya: CA agen mandiri setelah uji kontrak pada binary agen asli di lab. Google OIDC dan 2FA native masuk target usulan 0.3.2. Uji 24 jam, restore VM dan paritas fungsional belum ditutup.

Checkpoint `8629db1`: [CI PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51501535626) dan [CI push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51501521537) lulus, Android dan Windows juga lulus. Probe binary asli di lab sudah disiapkan; self-test sintetis dan penolakan lingkungan tidak terisolasi lulus lokal. Repo sumber privat dan artifact Actions Linux tidak tersedia, sehingga full probe dan tahap A tetap parsial. Lihat prosedur offline pada [roadmap](AGENT-MTLS-ROADMAP.md).

Checkpoint `3c7ec03`: [Rust/Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51503014936), [push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51503009055), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51503014793), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51503014800) lulus. Dua log publikasi upstream mengikat binary Linux ke SHA sumber agen dan checksum yang sama. Workflow penerimaan baru menguji aset publik hanya bila checksum sesuai, di container tanpa jaringan. Status tahap A tetap parsial sampai probe nyata dan uji silang site tercatat.

Checkpoint `0720c6c`: [acceptance binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51505416480/job/159173812055) lulus 6 pemeriksaan dengan SHA-256 yang cocok; [Rust/Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51505424187), Windows dan Android lulus. Probe berikutnya mengaudit dua CA dan dua UUID. Belum ada implementasi CA atau receiver HWMonitoring.

Checkpoint `bc339a0`: [uji binary silang site](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506405639/job/159177047007) lulus sebagai audit; sertifikat klien silang site diterima oleh trust store agen upstream. [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506411296), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506405704), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506411286) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506411291) lulus. Tahap A selesai, isolasi H belum lulus. Mulai tahap B dengan modul CA offline Rust: generasi per site, pin, pemeriksaan izin dan kecocokan kunci, restore serta staging rotasi. CI perubahan baru masih menunggu; belum ada receiver aktif atau pergantian trust. Rincian dan batas hasil di [roadmap mTLS](AGENT-MTLS-ROADMAP.md).

Checkpoint `f7c964b`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514349545/job/159203021196) dan [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514356551) gagal kompilasi E0639 karena `CertificateParams` non-exhaustive di rcgen 0.13.2; lockfile dan format telah diterima. [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514356606) serta [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514356545) lulus. Perbaikan memakai konstruktor `CertificateParams::new` dan pengaturan field publik, tanpa mengubah kontrak CA. CI ulang diperlukan.

Checkpoint `fae76a4`: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514922100/job/159204870236), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514915253), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514922096) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51514922106) lulus. Dua unit test CA lulus. Tahap B dilanjutkan dengan penerbitan peran receiver/poller offline, verifikasi root publik tanpa kunci CA, uji pin/peran/site/SAN dan rotasi staged. CI perubahan baru menunggu; tahap B belum ditutup dan receiver belum aktif.

Checkpoint `6638331`: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51521790539), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51521785088/job/159227088514), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51521790600) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51521790733) lulus. Tiga unit test CA, termasuk `local_leaf_roles_pins_and_restore`, lulus. Receiver/poller offline dapat diterbitkan dan diverifikasi; belum diaktifkan.

Tahap B/C berikutnya: signer CSR offline dengan validasi proof-of-possession RSA 4096 serta UUID dan profil leaf tetap; public fixture valid dan negatif. CI masih menunggu. Belum ada alur registrasi/token atomik, receiver atau pull native. Tahap B tetap parsial hingga pemeriksaan lengkap dan pencatatan bukti.

Checkpoint `cd8e3a8`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51523428551/job/159232393057) dan [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51523437027) gagal pada `cargo fmt --all -- --check`; kompilasi dan uji CSR belum berjalan. [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51523436850) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51523436904) lulus. Lima hunk format yang dilaporkan rustfmt diterapkan tanpa perubahan logika. Perlu CI ulang sebelum tahap berikutnya.

Checkpoint `893a219`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51530967762/job/159256953545) dan [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51530976780) gagal pada pemeriksa paket yang melarang semua berkas `.pem` tracked. Format, Clippy, 29 unit test (termasuk `agent_csr_proof_uuid_role_and_site_pin`) dan probe wire sintetis lulus pada push. [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51530976794) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51530976784) lulus. OpenSSL offline mengonfirmasi tiga fixture hanyalah CSR publik dengan signature valid, termasuk RSA 2048 dan extension request CA:TRUE untuk uji negatif. Gunakan ekstensi `.csr` sesuai jenis datanya; pemeriksa tetap melarang `.pem`, `.key` dan jenis kunci lain, serta memeriksa format CSR tunggal tanpa blok tambahan. CI ulang masih diperlukan; tahap C belum aktif.

Checkpoint `e9ed63d`: [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51532320649/job/159261331465), [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51532331715), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51532331863) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51532332092) lulus. Format, Clippy, 29 unit test, profil CSR RSA 4096, fixture wire dan pemeriksa paket 0.3.0 lulus. Tahap B diterima untuk provisioning dan restore offline; rotasi trust aktif dan pemulihan instalasi tetap terbuka pada E dan gerbang rilis.

### Tahap C: transaksi registrasi internal

Migrasi 28 menambahkan `agent_enrollments` dan `agent_registrations`. Belum ada endpoint, listener atau perubahan transport. Fungsi stage hanya untuk pemanggil internal yang kelak harus berotorisasi Admin; site, host, revision, status enabled, mode pull/hybrid dan pin CA divalidasi. Token acak dari dua UUID CSPRNG (244 bit acak) dikembalikan sekali, hanya SHA-256 disimpan, TTL 1–900 detik. Token pengganti membatalkan token lama. Fungsi consume menerima digest dan sertifikat DER publik yang sudah diperiksa signer tepercaya, bukan DER dari klien langsung. UUID v4 unik global, fingerprint leaf dihitung DB, satu identitas per host. Lock host dan transaksi insert/delete menghindari konsumsi token pada konflik; kedaluwarsa diperiksa kembali setelah kemungkinan wait pada unique index. Hak EXECUTE fungsi dicabut dari PUBLIC. Kunci privat tetap di penyimpanan PKI lokal.

Uji PostgreSQL sementara menggunakan marker DER sintetis di lapisan transaksi (profil kriptografi diuji terpisah), token salah/site silang, rotasi token, TTL, revision lama, replay, dua konsumen satu host serta UUID sama dari dua site. Restore kandidat membandingkan checksum kedua tabel, menghapus semua token enrollment dari salinan sebelum startup, mempertahankan identitas dan memeriksa sumber tidak berubah. Pemulihan operasional wajib membatalkan token enrollment sebelum mengaktifkan receiver agar snapshot lama tidak menghidupkan token yang sudah digunakan. Sintaks Python diperiksa lokal; migrasi, race dan restore menunggu Actions karena PostgreSQL/Rust tidak tersedia di workspace. Receiver HTTPS, token melalui HTTP, rate limit, audit serta penerimaan binary agen asli masih terbuka.

Checkpoint `4d37ff4`: [isolated-benchmark PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51541393065/job/159290930245) lulus, termasuk `PASS agent enrollment: bound digest, TTL, revision, replacement, replay, same-host and cross-site UUID races` dan `PASS restored agent identities preserved and enrollment tokens cleared`. [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51541393054) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51541393105) lulus. [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51541386431/job/159290910331) dan [job test PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51541393065/job/159290929805) gagal hanya pada pemeriksaan rustfmt untuk blok migrasi; format persis dari log diterapkan tanpa perubahan logika. Perlu seluruh Actions lulus kembali sebelum integrasi receiver.

## Checkpoint autentikasi kandidat · 25 Desember 2026

Pada PR #36, mTLS A–H sudah memiliki bukti [lab dua site dengan binary agen asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51613197889/job/159530330336). Auth `f9db71e` menambahkan bukti Google OIDC dan TOTP pada empat keadaan toggle serta pemulihan akses Admin dari salinan PostgreSQL sintetis. Toggle tetap default OFF dan paket versi 0.3.0. Lihat [roadmap autentikasi](AGENT-MTLS-ROADMAP.md) dan [Actions](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51709437804/job/159849817257).

Gerbang v3.2–v20 yang masih terbuka mengikuti [UPGRADE2.md](UPGRADE2.md). Penerimaan berikutnya membutuhkan runner sintetis berumur lebih dari 24 jam untuk 10.000 host kontinu, mesin lab Ubuntu dan OMV untuk uji pemulihan penuh, dan pembandingan alur dengan Checkmk Ultimate. Hasil PostgreSQL ini memeriksa pemulihan data autentikasi serta akses Admin pada salinan basis data.


## Pembaruan gerbang v10 dan v19–v20 · 26 Desember 2026

- [Kandidat 4b828b9](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51939970254/job/160588061142) lulus lima workflow. Profil pendek mencapai 10.000 host, 200.000 layanan, p95 daftar host 15,012 ms, filter 5,261 ms dan visibilitas 684,242 ms pada runner 4 CPU logis. Semua sasaran p95 profil terpenuhi. Pemeriksaan pemulihan PostgreSQL mencakup 32 tabel, 11 sequence, antrean dan sesi/token salinan.
- [Job test 85566e3](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51940849881/job/160590822692) lulus pembuktian restart, checksum konfigurasi privat dan volume TLS, pemulihan ke volume database baru, CA tetap, HTTPS loopback dan pembacaan dashboard sebelum ingest ulang. Waktu pemulihan Compose 11 detik. Job benchmark pada percobaan pertama gagal ketika proses SNMP sintetis berhenti saat startup, sebelum batas kapasitas diukur ulang.
- Uji v9 dan seluruh endurance 24 jam ditunda atas instruksi pemilik, bukan ditandai lulus. VM Ubuntu/OMV, pemeriksaan operator, paritas Ultimate dan keputusan rilis masih terbuka. Paket tetap 0.3.0; PR #36 kandidat saja. Tidak ada tindakan terhadap produksi.

- [Pengulangan job benchmark 85566e3](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51940849881/job/160593299000) lulus; semua lima workflow hijau. Uji rollback image berbeda disiapkan berikutnya.

- [CI ab3fd54](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51942477396/job/160595938519) lulus seluruh lima workflow termasuk rollback ke image baseline a302e34 menggunakan database pra-upgrade pada volume baru (9 detik), restore konfigurasi/TLS (10 detik) dan sumber migrasi tetap. Ini pemulihan Compose sintetis; pemulihan VM dan persetujuan operator tetap terbuka.

## Penguatan failover PostgreSQL v20 · 27 Desember 2026

Checkpoint [28aef1e](https://github.com/Dot-Dodik/HWMonitoring/commit/28aef1e7f1b9a60f1e817bc7609c3ebb920f1de2c0ecc441b595dca1e8011738) lulus lima workflow. [Uji skala HTTP](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52104987458/job/161114552156) lulus dengan 10.000 laporan di atas 21.600.000 observasi seed SQL, total 21.630.000, ingest p95 4,862 ms, visibilitas p95 147,583 ms, dashboard p95 72,212 ms dan audit akhir 0,923 detik. [Pengulangan isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52104987458/job/161117491724) lulus setelah startup standby PostgreSQL gagal pada percobaan awal. Penyebab awal tidak dapat dipastikan karena log startup tidak tersedia.

Uji failover sekarang memilih tiga port loopback berbeda, memeriksa direktori data cluster terautentikasi, menunggu replay hingga LSN target, lalu membandingkan digest SHA-256 seluruh sampel sebelum/sesudah promosi dan sampel lama setelah ingest baru. Jika gagal, tahap dan maksimum 60 baris dari tiap log fixture ditampilkan dengan kredensial acak disamarkan. Jika cluster tidak dapat dihentikan, direktori privat tidak dihapus. Pemeriksaan sintaks dan simulasi kegagalan startup dengan perintah tiruan lulus lokal; uji PostgreSQL sesungguhnya menunggu Actions. Ini memperkuat bukti promosi yang direncanakan, bukan RPO/RTO produksi, endurance 24 jam atau pemulihan VM Ubuntu/OMV.

## Penghentian PostgreSQL tidak bersih · 27 Desember 2026

Checkpoint [9299d73](https://github.com/Dot-Dodik/HWMonitoring/commit/9299d736db09b4319e5804e0b585e838bd2ada6265320ee4788eeb5c973692cc) lulus lima workflow. [Isolated benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52112073883/job/161137200376) membuktikan kesamaan digest sampel setelah replay dan promosi, pemulihan 32 tabel dalam 4,20 detik pada fixture, serta smoke 100 host dan 900 sampel dengan `binary_checked=true`, `endurance_24h=false`.

Perluasan `scripts/test-db-failover.sh` melakukan satu ingest deterministik (CPU 17, Memory 28, Filesystem / 39), memeriksa HTTP 204 dan status dashboard, lalu menghentikan cluster hasil promosi dengan mode immediate. Pastikan kontrol cluster belum berstatus shutdown bersih, proses API lama berhenti, cluster restart sebagai primary, waktu startup berubah, dan jumlah serta digest seluruh sampel tetap. Baca tiga nilai lama melalui API sebelum ingest ulang, lalu kirim satu laporan baru dan cocokkan tiga sampel tambahan serta digest sampel lama. Catat waktu monotonic sampai database dan HTTP terverifikasi; pengujian ini bukan pengukuran RTO mesin atau simulasi kehilangan daya. Uji shell, fixture monotonic dan stub HTTP loopback (termasuk nilai salah dan pembacaan tanpa resend) lulus lokal; PostgreSQL aktual menunggu CI. Runner endurance 24 jam dan VM Ubuntu/OMV tetap belum tersedia.

## Rentang tanggal statistik v18 · 27 Desember 2026

[CI d61668c](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52119045079/job/161159393315) lulus uji pemulihan PostgreSQL tidak bersih (9 sampel utuh, 12 setelah laporan baru), restore 32 tabel dan smoke dengan binary cocok. Gerbang endurance kontinu masih belum lulus.

Statistik metrik XLSX satu host menerima rentang tanggal UTC inklusif maksimum 31 tanggal, dengan batas waktu eksklusif pada tengah malam berikutnya dan data masa depan dikecualikan. Bucket arsip penuh termasuk untuk rentang satu hari; Last tetap sampel mentah. API menolak konflik preset, tanggal kurang/invalid dan cakupan selain statistik/kejadian. Form menonaktifkan preset saat tanggal diisi. Uji sintaks lokal lulus, pengujian API dan UI menunggu CI. Tidak ada klaim kesetaraan AddOn/Ultimate atau kesiapan produksi.

## Rentang tanggal matriks v18 · 27 Desember 2026

[CI b95c1a7](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52127538412) lulus lima workflow. Perluasan matriks menerima 1–31 tanggal UTC selesai, resolusi harian, rata-rata berbobot dan celah kosong; tanggal berjalan/masa depan ditolak. Cakupan grafik mencatat tanggal dan resolusi. Preset serta workbook gabungan tetap. Fixture API/DOM ditambahkan; sintaks lokal lulus, integrasi menunggu CI. Endurance v9, VM Ubuntu/OMV dan paritas masih terbuka.

## SLA kalender v18 · 28 Desember 2026

[CI 6e10cea](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52135217237) lulus lima workflow. SLA host/layanan menerima 1–31 tanggal UTC selesai, memakai histori mentah, durasi terpotong di batas periode, maintenance tanpa penghitungan ganda, dan persentase kosong saat cakupan nol. Metadata tanggal dan durasi disertakan. Fixture API/DOM ditambahkan; integrasi menunggu CI. Endurance v9 dan pemulihan VM tetap terbuka.

## Profil Chrome 200.000 layanan v19 · 28 Desember 2026

[CI d7f50a3](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52141232561) lulus lima workflow, termasuk SLA kalender. Fokus menurut instruksi pemilik adalah v19/v20. Fixture Chrome memperluas distribusi 10.000 host menjadi 200.000 layanan campuran dan memisahkan latensi API, render serta waktu interaksi termasuk debounce. Kriteria daftar/filter/render diuji; waktu interaksi dilaporkan. Eksekusi CI menunggu. Endurance v9 serta pemulihan VM Ubuntu/OMV belum lulus.

## Integritas restore Compose v20 · 28 Desember 2026

[CI 11804be](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52142763820/job/161235328195) lulus uji 10.000 host / 200.000 layanan Chrome dengan semua ambang API/render. Perluasan restore Compose menguji penolakan backup rusak, digest sampel identik, ID image container yang berjalan, nilai API tanpa resend serta waktu monotonic DB/TLS/HTTP. Sintaks dan fixture lokal lulus, Compose aktual menunggu CI. Bukan bukti pemulihan VM atau endurance.

## Ingest bersamaan dengan Chrome v19 · 28 Desember 2026

[CI 4912370](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52144411746/job/161240543894) lulus lima workflow, termasuk restore Compose dengan checksum, digest, image dan nilai API tepat. Perluasan Chrome menjalankan delapan penulis pada site sintetis terpisah; semua 24 permintaan daftar/filter wajib overlap dengan ingest 204, lalu inventaris dan nilai sampel diaudit per host/layanan, termasuk histori dan nilai aktif. Sintaks dan fixture audit lokal lulus; integrasi menunggu CI. Belum endurance, bukan bukti VM atau produksi.

## Pembuktian tulis setelah rollback v20 · 28 Desember 2026

[CI 0eb4fad](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52150402892/job/161259750646) lulus kelima workflow; 24/24 permintaan API browser overlap, 13.837 ingest 204 dan 41.511 sampel terverifikasi pada fixture pendek. Perluasan rollback menilai nilai dashboard eksak, digest histori awal sebelum/sesudah migrasi dan setelah restore, tiga sampel baru pada salinan baseline, ketiadaan data pasca-backup di salinan, dan sumber migrasi tetap utuh. Waktu DB/read/write dicatat monotonic. Fixture lokal lulus; Compose menunggu CI. Bukan bukti RPO/RTO mesin, VM Ubuntu/OMV atau endurance 24 jam.

## Audit isi setiap layanan pada profil campuran v19 · 28 Desember 2026

[CI e8ba136](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52155608383) lulus lima workflow. Rollback Compose lulus pembacaan dan penulisan dengan digest baseline utuh; Chrome 24/24 overlap, 23.705 laporan/71.115 sampel. Profil campuran 1.000/5.000/10.000/10.000 host sekarang memakai timestamp berbeda tiap tahap, triplet metrik unik per host, pemeriksaan SQL identitas dan nilai tiap layanan, serta digest histori lama tanpa perubahan. Dua transaksi rollback-only menguji perubahan nilai dengan jumlah tetap. Lima sasaran p95 menjadi gerbang CI, XLSX tetap dilaporkan. Sintaks dan stub lokal lulus, integrasi menunggu Actions. Bukan endurance, VM fisik atau bukti paritas.

## Verifikasi HTTPS dan isolasi port setelah restore v20 · 28 Desember 2026

[CI 20d45fe](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52164114913) lulus lima workflow; seluruh 360.000 sampel baru (empat profil pendek) dan digest histori lulus, dua perubahan nilai dengan jumlah tetap terdeteksi. Uji Compose sekarang memeriksa binding aktual hanya loopback gateway, trust anchor arsip, penolakan CA tak dipercaya, 401 tanpa/invalid/token agen, serta admin HTTPS dengan tiga nilai asli sebelum backup, setelah restart dan setelah restore. Pengukuran keamanan HTTPS dipisahkan dari pembacaan HTTP internal. Fixture TLS lokal dan port lulus; integrasi Caddy menunggu CI. Bukan pemulihan VM, pengujian jaringan fisik, paritas atau endurance.

## Render Services status-filter v19 · 28 Desember 2026

[CI 149ef25](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52170439274) lulus lima workflow, termasuk HTTPS sumber/restart/restore, 401 token salah/agen, isolasi port dan digest. Chrome kini diperluas dengan enam paginasi CRIT serta delapan perubahan filter Services pada fixture 10.000 host/200.000 layanan, oracle identitas/nilai/hasil dan tombol Viewer; semua 14 API wajib overlap dengan ingest 204 pada site sintetis terpisah. Fase All Hosts 24/24 tetap independen. Sintaks dan fixture lokal lulus, Chrome aktual menunggu Actions. Bukan NOC skala penuh, VM atau endurance.

Koreksi [CI 0413ee3](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52178336853): browser Services lulus 14/14 overlap, 15.555 laporan/46.665 sampel, p95 API daftar/filter 433,3/509,6 ms. Benchmark 200.000 layanan gagal pencarian persis 1.054,583 ms >1.000 ms. Optimasi SQL ringkasan GROUPING SETS dan scoped NOT MATERIALIZED mempertahankan snapshot serta kontrak hasil; tambahkan cek ringkasan tak terpengaruh filter di Chrome. Model lokal lulus, integrasi dan kinerja menunggu Actions. Tidak mengubah ambang.

## Kinerja NOC v19 · 28 Desember 2026

[CI 16c6f54](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52179787319) lulus lima workflow, termasuk gerbang benchmark pencarian persis (830,131 ms) dan dashboard (506,752 ms) pada 200.000 layanan, serta Chrome All Hosts 24/24 dan Services 14/14 overlap. Tambahan NOC: empat paginasi, sembilan filter dengan oracle urutan, fokus, ringkasan, Viewer dan hasil kosong; site penulis ketiga dengan audit penuh dan ambang p95 tetap. Sintaks dan oracle lokal lulus; integrasi menunggu CI. v9 kontinu, pemulihan VM dan paritas masih terbuka.

[CI 9d40249](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52184865191) gagal batas keselamatan penulis pada NOC; host dan Services 24/24 dan 14/14 overlap lulus, benchmark serta workflow lainnya lulus. Optimasi SQL agregasi kecocokan host, fokus 50 kartu, hardware subset; perbaiki diagnostik cleanup. Model lokal lulus, CI ulang menunggu. Ambang tidak dilonggarkan.

## Sesi HTTPS pada pemulihan Compose v20 · 28 Desember 2026

[CI 0b0fba5](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52186330606) lulus lima workflow, NOC 13/13 overlap dan 36.552 sampel terverifikasi; p95 API daftar/filter 426,9/577 ms. v20 memperluas pemulihan Compose dengan akun lokal dan dua sesi yang dibuat via HTTPS; sesi tercabut sebelum backup tetap ditolak, sesi aktif bisa dipulihkan lalu dicabut di salinan bersama sesi baru hasil login password arsip. Cek ulang sumber setelah salinan dihapus, wajib mempertahankan sesi semula serta digest kredensial/sampel. Sintaks dan model transport lokal lulus; integrasi menunggu CI. Bukan pemulihan VM, paritas atau endurance.

## Audit XLSX saat ingest v19 · 28 Desember 2026

[CI 833af18](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52192059719) lulus lima workflow, termasuk restore/pencabutan sesi salinan 14,201 detik dan digest sumber tetap. Perluasan benchmark memilih host dari setiap gelombang aktif; profil terakhir 5×10 + 15×30 = 500 layanan tepat, uji HTTP 413 di 510. Oracle memeriksa identitas/nilai/status/unit, metadata cakupan, lembar SLA dan konsistensi penyebut/durasi serta cakupan kejadian. Semua 20 jendela XLSX per profil harus overlap dengan ingest 204; ambang lama tetap, XLSX dilaporkan. Dua unit test lokal (sembilan mutasi negatif) lulus, benchmark nyata menunggu CI. Bukan bukti paritas, visual Excel, VM atau endurance.

## Antrean dan sequence pemulihan Compose v20 · 28 Desember 2026

[CI a249885](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52199428795) lulus lima workflow, 80/80 workbook overlap ingest, 22.000 baris layanan, p95 ekspor 500 layanan 779,380 ms. v20 menambahkan enam pekerjaan antrean sintetis (overdue/delivered/failed), digest antrean dan Cardbook, perbandingan last_value/is_called sequence dengan gap ID, ingest 204 lewat HTTPS salinan dan tiga sampel baru dengan ID melampaui high-water, serta pembuktian sumber tidak berubah. Pengiriman dinonaktifkan. Sintaks dan oracle lokal lulus, integrasi menunggu CI. VM/operator, v9 kontinu dan paritas tetap terbuka.

## Gangguan transport v19 · 28 Desember 2026

[CI 841a37c](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52206018647) lulus lima workflow; restore Compose sampai tulis terverifikasi 15,627 detik, antrean dan sequence dengan gap tetap, sumber tidak berubah. Tambahkan relay loopback untuk 1.000 host: 500 permintaan diblokir dan 500 respons 204 dibuang, seluruh 1.000 tidak menerima ACK. Setelah transport pulih, laporan terbaru dan dua replay histori wajib menghasilkan 6.000 sampel unik dengan nilai/identitas/timestamp benar tanpa mengubah histori committed dan keadaan aktif/ACK. Sintaks dan backend palsu lokal lulus; integrasi menunggu CI. Bukan spool agen, gangguan fisik, VM/operator, paritas atau endurance v9.

## Pemulihan Compose inventaris 10.000 host v20 · 28 Desember 2026

[CI 3cff747](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52213400335) lulus lima workflow setelah retry; transport benchmark lulus 1.000 ACK hilang dan 6.000 sampel unik. NOC awal 1.200,5 ms gagal, ulang 509,8 ms tanpa perubahan runtime/ambang; variasi belum terselesaikan. Tambahkan fixture SQL 10.000 host/100.000 layanan/300.000 sampel pada Compose, oracle identitas/nilai/timestamp/SHA-256 sebelum backup, restart, restore, tulis salinan dan sumber; HTTPS memeriksa total serta nilai host batas. Catat waktu pg_dump, ukuran arsip dan waktu recovery dengan audit. Sintaks dan wrapper oracle lokal lulus, integrasi menunggu CI. VM/operator, v9 dan paritas tetap terbuka.

## Konsolidasi ringkasan NOC v19 · 28 Desember 2026

[CI 023d5a3](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52220410736) lulus lima workflow; restore Compose skala 10.000 host/100.000 layanan/300.000 sampel fixture SQL hingga tulis/audit 47,594 detik. NOC filter p95 932,6 ms mendekati 1.000 ms. Optimasi NOC GROUPING SETS menggabungkan agregat host dan distribusi state, mempertahankan ringkasan site, pencarian/ACK dan fokus hardware. Tambah diagnostik API per kasus sintetis. Model 192 kombinasi lokal lulus, gerbang CI menunggu. Ambang, v9 kontinu, VM/operator dan paritas tetap terbuka.

## Ringkasan dashboard dan pencarian persis v19 · 28 Desember 2026

[CI 69518f1](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52222194550) NOC lulus 13/13 overlap, p95 API 343,8/495 ms, restore Compose skala 40,981 detik; benchmark exact_search 1.097,208 ms melewati 1.000 ms, 4/5 workflow. Agregasikan check aktif per host/state sebelum join enabled dan gunakan grup bersama untuk total/stale/pending dan distribusi state tanpa mengubah jalur filter. Model 180 profil lokal lulus, CI ulang menunggu; batas tidak berubah.

## Koreksi pencatatan peak RSS v9/v19 · 28 Desember 2026

[CI b776971](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52223890755) benchmark exact_search 697,510 ms, semua lima gerbang kapasitas lulus; NOC 13/13 overlap dan restore skala 41,747 detik lulus. Verifier smoke gagal karena VmHWM 9.972→9.960 KiB, 4/5 workflow. Producer mencatat raw VmHWM/VmRSS dan peak kumulatif observasi, verifier wajib menghitung ulang persis untuk marker observed-peak-v1. 18 unit test lokal lulus; smoke baru menunggu CI. Tidak mengedit log gagal atau melonggarkan gerbang kontinuitas, binary, storage, jumlah sampel, 24 jam.

## Pemulihan autentikasi TOTP aktif v20 · 28 Desember 2026

[CI c2aee6a](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52225669097) lulus lima workflow; restore Compose skala fixture 10.000 host hingga tulis/audit 44,985 detik, exact_search p95 812,598 ms, NOC 652,6 ms dan 13 overlap; smoke memverifikasi binary tetapi bukan endurance. Tambah uji enrollment TOTP melalui HTTPS lab, toggle TOTP ON/Google OFF, sesi terikat revisi, restore faktor terenkripsi dengan storage key arsip, kode TOTP dan recovery sekali pakai, penolakan replay/token statis, dan digest autentikasi sumber tidak berubah. Sintaks dan enam vektor TOTP RFC 6238 lulus lokal; integrasi menunggu CI. Bukan aktivasi produksi, Google nyata, VM/operator, paritas atau endurance 24 jam.

## Gangguan kunci penyimpanan TOTP v20 · 28 Desember 2026

[CI e57270a](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52228969397) lulus lima workflow. Restore Compose fleet fixture dengan TOTP aktif hingga tulis/audit 44,965 detik, replay ditolak, sumber utuh; exact_search p95 946,968 ms di 200.000 layanan. Smoke 100 host/3 putaran, binary terverifikasi, bukan endurance. Tambah injeksi kunci storage TOTP salah yang valid secara format hanya pada salinan lab; TOTP 503, password saja 428, recovery yang telah dipakai 401, recovery baru tetap berfungsi sekali sebagai faktor independen. Setelah mengembalikan kunci arsip, bukti replay lintas restart, digest faktor/kebijakan/sesi dan limit, nilai fleet serta sumber tetap diverifikasi. Pisahkan waktu injeksi dari waktu recovery. Sintaks dan mock alur lokal lulus, integrasi menunggu CI; bukan Google nyata, VM/operator, paritas atau v9 kontinu.

## Simulasi kegagalan penyimpanan serentak v19 · 28 Desember 2026

[CI 0e4f7a0](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52235113388) lulus lima workflow. Salinan restore menolak TOTP salah-kunci (503) dan recovery replay, recovery independen sekali pakai, kunci arsip memulihkan login, sumber utuh; 82,082 detik sampai tulis/audit termasuk injeksi 32,783 detik. Exact_search p95 530,569 ms pada 200.000 layanan. Perluas uji storage SQLSTATE 53100 dari satu host ke 1.000 host (500 sudah terdaftar, 500 baru), delapan client; 1.000 HTTP 503, rollback atomik termasuk histori, host/check, event dan antrean, baca dashboard tetap tersedia. Setelah pelepasan fault, 1.000 report terkini dan dua replay per host harus menghasilkan 7.500 sampel unik dari baseline 500 host, nilai historis/aktif/ACK terjaga. Sintaks, stub HTTP loopback dan mock oracle lulus lokal, integrasi menunggu CI. Bukan disk fisik penuh, spool agen, VM/operator, paritas atau endurance 24 jam.

## Perbaikan kesiapan worker CI v19 · 28 Desember 2026

[CI e825149](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52271068057) 4/5 workflow lulus. [isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52271068057/job/161647945809) berhenti di test-workers.sh dengan relation monitored_hosts belum ada, sebelum skenario storage fleet baru dijalankan. Ganti tidur tetap dengan port loopback sementara, verifikasi proses hidup, schema termigrasi, healthz dan listener pull sebelum fixture SQL; tunggu registrasi/poll serta failover dengan batas waktu, tolak duplikasi/kegagalan. Sintaks dan mock registrasi tertunda/duplikasi/gagal lulus lokal; CI ulang diperlukan, gerbang tidak dilonggarkan.

## Audit skema pemulihan v20 · 28 Desember 2026

[CI 8264613](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52273317907) lulus lima workflow, readiness worker dan failover pulih; storage 1.000 HTTP 503, 1.000 recovery/2.000 replay, 7.500 sampel unik, p95 recovery 6,673 ms, replay/audit 2,326 detik; exact_search p95 936,952 ms pada 200.000 layanan. Compose tautan di atas lulus TOTP salah-kunci/recovery, 68,618 detik hingga tulis/audit termasuk injeksi 31,23 detik. Tambah hash pg_dump schema-only lengkap dengan owner/ACL, hanya nonce restrict/unrestrict dinormalisasi, cek sebelum backup, restart, restore, tulis dan sumber; injeksi indeks tambahan pada salinan harus ditolak lalu dihapus. Self-test normalisasi, drift dan dump terpotong serta sintaks lulus lokal; integrasi menunggu CI. Tidak mencakup role global/VM, operator, paritas atau endurance 24 jam.

## Gangguan penyimpanan skala 10.000 host v19 · 28 Desember 2026

[CI e9044c4](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52276257787) lulus lima workflow. Audit schema/owner/ACL restore dan deteksi indeks tambahan lulus, sumber utuh; restore fixture 82,681 detik termasuk injeksi TOTP 32,507 detik dan probe indeks 0,706 detik. Storage 1.000 host lulus (7.500 sampel), exact_search p95 937,511 ms pada 200.000 layanan. Pertahankan profil 1.000 dan tambah cluster terpisah 10.000 laporan tertolak (5.000 host lama/5.000 baru, delapan client), recovery 10.000 dan replay dua kali; target 75.000 sampel unik. Hash seluruh baris host/check/event/notifikasi/antrean, bukan hanya jumlah, catat SHA binary proses dan ukuran DB. Sintaks, stub host 9999 dan mock digest/oracle lulus lokal; integrasi menunggu CI. Bukan disk fisik penuh, spool agen, VM/operator, paritas atau endurance 24 jam.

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

### Pull LAN v19–v20 · 30 Desember 2026

Checkpoint `6adc82c626b34d6f940ed89680a49e4624e74e99c163f95755ed933cc1784820` lulus enam workflow push dan PR, termasuk [Rust/Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52720814935), [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52720814873) dan [registrasi agen terpin](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52720805347/job/163165813046). Tiga uji tanpa jaringan mencakup registrasi, IPv4 privat, pencabutan dan pemulihan dua site. [Audit terpisah](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506405639/job/159177047007) mencatat penerimaan sertifikat lintas site. Isolasi kepercayaan di agen tetap terbuka. SLA kalender v18 telah lulus pada d7f50a3.

Dialog identitas kini menjelaskan batas lab sebelum registrasi dan urutan Rescan serta Accept All setelah terdaftar. Bersihkan token saat batas 300 detik tercapai, saat pemeriksaan status gagal atau ketika status tidak lagi pending, termasuk bila registrasi selesai sebelum respons GET. Uji lokal Node dengan DOM sintetis dan waktu tersimulasi lulus. Uji dashboard terintegrasi menunggu CI commit ini. Tidak ada bukti baru untuk produksi, VM, paritas Ultimate atau endurance 24 jam.

### Pull LAN v19–v20 · kepemilikan jaringan lab · 30 Desember 2026

[HEAD sebelumnya](https://github.com/Dot-Dodik/HWMonitoring/commit/6ad2d7a1d93aedba972dc78811d00bb8e4fbc17bd9b0b594736c0635603b9a3e) `6ad2d7a1d93aedba972dc78811d00bb8e4fbc17bd9b0b594736c0635603b9a3e` lulus lima workflow termasuk [Rust dan Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52725903663) dan [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52725903575). Tidak ada bukti baru mengenai isolasi sertifikat antar-site.

Untuk lab sintetis dengan overlay dari `scripts/render-pull-lan.py`, gunakan `python3 scripts/omv-lab-owner.py existing-pull "$(git rev-parse --short=12 HEAD)"` sebelum operasi Compose dengan overlay yang sama. Kedua profil bridge dan IPvlan menyertakan label pemilik pada jaringan pull_lan. Pemeriksaan dasar existing tetap menolak jaringan tambahan agar profil dasar tidak mengganti server Pull secara tidak sengaja. Pemeriksaan khusus menolak jaringan lama tanpa label, identitas lain, nama duplikat dan resource asing. Jangan mengambil alih jaringan tanpa bukti kepemilikan.

Dua belas uji metadata Docker sintetis dan pemeriksaan generator kedua profil lulus lokal, termasuk penolakan target di luar LAN. Pengujian model Compose gabungan menunggu Actions. Tidak ada pengujian di produksi, bukti paritas Ultimate atau perubahan status endurance v9.

### Pull LAN v19–v20 · pratinjau izin · 30 Desember 2026

Checkpoint `f5f77f654eca0b28065bb1fe9882bff492e57f82ea3f2357411f977920d7854d` lulus lima workflow, termasuk [Rust dan Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52754122729) serta [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52754122689). Pratinjau Add Host menandai site, IPv4 dan port yang tidak sesuai dengan izin dinamis. Respons kebijakan yang terlambat memperbarui petunjuk tanpa mengubah port di balik pratinjau. Server tetap memeriksa pemetaan statis dan izin saat menyimpan. Push eksplisit tidak menampilkan petunjuk Pull.

Simulasi Node lokal mencakup respons tertunda, perubahan mode eksplisit dan 2.304 kombinasi alamat IPv4 dengan prefiks /24 sampai /32. Pengujian dashboard terintegrasi menunggu CI. Belum ada bukti baru untuk isolasi sertifikat antar-site, VM, paritas Ultimate atau endurance 24 jam.

### Pull LAN v19–v20 · bukti isolasi mTLS dua site · 30 Desember 2026

Checkpoint `2d9f18d6b6d8bc537d2cd516de828dcde9192f4f920cfc91540eb54986527262` lulus lima workflow, termasuk [Rust dan Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52765368387) dan [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52765368308). [Audit terdahulu](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51506405639/job/159177047007) mencatat penerimaan silang di kedua arah untuk binary SHA-256 `0c9373547c6d6510abb2584ec1934e566f766a6d74aee3fc2edf9ef7e889441f`. Isolasi agen ini tetap belum lulus.

Di kontainer lab Linux tanpa jaringan eksternal, non-root, rootfs read-only, gunakan `python3 tests/test-cmkagent-binary.py BINARY EXPECTED_SHA256 --require-site-isolation` dengan SHA yang dikunci sebelum eksekusi. Mode audit lama tetap tersedia tanpa opsi tersebut. Hanya terima bukti dari mode ketat dengan status keluar nol, digest sesuai, `authorized_before_and_after=true` dan `site_isolation_verified=true`. Kedua arah harus menerima alert TLS unknown CA dari peer untuk sertifikat lintas site. EOF, kesalahan verifikasi lokal, data parsial atau matriks tidak lengkap tidak membuktikan isolasi.

Uji lokal menggunakan socketpair dan dua CA sintetis. Tiga putaran self-test membedakan trust store terpisah dan gabungan. Uji keluaran mencakup 18 kombinasi mode dan hasil serta matriks tidak lengkap. Lingkungan lokal menolak peluncuran binary karena tidak memenuhi syarat isolasi. Tidak ada verifikasi baru terhadap binary asli, produksi, VM, Ultimate atau endurance v9.

### Pull LAN v19–v20 · verifikasi tujuan registrasi · 30 Desember 2026

Checkpoint `bb13989b32f6eb13a7360ed145c47bbd9bb7b0ef98871b05a3af37a91c8bc9eb` lulus enam workflow, termasuk [Rust/Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52774501088) dan [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52774501212). [Audit binary](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52774492367/job/163347409123) untuk SHA-256 `0c9373547c6d6510abb2584ec1934e566f766a6d74aee3fc2edf9ef7e889441f` menghasilkan `site_isolation_verified=false`. Kedua arah menerima sertifikat lintas site. Audit ini memakai registri sintetis yang sudah diisi. Hasilnya tidak membuktikan registrasi langsung dua server atau isolasi agen.

Pada dialog Identitas agen mTLS, Admin dapat mencocokkan alamat receiver dan SHA-256 sertifikat receiver dengan konfirmasi agen sebelum menyetujui registrasi lab. Untuk bridge, gunakan alamat publikasi LAN yang dikonfigurasi. Pin sertifikat agen untuk pencabutan dan pemulihan tetap terpisah. Operator tidak menerima kedua field receiver. Pemeriksaan ini membantu memastikan tujuan registrasi saja. Hindari registrasi ganda pada agen dengan isolasi gagal.

Simulasi Node lokal lulus untuk peran, alamat, pembedaan pin, perubahan status dan pin tidak valid. Sintaks dashboard dan fixture Python diperiksa. Unit Rust, API dan Compose menunggu CI. Endurance v9 dan paritas VM/Ultimate tetap terbuka.

### Pull LAN v19–v20 · status identitas di Discovery · 30 Desember 2026

Checkpoint `727fcf4c1405000581404e281eaacebe260a19dcb0092c963db53db1bdeb9821` lulus enam workflow termasuk [Rust/Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52785972242), [registrasi agen](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52785963404) dan [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52785972266).

Discovery menampilkan status identitas untuk Admin dan Operator pada host Pull dinamis aktif. Refresh membaca ulang status tanpa memicu polling. Status terdaftar tidak membuktikan laporan sudah masuk. Rescan mengikuti izin Operator pada API dan Accept All tetap untuk Admin. Viewer dan Push tidak mengirim permintaan tambahan untuk status mTLS. Simulasi Node lokal memeriksa peran, mode, status, error dan respons setelah panel dilepas. Integrasi dashboard menunggu Actions. Isolasi sertifikat silang pada binary terpin tetap gagal. Tidak ada perubahan pada mode host, agen, produksi, endurance v9 atau bukti paritas Ultimate.

### Pull LAN v19–v20 · konflik Accept All · 31 Desember 2026

Checkpoint `c213e9691739adebbc11a4f87276829263ee76602e774f34bd976db403b04555` lulus lima workflow, termasuk [Rust/Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52797391627) dan [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52797391575). Saat Accept All ditolak dengan HTTP 409, Discovery mengambil ulang daftar dan membuka tinjauan sambil mempertahankan pencarian serta filter. Persetujuan memerlukan klik baru. Respons terlambat tidak membuka kembali dialog yang telah diganti.

Simulasi DOM lokal lulus untuk satu pengiriman, konflik, pemuatan ulang dan cakupan layanan di luar filter. Sintaks JavaScript dan Python lulus. Fixture Compose menambahkan satu timestamp lama di antara layanan baru setelah Pull terjadwal dan Rescan, memeriksa penolakan atomik, lalu menyetujui snapshot baru. Eksekusi integrasi menunggu Actions. Tidak ada perubahan pada mode host atau versi paket. Isolasi dua site pada binary terpin tetap gagal. Endurance v9 dan paritas Ultimate tetap terbuka.

### Pull LAN v19–v20 · pemisahan Pull dan Push · 31 Desember 2026

Checkpoint `50df043c40c35b8859c1f32f5a90aebf5c5bf9a6286812f11f8e4945745b78b4` lulus lima workflow. [Log Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52808330677/job/163463315227) mengonfirmasi registrasi lintas kontainer, Pull terjadwal, Rescan, penolakan batch kedaluwarsa sebelum Accept All, perubahan alamat, penggantian server dan pencabutan. [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52808330547) juga lulus.

Fixture CI melakukan permintaan satu kali dari loopback kontainer server dengan kredensial agen sintetis. Sebelum registrasi, sesudah penggantian server dan setelah pencabutan, host Pull harus menolak ingest dan replay (409) serta inventaris (404). Mode, revisi dan endpoint harus tetap sama. Setelah pilihan Push eksplisit ketiga jalur harus menerima permintaan (204) dan data CPU serta inventaris harus terlihat. Push periodik pada agen tetap mati.

Pemeriksaan lokal sintaks Python dan shell serta simulasi respons dua mode lulus termasuk enam kasus status salah. Docker tidak tersedia lokal. Integrasi Compose menunggu Actions. Bukti ini tidak mencakup isolasi mTLS dua site, endurance v9, produksi atau paritas Ultimate.

### Pull LAN setelah jeda dan aktivasi kembali

Pada `3f88d87067503f15f6056f6b4bf0e9411199bb86e8c5512436550eaab338f770` kelima workflow lulus. [Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52818455444/job/163497827677) membuktikan penolakan Push di tiga tahap Pull dan penerimaan setelah admin memilih Push. [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52818455388) lulus.

Setelah jeda, sertifikat lama tetap tidak berlaku. Untuk target Pull dinamis aktif dengan site, hostname dan CA yang sama, admin dapat mengonfirmasi pencabutan dengan revisi host terkini, revisi lama dan sidik jari sertifikat. Token pengganti tetap memerlukan tindakan terpisah. Mode host tidak berubah otomatis.

Simulasi DOM, predikat SQL di SQLite dan pemeriksaan sintaks fixture Python serta JavaScript lulus lokal. Validasi Rust, PostgreSQL dan Compose menunggu Actions. Isolasi dua site mTLS, endurance v9 dan paritas Ultimate belum dibuktikan.

### Pull LAN v20 · agen pengganti setelah pencabutan · 31 Desember 2026

Enam workflow pada `d9dfc80856da092e2d04f1da85b92bec3b63673f2501392bb82c5f5ba3d9c355` lulus, termasuk [Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52829237337/job/163534385626) dan [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52829237326). Log Compose mengonfirmasi penolakan polling setelah jeda dan aktivasi kembali, pencabutan dengan dua revisi serta pin leaf, dan pemisahan Push.

Uji lanjutan mengganti hanya kontainer agen sintetis dengan tmpfs baru di IP yang sama setelah pencabutan. Token pengganti hanya diterbitkan untuk revisi dan pin yang sesuai. Permintaan pemulihan berulang harus ditolak. Setelah registrasi dengan verifikasi pin receiver, UUID dan pin leaf harus berubah. Pin lama tidak boleh mencabut identitas baru. Tanpa Rescan manual, waktu Agent_Status harus maju dan himpunan ID layanan aktif tetap sama sebelum pengujian pencabutan dan pilihan Push eksplisit. Push, pembaruan otomatis dan impor legacy agen tetap mati.

Sintaks shell dan Python serta simulasi lokal lulus. Simulasi mendeteksi penggunaan kembali UUID atau pin, hilangnya layanan aktif dan penerimaan permintaan pemulihan berulang. Eksekusi Docker/PostgreSQL dengan binary terpin menunggu Actions. Cakupan hanya satu site sintetis, belum membuktikan isolasi dua site, LAN fisik, endurance v9 atau paritas Ultimate.

### Pull LAN v19–v20 · port saran dan pemetaan hostname · 31 Desember 2026

Kelima workflow pada `edca57c726b3f31ec084b3c6c010dd2812d467b5b78049fe5f6a376ef884837e` lulus. [Log Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52838202126/job/163564799938) menunjukkan UUID dan pin leaf baru setelah penggantian agen, Pull terjadwal kembali dengan layanan aktif yang sama, pilihan Push eksplisit serta pemulihan TOTP. [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52838203123) lulus.

Add Host sebelumnya mewajibkan IPv4 ketika kebijakan otomatis mengisi port selain 6556. Jika IPv4 kosong dan port masih sesuai saran, formulir mengirim site dan hostname tanpa endpoint untuk diperiksa server. Port yang berbeda atau penyuntingan target dinamis tetap memerlukan IPv4. Penolakan 422 memungkinkan admin kembali mengisi IPv4 dan port. Otorisasi dan mode host tetap mengikuti aturan server.

Simulasi DOM lokal mereproduksi kegagalan sebelumnya dan lulus setelah perbaikan, termasuk pemeriksaan kedua payload. Sintaks JavaScript lulus. Uji dashboard lengkap menunggu Actions. Bukti satu site sintetis tidak mencakup isolasi mTLS dua site, produksi, endurance v9 atau paritas Ultimate.

### Pull LAN v19–v20 · kesiapan Rescan · 31 Desember 2026

Kelima workflow `6df39389d031e8472d2e2f2212293315fb5d067064caa535194e732db8b8507a` lulus. [Log Compose dan dashboard](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52848050670/job/163598382068) memverifikasi port saran untuk pemetaan hostname, registrasi agen, Pull terjadwal, Rescan, Accept All, penggantian agen dan pemulihan TOTP. [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52848050508) juga lulus.

Pada Discovery target Pull dinamis, tombol Rescan menunggu status mTLS registered. Admin juga harus memuat ulang jika revisi host berbeda. Operator tetap memakai status tanpa metadata admin. Respons lama tidak boleh mengaktifkan tombol pada dialog pengganti. Otorisasi server, penjadwalan, keputusan layanan dan mode host tetap sama.

Simulasi DOM lokal dan sintaks JavaScript lulus. Uji mencakup respons terlambat, 503, status tidak dikenal, sertifikat dicabut, revisi berbeda, serta regresi Pull statis, Push dan konflik Accept All. Uji dashboard penuh menunggu Actions. Batas bukti tetap satu site sintetis, tanpa klaim isolasi mTLS dua site, endurance v9 atau paritas Ultimate.

### Pull LAN v19–v20 · pencabutan setelah Discovery dibuka · 31 Desember 2026

Kelima workflow `36857e16fad1b7a8494cbe6c631651dcde36b318f84f74e800ff7a864dacf2c5` lulus. [Log Compose dan dashboard](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52856780590/job/163627960176) mencakup kesiapan Rescan, respons terlambat, Pull terjadwal, penggantian agen, Accept All dan pemulihan TOTP. [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52856780630) lulus.

Jika Rescan Pull dinamis menerima 409 setelah pemeriksaan mTLS, Discovery memuat ulang host dan status identitas sambil mempertahankan filter. Tidak ada pengulangan otomatis atau persetujuan layanan. Dialog pengganti tidak ditimpa. Pesan konflik Rescan terpisah dari konflik Accept All.

Simulasi DOM lokal mereproduksi 409 pada kode lama. Setelah perbaikan, dua klik menghasilkan satu permintaan, identitas yang dicabut menonaktifkan Rescan dan Refresh tidak memicu polling. Sintaks JavaScript lulus. Integrasi dashboard menunggu Actions. Bukti tetap terbatas pada lab sintetis satu site. Isolasi dua site, endurance v9 dan paritas Ultimate belum terbukti.

### Pull LAN v19–v20 · pencarian target tersimpan · 31 Desember 2026

Kelima workflow `f4ec2db8c20ce18e45b11a46e2466437b1c7e4a5dc58d63c0cc0ee397128efef` lulus. [Log Compose dan dashboard](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52865646678/job/163658057810) memverifikasi konflik Rescan tanpa pengulangan, Pull terjadwal, Accept All, penggantian agen dan pemulihan TOTP. [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52865646814) lulus.

Host management dan All Hosts menampilkan alamat Pull dinamis di bawah nama host. Pencarian alamat menerima IPv4 lengkap atau IPv4:port yang cocok persis dengan target tersimpan. Pencarian teks nama, alias dan site tetap berlaku. Filter site dan status berlaku sebelum paginasi. Tidak ada koneksi ke alamat yang diketik.

Simulasi predikat SQL di SQLite, tampilan matriks Node dan sintaks fixture Python serta JavaScript lulus lokal. Uji Compose memeriksa perubahan IP, penggantian server dan penghapusan target setelah pilihan Push. PostgreSQL dan dashboard lengkap menunggu Actions. Bukti satu site sintetis tidak mencakup isolasi mTLS dua site, endurance v9 atau paritas Ultimate.

### Pull LAN v19–v20 · kandidat agen ganda · 31 Desember 2026

Pada [cmkagenganda 5f95fbc](https://github.com/Dot-Dodik/cmkagenganda/actions/runs/52889982412), checkout SHA-256 langsung, build Linux, 10/10 tes TLS Linux, 10/10 tes TLS Windows dan probe binary lulus. SHA-256 binary `e6348dfdc106a9cdacb3f70a6d1652b47d92c2d094c96e533270f3f4340229a5`: dua arah lintas CA ditolak, `authorized_before_and_after=true`, `site_isolation_verified=true`. Workflow berstatus gagal hanya karena kuota upload artifact. Probe memakai registri yang diisi sintetis, bukan registrasi langsung. Jangan distribusikan kandidat ini.

Fixture registrasi dua site diperkuat: daftarkan site A, jalankan agen dan poll sukses, baru daftarkan B tanpa restart; entri registri A harus identik, kedua site harus tetap dapat dipoll. Mode uji kandidat non-publish mengunci digest saat kompilasi melalui `HWMON_AGENT_CANDIDATE_SHA256` (default tetap SHA baseline sebelumnya). Pada mode ini, arah silang wajib menerima alert unknown CA dari peer dengan CA tujuan dan UUID benar, tanpa payload; lalu kedua poll sah kembali. Pemeriksaan struktur lokal lulus; Rust dan eksekusi fixture menunggu CI. Pengujian kandidat berikutnya perlu membangun dan menguji binary di job lab yang sama tanpa upload artifact atau release. Endurance v9, VM/Ultimate, kompatibilitas Checkmk nyata dan promosi repo utama masih terbuka. Paket 0.3.0 tetap; tidak ada akses produksi.
