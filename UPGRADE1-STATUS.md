# Upgrade 1 · Catatan serah terima v3.0–v3.7

Cabang [PR #34](https://github.com/Dot-Dodik/HWMonitoring/pull/34) masih kandidat. Checkmk Ultimate menjadi acuan fitur. Target jangka panjang adalah 10.000 host pada satu server. Seluruh pengujian dilakukan di lab tanpa perubahan ke OMV produksi. Jangan menjalankan benchmark di sana.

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

CSV halaman memuat hanya baris hasil terakhir yang tampil, maksimal 50 baris. Laporan site dan ekspor seluruh inventaris tetap terpisah. Belum ada sinkronisasi lintas browser atau pembatasan site per pengguna. Uji hak akses Viewer, Operator dan Admin sebelum menambah cakupan laporan. Tahap selanjutnya v3.8 mencakup pratinjau pilihan, ACK dan downtime massal dengan audit dan pencegahan duplikasi. Periksa CI terbaru sebelum melanjutkan.

## Navigasi v3.2

Perubahan hanya di cabang pengembangan. Jangan merge, deploy atau mengakses Checkmk Raw produksi pada port 8081. Versi paket masih kandidat 3.0.0. Nomor v3.2 menandai tahap roadmap.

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
3. Periksa hasil dua startup, ACK, histori, Cardbook, antrean dan XLSX. Pengujian memulihkan dump skema 15 ke database lain setelah dua startup v3.0. Uji ini belum membuktikan rollback seluruh aplikasi dengan image lama.
4. Simpan keluaran p95 enam filter dari log CI. Fixture berisi 68 host sintetis, 1.515 layanan (1.339 OK, 68 WARN, 98 CRIT, 10 UNKNOWN). Ada 44 host dengan data lama. STALE bukan bukti DOWN. Setiap filter diuji 20 kali melalui HTTP lokal, satu permintaan per waktu. Ini uji regresi kecil, bukan benchmark kapasitas.
5. Uji antarmuka melalui tests/dashboard.cjs dalam Compose sementara. Periksa juga secara visual pada lebar 390, 1024 dan 1440 piksel. Uji keyboard, ringkasan site, tombol kembali dari Hosts, kontras dan pemeliharaan filter. Panel memakai waktu pembaruan dashboard terakhir.
6. Periksa hasil Chrome headless pada tiga lebar di log tests/dashboard.cjs. Uji ini memakai fixture lokal dan memeriksa posisi, fokus serta navigasi. Tinjauan visual manual, rollback image lama dan pencatatan CPU, RAM serta I/O masih perlu dituntaskan.

## Matriks fungsi awal

Acuan [README AddOn](https://github.com/Dot-Dodik/AddOn-cmk-Rust) dan implementasi kandidat. Setiap baris mencantumkan bukti yang masih diperlukan untuk menyatakan kesetaraan.

| Area | Tersedia di kandidat | Skenario yang masih harus dibuktikan |
|---|---|---|
| NOC | Kartu per host, pencarian, akses detail dan ACK | Bandingkan urutan, klasifikasi infrastruktur 24 jam dan endpoint, alarm baterai serta penyimpanan saat offline. |
| Navigasi | Menu NOC, laporan, tema gelap dan kontras tinggi | Tambahkan mode wallboard, tema terang dan pintasan ekspor sesuai konteks. |
| Cardbook | Kontak per host, revisi dan hak akses | Uji konflik edit dan tindakan manual per PIC tanpa pengiriman eksternal. |
| Eskalasi | Kebijakan, antrean, digest dan kanal email, WhatsApp, Telegram | Bandingkan jadwal WIB/WITA/WIT, akhir pekan, cooldown dan eskalasi per peran dengan penerima simulasi. |
| Excel | XLSX per layanan, jadwal, grafik dan empat rentang waktu | Bandingkan tujuh cakupan, 14 preset, data offline, SLA, histori dan loss/latency multi-target. Periksa nilai, zona waktu dan grafik. |
| Data historis | Sampel PostgreSQL dan agregat native | Uji impor contoh RRD terpisah bila dibutuhkan. Jangan membaca data produksi langsung. |
| Ultimate | Ringkasan site dan pembatasan tindakan menurut peran | Validasi dashboard per peran, distribusi agen massal, integrasi metrik aplikasi dan laporan kepatuhan pada tahap berikutnya. |
