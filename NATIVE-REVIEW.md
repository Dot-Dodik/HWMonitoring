# Tinjauan integrasi native v2.9

Ruang lingkup tinjauan ini mencakup akses, pemisahan data dan beban
sintetis pada jalur yang ditambahkan sejak 2.1. Pemeriksaan ini tidak
mencakup konfigurasi produksi, layanan penyedia pesan atau audit independen.

| Jalur | Kontrol yang ditinjau | Pemeriksaan |
| --- | --- | --- |
| Cardbook | Baca minimal Operator, ubah Admin dengan revisi | src/management.rs, fungsi contacts dan save_contacts |
| Pengiriman | Kanal awal kosong, verifikasi revisi saat klaim, alamat terpisah dari teks | src/delivery.rs dan scripts/test-delivery.py |
| XLSX langsung | Minimal Viewer, query hanya atas layanan dan metrik, maksimal dua pembuatan per replika | src/export.rs, src/export.sql dan scripts/test-delivery.py |
| XLSX terjadwal | Hak unduh sama, satu hasil sukses terakhir, generasi klaim sekali pakai | scripts/test-ha.sh dan scripts/test-delivery.py |
| Penyimpanan | Sampel hingga lima tahun, kebijakan global dan jadwal dikelola administrator basis data | scripts/test-retention.sql dan scripts/test-native-load.sql |

File XLSX berisi nama site, host, layanan dan nilai pengukuran. Kontak
Cardbook tidak dibutuhkan. Uji fixture membaca XML setiap lembar dan
memastikan email dan nomor contoh tidak ikut, serta memeriksa header
unduhan dan larangan cache. Pengguna yang memiliki peran Viewer dapat
mengunduh metrik seluruh site sesuai cakupan dashboard saat ini.
Perlakukan hasil unduhan dan cadangan PostgreSQL sebagai data internal.

## Beban sintetis

Setelah build server release, jalankan `python3 scripts/benchmark.py`
dengan PostgreSQL 16 di PATH. Fixture hanya memakai loopback dan cluster
sementara. Setelah tiga siklus, 430.000 pengamatan dari 200.000 layanan
pada 10.000 host diberi usia dua hari di dalam transaksi rollback.
Uji memeriksa jumlah, total, jumlah layanan dan pengosongan antrean
dalam 18 batch serta mengulangi pemadatan saat kosong. Kemudian server
membuat 16 workbook berurutan dari data asli fixture. Waktu dilaporkan
oleh CI. Uji ini tidak mengukur pengiriman nyata, konkurensi 10.000
koneksi atau ketahanan kontinu selama 24 jam.
