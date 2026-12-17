# HWMonitoring 0.3.0

## Kandidat 0.3.0 dan upgrade dari 2.3 atau 2.4

Penomoran paket dimulai kembali dari 0.3.0 setelah PR #34. Identifikasi
build dengan SHA commit agar tidak tertukar dengan paket lama bernomor sama.
Jangan menimpa tag atau artefak lama. Nomor roadmap dan revisi basis data
tetap berlanjut. Android memakai versionName 0.3.0 dan versionCode 30001.
Pada Linux, pengelola paket dapat menganggap perpindahan dari seri 2.x
atau 3.x ke 0.3.0 sebagai penurunan versi. Uji di lab sebelum pembaruan.

Integrasi memakai server Axum yang sama, satu PostgreSQL dan dashboard
internal. Tidak ada proses cmk-noc atau CGI tambahan. Protokol agen v1
dan v2, identitas Android, port dan volume Compose tetap dipertahankan.
Uji upgrade menyalakan server dua kali untuk setiap baseline. Untuk 2.3
uji juga memeriksa revisi Cardbook, jumlah upaya antrean dan teks pesan.
Untuk 2.4, uji memeriksa jadwal ringkasan hari kerja, zona waktu, jeda
eskalasi dan cooldown per peran pada kedua proses startup.

1. Verifikasi cadangan PostgreSQL dapat dipulihkan di lingkungan terpisah.
   Simpan konfigurasi kanal dan image sebelumnya. Jangan hapus volume.
2. Uji upgrade salinan data di staging tanpa URL pengiriman eksternal.
   Hentikan pekerja lama sebelum menjalankan server baru. Satu server
   menjalankan migrasi 18 kumulatif dari revisi 15 atau 16 dengan kunci migrasi.
3. Cek healthz, histori layanan, ACK, Cardbook, ekspor XLSX dan antrean.
   Gunakan versi dan konfigurasi yang sama untuk semua replika.
   Kebijakan dan jadwal baru kosong sampai diisi administrator.
4. Jika harus kembali, hentikan semua replika baru dan pulihkan cadangan
   praupgrade beserta image lama. Rekonsiliasi laporan dan pesan setelah
   titik cadangan sebelum menghidupkan kembali kanal pengiriman.

Rilis memerlukan gerbang CI di bawah. Uji ketahanan penuh dan validasi
perangkat fisik belum termasuk. Ekspor mencakup satu layanan per workbook.
Jadwal menyimpan hasil untuk diunduh di dashboard, tanpa kirim email otomatis.

## Perubahan sejak 2.3

Migrasi 18 menambahkan jadwal XLSX harian dan hasil terbaru per layanan
dan rentang, dengan penyimpanan PostgreSQL dan unduhan terautentikasi.
Versi 2.8.0 menolak hasil yang terlambat atau berulang dan menguji dua replika.
Versi 2.9.0 menambahkan pemeriksaan privasi laporan dan benchmark agregasi.
Lihat NATIVE-REVIEW.md.

Migrasi 17 mengganti penghapusan sampel mentah dengan agregasi bertingkat.
Uji pemindahan, penggabungan batch dan kedaluwarsa ada di scripts/test-retention.sql.
Versi 2.6.0 menambahkan ekspor XLSX bergrafik per layanan melalui API
dan dashboard.

Migrasi 16 menambahkan contact_policy, jadwal WIB/WITA/WIT, eskalasi,
cooldown dan ringkasan per host. Pengaturan awal mempertahankan perilaku
v2.3.0. Lihat README untuk konfigurasi. Jalankan scripts/test-delivery.py
untuk memeriksa kebijakan dan pengiriman lokal.

Tampilan NOC mengelompokkan layanan aktif per site dan host sebelum
paginasi. Klik kartu untuk membuka layanan prioritas yang cocok dengan
filter. API dashboard lama tetap menjadi default.

Versi 2.0.1 menyertakan mirror Maven Central dan cache Gradle untuk CI Android
dari main 4321b53. Version code naik ke 20002. Identitas aplikasi tetap
id.hwmonitoring.agent dan kunci rilis tetap dikelola di luar repositori.

## Roadmap integrasi native

Sumber: [AddOn-cmk-Rust](https://github.com/Dot-Dodik/AddOn-cmk-Rust/tree/bff757373063695896d2898912069d0daee52b55).
Gunakan server Axum dan PostgreSQL yang sudah ada. Pertahankan izin
Viewer/Operator/Admin, API agen, port, volume dan topologi Compose.
Tidak perlu instalasi Checkmk, Livestatus atau RRDTool.

| Target | Ruang lingkup |
| --- | --- |
| 2.1 | NOC, status host, filter dan ACK melalui API internal |
| 2.2 | Cardbook dan kontak PIC, IT Ops, atasan di PostgreSQL |
| 2.3 | Antrean per kanal dan penerima, WhatsApp, Telegram, SMTP |
| 2.4 | Eskalasi, jadwal WIB/WITA/WIT, cooldown dan digest |
| 2.5 | Retensi raw 24 jam, 5 menit 30 hari, jam 1 tahun, hari 5 tahun |
| 2.6 | XLSX bergrafik dari sampel dan agregasi PostgreSQL |
| 2.7 | Laporan terjadwal |
| 2.8 | Optimasi dan pengujian HA, deduplikasi pekerjaan |
| 2.9 | Audit keamanan dan uji beban sintetis terisolasi |
| 3.0 | Stabilisasi, validasi upgrade dan kompatibilitas |

## Kompatibilitas

Versi `0.3.0` mempertahankan
format agen JSON v1 dan v2, nama volume Compose, migrasi kumulatif 18 dan revisi lanjutan sampai 27,
serta paket Linux, Windows dan Android dari seri 1.x.

## Gerbang rilis

- Semua unit test, Clippy, Compose, dashboard, failover, paket agen, SNMP,
  LDAP, webhook, upgrade sintetis dan benchmark 10.000 host harus lulus.
- `scripts/test-upgrade.py` harus berhasil dua kali untuk basis v1.0.0 dan
  v1.8.0, v2.3.0 serta v2.4.0 tanpa kehilangan histori, ACK, aturan atau alias host.
- `scripts/release-check.py 0.3.0` harus memastikan seluruh identitas
  versi sama, container tetap berjalan sebagai UID 10001 dan repositori
  tidak melacak materi kunci atau signing.
- APK rilis CI biasa tetap tanpa tanda tangan. Workflow `Android signed release`
  hanya dapat dijalankan melalui environment terlindungi dengan keystore tetap
  yang tidak pernah masuk repositori. Validasi perangkat fisik tetap dilakukan
  di luar CI.

## Uji ketahanan ditunda

Uji 24 jam tidak menjadi syarat rilis 2.0.0. Belum ada bukti lengkap
untuk 7.200.000 laporan dari 10.000 host selama 86.400 detik tanpa putus.
Saat uji dilanjutkan, verifikasi log dengan `scripts/verify-endurance.py`.

## Batasan yang masih berlaku

Klaster PostgreSQL eksternal tetap membutuhkan pengelola untuk fencing,
promosi primary dan pemulihan replika. APK Android hanya mengantre selama
aktivitas hidup. TLS publik, penyimpanan rahasia, signing paket dan pengujian
perangkat fisik tetap menjadi tanggung jawab lingkungan penerapan.
