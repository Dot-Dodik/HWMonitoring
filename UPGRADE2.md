# UPGRADE2 · HWMonitoring Rust

16 Desember 2026 · Rencana v11–v20 · [PR #34](https://github.com/Dot-Dodik/HWMonitoring/pull/34) · cabang asal `native-stabilization-v30`

## Progres kandidat · 27 Desember 2026

Cabang aktif: [PR #36](https://github.com/Dot-Dodik/HWMonitoring/pull/36) · `agent-mtls-v031` · paket 0.3.0. Tahapan v11–v20 bukan nomor rilis. Ringkasan berikut menggabungkan implementasi dan batas yang dicatat pada checkpoint di bawah. Ketersediaan fitur tidak sama dengan lulus seluruh gerbang penerimaan.

| Tahap | Implementasi dan bukti lab | Batas yang masih terbuka |
|---|---|---|
| v11 parsial | Matriks All Hosts terpisah dari Setup, breadcrumb, fokus, toolbar, panel ringkasan dan favicon; uji Chrome 390/925/1.024/1.440 lulus. | Pemeriksaan visual manual terhadap acuan yang sah pada empat lebar. |
| v12 parsial | Dashboard terpisah, agregat site, filter status, tren saat dashboard dibuka. | Tren sesi tampilan bukan histori SLA; validasi operator dan visual. |
| v13 parsial | Draf folder berversi, pewarisan, pengecualian, konflik dan siklus, pemindahan subtree draf, pohon aktif per site dengan jumlah dan penanda konflik. | Pemindahan subtree aktif tetap melalui draf dan persetujuan; aktivasi definisi yang bertentangan dalam satu site ditolak dengan HTTP 409. Konflik lama masih perlu direkonsiliasi. |
| v14 parsial | Rescan berulang, monitored/new/ignored/vanished, Accept All; lab binary cmkagent asli dan mTLS. | Verifikasi profil lain dan penerimaan alur Ultimate belum lengkap. |
| v15 parsial | Aktivasi dan pemulihan folder serta aturan layanan, revisi dan audit, ambang native/local check, prioritas, validasi dan simulasi. | Aturan individual tertentu masih langsung berlaku dan ruleset lebih luas terbuka. Aktivasi folder diikuti polling mTLS binary asli lulus pada checkpoint b0710c9 di bawah. |
| v16 parsial | Grafik pembanding dan zoom, interval status, SLA/Excel dengan maintenance serta jam layanan yang diwarisi. | Kalender historis per layanan, rentang kalender lebih luas dan visual operator. Kalender host mendukung beberapa shift dan pengecualian tanggal lokal. |
| v17 parsial | Empat widget, urutan/lebar, riwayat lokal dan salinan server berversi, beberapa pembaca eksplisit dengan pencabutan. | Grup dinamis, kisi bebas dan sinkronisasi. Bukti ACL sesi OIDC pada checkpoint di bawah. |
| v18 parsial | NOC, Cardbook, eskalasi, tujuh cakupan XLSX, pilihan lintas halaman sampai 50 host atau 2–8 dengan grafik. | Pembandingan sumber AddOn tercatat. Statistik 24 jam memakai sampel PostgreSQL. Rentang kustom di cakupan lain, agregasi arsip RRD dan visual Excel masih terbuka. |
| v19 parsial | Uji singkat campuran 1.000/5.000/10.000 host sampai 200.000 layanan, semua sasaran p95 di CI; data dan sumber daya diukur. Chrome lab lulus paginasi dan filter 10.000 host. | Endurance 24 jam diaktifkan kembali; runner terisolasi yang dapat bertahan lebih dari 24 jam belum tersedia. Pengukuran render Chrome lab dan fault sintetis tersedia; gangguan jaringan/disk fisik, 10.000 proses agent nyata dan operasi operator belum dibuktikan. |
| v20 parsial | Pemulihan PostgreSQL 32 tabel/11 sequence, konfigurasi, CA, volume TLS, HTTPS dan dashboard salinan lulus; rollback image baseline berbeda lulus di Compose. | Pemulihan seluruh VM Ubuntu/OMV, penerimaan operator dan keputusan rilis. |

### v16 · Pembanding jam layanan · 17 Desember 2026

- [CI 1fa3a0a](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49972579376/job/154034175742) lulus untuk daftar Accept All dan menu Changes. Acuan waktu layanan mengikuti konsep [service periods di Checkmk](https://docs.checkmk.com/latest/en/availability.html). HWMonitoring menyediakan tiga contoh tetap dalam tabel detail layanan. Konfigurasi kalender per objek dan perbandingan visual Ultimate masih terbuka.
- Buka Jam layanan di bawah riwayat per jam. WIB memakai Asia/Jakarta, WITA Asia/Makassar dan WIT Asia/Jayapura. Setiap baris memotong jendela 24 jam terhadap Senin–Jumat pukul 08.00 inklusif sampai 17.00 eksklusif. Jadwal contoh ini tetap memasukkan hari libur nasional. SLA utama dan jadwal pengiriman tidak berubah.
- GET detail memuat sla.office_hours. Di XLSX satu hari per layanan, periksa Ringkasan SLA A21–I23. Jendela sama dengan tersedia, gangguan, UNKNOWN dan jeda jika dijumlahkan. Maintenance dapat bertumpang tindih dan tidak ditambahkan ke jumlah itu. Persentase memakai OK dan WARN dibagi OK, WARN dan CRIT. Nol penyebut menghasilkan sel kosong. UI membedakan di luar jadwal dari belum ada data.
- tests/dashboard.cjs menguji tiga kondisi tersebut. scripts/test-upgrade.py menggunakan jam tetap untuk batas Senin, Minggu kosong, jendela lintas dua tanggal dan maintenance sebagian. Permintaan API dan unduhan memakai waktu akhir masing-masing, sehingga uji lintas respons memberi toleransi lima detik untuk durasi.

### v16 · Urutan status layanan · 17 Desember 2026

- Acuan [Availability §2.2](https://docs.checkmk.com/latest/en/availability.html) dan [gambar timeline](https://docs.checkmk.com/latest/images/avail_timeline.png). Pola yang dibandingkan berupa pita waktu horizontal, warna status dan tabel interval. Di HWMonitoring buka detail satu layanan, pilih segmen untuk membuka tabel, lalu arahkan kursor atau tekan Tab untuk menyorot baris terkait. Buka rincian langsung untuk interval yang terlalu pendek untuk diklik.
- Pita mengikuti durasi, berbeda dari batang agregat per jam. WARN tetap kuning meski dihitung tersedia. Ungu menunjukkan UNKNOWN, abu-abu menunjukkan waktu tanpa sampel valid. Interval sejenis digabung hanya jika bersambung. Saat terpotong, pita menampilkan 256 interval terakhir dengan peringatan. Total serta batang per jam tetap mencakup 86.400 detik.
- Uji penerimaan scripts/test-upgrade.py memeriksa urutan, batas hari, jeda, sampel berulang, hari kosong dan 300 perubahan. tests/dashboard.cjs memeriksa klik, fokus dan baris terpilih. Anotasi, tampilan lintas objek, kalender, uji visual empat lebar dan pembuktian kesetaraan Ultimate masih terbuka.
- [CI sebelumnya untuk SLA dan pemulihan](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49957482621) pada 3400529 belum mencakup pita ini.

### v18 · Export CSV halaman NOC · 17 Desember 2026

[Uji NOC d13f3e9](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/50017545922/job/154182394384) lulus untuk transisi baterai historis ke disk terkini. CSV menambahkan empat kolom di akhir agar layanan hasil pencarian tidak tertukar dengan alarm prioritas. `alarm_service` dan `alarm_state` mengidentifikasi sumber, `alarm_sample` menyimpan waktu asli, dan `alarm_historical` bernilai true untuk histori atau false untuk kondisi terkini. Tanpa alarm keempatnya kosong. Uji DOM membaca kembali CSV termasuk nama berawalan tanda sama dengan. Cakupan tetap sebatas halaman aktif. Laporan XLSX tidak berubah.

### v18 · Sumber alarm perangkat keras · 17 Desember 2026

- [CI f4d6211](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/50015780432/job/154176437914) lulus untuk profil disk Windows sebelum perubahan ini. Mengikuti alur peringatan perangkat keras AddOn, kartu kini memisahkan layanan hasil pencarian dari sumber alarm dan menyediakan tombol detail dengan waktu sampel.
- Uji penerimaan sintetis mencakup host aktif dengan Memory OK, disk WARN dan baterai UNKNOWN dengan riwayat CRIT. Kartu menandai histori baterai meski host aktif. Setelah sampel melampaui 24 jam, kartu menunjuk disk WARN. Pada tingkat alarm yang sama, layanan terkini diutamakan.
- Hanya satu sumber prioritas tampil per kartu. Belum ada pembuktian kesetaraan visual Ultimate atau uji kontinu 24 jam.

### v14–15 dan v18 · Disk Windows dan metrik lokal · 17 Desember 2026

- [CI 5407108](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/50007951145/job/154150028116) memverifikasi restart PostgreSQL sebelum perubahan ini. Referensi baca [cmkagent-rust](https://github.com/Dot-Dodik/cmkagent-rust) membedakan Health_Storage (Model) pada Linux dan Storage_Health_Model pada Windows. NOC kini mengenali kedua pola. Inventaris mengelompokkan Info_CPU, Health_RAM, Info_RAM_Usage, Info_Network dan Info_OS sesuai cabangnya.
- Ikuti Add host → Rescan → Accept All pada simulator. Parser membaca komponen pertama dengan nama, nilai dan satuan yang didukung dari kiri ke kanan. Contoh spin=5400rpm|health=5%;20;10|temp=34C menghasilkan 5% dan mempertahankan perfdata asli. Bila tidak ada komponen yang didukung, nilai tetap menggunakan kode status.
- scripts/test-upgrade.py menguji ambang terbalik 20/10, status simulasi dan hasil dua rescan, ID tetap, baterai ignored, serta penghapusan alarm NOC setelah disk diabaikan. tests/dashboard.cjs memeriksa pengelompokan nama layanan. Batasnya masih satu angka utama per layanan. Tidak ada pembacaan perangkat fisik atau klaim kesetaraan semua profil.

### v14–15 · Tinjauan discovery dan menu Changes · 17 Desember 2026

- Discovery → Daftar untuk Accept All menampilkan semua nama baru yang memenuhi syarat. Cari satu nama dan periksa penanda di luar filter. Jumlah dan cakupan persetujuan harus tetap. Layanan ignored, vanished dan yang absen sekali tidak ikut.
- [Dokumentasi Checkmk bagian 3](https://docs.checkmk.com/latest/en/wato.html) dan [contoh visual Changes](https://docs.checkmk.com/latest/images/wato_menu_changes.png) memperlihatkan angka kuning di navigasi dan ringkasan perubahan sebelum aktivasi. HWMonitoring memakai penghitung di navigasi dan dialog berisi tabel revisi, nilai sebelumnya dan usulan. Hanya Admin yang melihat menu ini.
- Dari detail layanan buat draf, tutup detail lalu buka Changes. Pastikan simulasi diperlukan sebelum aktivasi. Batalkan satu baris dan periksa penghitung, hasil simulasi serta revisi server. Uji navigasi untuk tiga peran dan empat lebar di tests/dashboard.cjs.
- Cakupan hanya draf ambang di memori tab. Muat ulang menghapus draf. Belum mencakup konfigurasi lintas pengguna, prioritas folder, panel aktivasi per site atau kesetaraan visual Ultimate. Simpan langsung dan keputusan discovery tetap terpisah.
- [CI 64f1f77](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49969620195) memverifikasi pemulihan 20 tabel dan XLSX sebelum perubahan UI ini.

### v14 · Pencarian discovery dan cakupan Accept All · 17 Desember 2026

- Di Setup → Host management → Discovery, gabungkan pencarian nama layanan dengan filter siklus. Pastikan jumlah terlihat berubah dan kolom pencarian tetap saat kembali dari histori atau selesai Rescan. Hapus filter mengembalikan seluruh daftar. Riwayat layanan aktif dapat dibuka oleh Viewer dan Operator. Keputusan tetap khusus Admin.
- [Referensi visual Checkmk](https://docs.checkmk.com/latest/images/wato_services_disabled_services.png) memperlihatkan daftar terpisah per kategori, warna status dan ringkasan pemeriksaan. Kandidat mempertahankan satu tabel dengan filter, status berwarna dan jumlah layanan di luar filter. Sesuai PRD, Accept All mempertahankan layanan Vanished dan Ignored. Perbedaan dengan [alur Checkmk](https://docs.checkmk.com/latest/en/wato_services.html) disengaja. Tidak ada klaim setara Ultimate.
- Uji DOM di tests/dashboard.cjs memeriksa pencarian, navigasi dan visibilitas kontrol. scripts/test-upgrade.py mengirim sebagian daftar saat tiga layanan menunggu. Harus 409 tanpa perubahan baris. Gunakan keputusan individual untuk satu layanan. Penerimaan lengkap tetap memerlukan revisi host, ID dan waktu pengamatan yang sesuai.
- [Baseline kapasitas a0c20c5](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49937811397/job/153917753426) mencatat p95 495,691 ms dari pengiriman hingga nilai terlihat untuk 20 pengamatan pada 10.000 host dan 200.000 layanan. Kontinuitas 24 jam belum dibuktikan.

### v15 · Persetujuan draf ambang · 17 Desember 2026

- [CI 234fc36](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49946921608) lulus uji daftar discovery parsial, filter pencarian, navigasi kembali dan kontrol histori.
- Di detail layanan, Admin memilih Tambah draf atau Draf kembali ke agen. Klik Simulasikan dampak. Reset ambang menunggu laporan agen sehingga tidak dihitung sebagai perubahan status yang sudah diketahui. Periksa seluruh baris, tekan Activate Changes dan konfirmasi jumlah layanan.
- Uji DOM memastikan penggantian draf menonaktifkan aktivasi sampai simulasi baru berhasil. Membatalkan konfirmasi tidak mengubah revisi. Persetujuan ini berlaku pada alur kelompok di browser. API tetap memeriksa peran, revisi dan satuan pada saat menulis. Sampel bisa berubah setelah simulasi. Simpan dan Gunakan agen tetap langsung berlaku. Draf persisten lintas sesi, persetujuan editor terpisah dan pewarisan folder belum tersedia.

### v15 dan v20 · Riwayat aktivasi · 17 Desember 2026

1. Buka detail layanan sebagai Admin → Aturan ambang → Riwayat aktivasi. Periksa hingga 20 kelompok terbaru, aktor, waktu lokal, revisi dan nilai sebelum/sesudah. Riwayat dimulai dari perubahan setelah migrasi 25. Batas tampilan tidak menghapus catatan lama.
2. `GET /api/checks/{id}/rule` dan `POST` pada jalur yang sama dengan `{"restore":123}` khusus Admin. Pulihkan seluruh kelompok setelah meninjau anggotanya. Server memuat nilai terdahulu, memeriksa satuan dan revisi lalu menulis revisi serta riwayat baru secara atomik. Nilai Agen berlaku pada laporan berikutnya. ACK tidak berubah.
3. Uji DOM dengan pembatalan dan konfirmasi. Uji lab dua editor harus menolak perubahan salah satu anggota dengan 409 tanpa memulihkan sebagian. Uji pemulihan PostgreSQL kini membandingkan 15 tabel termasuk riwayat berisi aktivasi sintetis.
4. [Tangkapan layar analisis aturan Checkmk](https://docs.checkmk.com/latest/images/rules_filesystem_analyze.png) memperlihatkan daftar aturan gelap, kolom nilai dan kondisi serta indikator hijau dan abu-abu. Tabel HWMonitoring menampilkan sumber Kustom dan Agen, sasaran, nilai serta tanda centang dengan teks untuk sumber yang berlaku. Uji DOM mengecek peralihan sumber setelah pemulihan. Dibanding [aturan efektif Checkmk](https://docs.checkmk.com/latest/en/wato_rules.html), tampilan ini mengelompokkan perubahan eksplisit per layanan. Pewarisan folder, prioritas, indikator kondisi dan uji visual Ultimate masih terbuka. Pemulihan kelompok tidak menggantikan uji pemulihan VM.
5. Bukti sebelumnya [3eaba1a](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49893770385/job/153761442193) lulus ekspor 500 layanan serentak, tiga putaran 10.000 laporan dan pemulihan 14 tabel. Belum ada bukti 24 jam dari putaran pendek tersebut.

[CI 7243b34](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49904284317) lulus setelah pengulangan job Compose pada 17 Desember 2026. Uji riwayat aturan, pembatalan, konflik dua editor, pemulihan serta tampilan sumber aktif lulus di lab sintetis.

### v20 · Baca ulang sesudah restart PostgreSQL · 17 Desember 2026

- [CI ba91178](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/50006607437/job/154145549518) lulus simulasi 53100, replay setelah respons hilang, penolakan dump terpotong dan pemulihan 20 tabel serta 10 sequence.
- Di scripts/benchmark.py, setelah restore dan satu ingest sintetis, hentikan aplikasi lab dan catat manifest, sequence serta waktu mulai PostgreSQL. Mulai ulang cluster sementara milik uji dengan pg_ctl dalam mode fast. Waktu mulai harus berubah dan manifest serta sequence harus tetap sama sebelum login.
- Mulai proses Rust baru yang hanya membaca nilai uji tanpa mengirim laporan pengganti. Verifikasi login hwadmin, unduhan XLSX terjadwal, tata letak, CPU 17, memori 28 dan filesystem 39 melalui HTTP. Periksa kembali antrean dan database sumber. restart_probe_seconds mencakup restart, pembandingan, pemeriksaan aplikasi dan penghentian proses uji.
- Ini restart terkontrol pada satu cluster sintetis. Pengujian kehilangan daya, pemulihan volume dan konfigurasi Ubuntu/OMV serta rollback image masih terbuka.

### v19 · Latensi p99 dan RSS server · 17 Desember 2026

- Sesuai PRD, profil `p99-rss-v1` mencatat p99 ingest per putaran (peringkat 9.900 dari 10.000) dan VmRSS proses Rust dalam KiB. Verifikator memeriksa p95 ≤ p99 ≤ maksimum serta 0 < RSS ≤ VmHWM pada setiap putaran. Log lama tetap terbaca dengan nilai null untuk pengukuran yang tidak tersedia.
- Ringkasan melaporkan p99 terburuk, persentil 95 dari 720 nilai p99, dan RSS awal, akhir serta sampel tertinggi. Angka tersebut tidak mencakup RSS PostgreSQL atau persentil gabungan seluruh permintaan.
- Uji penerimaan mencakup penurunan RSS yang sah, sampel hilang, tipe salah dan nilai di luar batas. Fixture parser dan smoke CI belum membuktikan kapasitas 24 jam. Validasi visual Ultimate serta pemulihan VM tetap terbuka.

### v19–20 · Kegagalan tulis, respons hilang dan backup rusak · 17 Desember 2026

[CI ed92474](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49997405166/job/154115246336) lulus untuk restart worker dan 10 sequence. Uji tambahan menjalankan binary release hanya pada loopback dengan PostgreSQL sementara.

- scripts/benchmark.py menjalankan storage_lab pada cluster tersendiri. Trigger setelah INSERT sampel menghasilkan SQLSTATE 53100 tanpa memenuhi disk. Ingest dan replay harus memberi HTTP 503, menjaga ACK, status, waktu, jumlah event, antrean dan sampel. Handler db_err Rust mencatat kode SQLSTATE tanpa detail nilai. Setelah trigger dilepas, uji satu laporan langsung dan dua replay identik. Harus ada sembilan sampel unik termasuk tiga sampel histori tanpa status.
- disconnect_lab menutup koneksi tanpa membaca respons setelah data terlihat di PostgreSQL. Kirim laporan lebih baru lalu replay laporan pertama dengan waktu asli. Pastikan enam sampel unik dan nilai CPU terbaru tetap 35. Skenario ini memeriksa ketidakpastian konfirmasi pada klien, belum mengukur putus jaringan berkepanjangan.
- scripts/test-upgrade.py memanggil candidate_recovery. Potong salinan dump menjadi separuh dan pastikan verifikasi SHA-256 menolak. Uji kegagalan pg_restore secara terpisah di database kosong. Tidak boleh tersisa relasi public setelah transaksi gagal. Kemudian pulihkan arsip asli yang hash-nya cocok ke database salinan lain.
- Bukti ini terbatas pada galat sintetis dan pemulihan PostgreSQL. Gangguan disk fisik, kapasitas 24 jam kontinu, pemulihan VM Ubuntu/OMV dan rollback image masih terbuka.

### v19–20 · Gangguan worker dan urutan ID · 17 Desember 2026

- [CI f4d87f1](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49996387776) lulus akses Cardbook melalui NOC dan konflik dua editor. Uji berikut dijalankan di proses lab tersendiri.
- scripts/delivery_lab.py membuat satu notifikasi CRIT dengan tujuan fiktif. Simulator loopback menyimpan POST pertama tanpa mengirim konfirmasi. Hanya proses server sementara yang diluncurkan oleh lab ini yang dihentikan. Jalankan kembali binary pada database sementara yang sama dan tunggu masa klaim 30 detik berakhir secara alami.
- Kriteria lulus berupa satu notifikasi, satu pekerjaan berstatus terkirim, dua POST dengan kunci dan isi identik, serta satu tindakan di simulator yang mengabaikan duplikat berdasarkan kunci. Penerima yang tidak menangani kunci tersebut masih bisa menggandakan tindakan. Pengujian satu insiden ini belum menguji gangguan pada 10.000 host atau gangguan penyimpanan.
- scripts/benchmark.py membandingkan pg_sequences skema public sebelum backup dan segera setelah restore, sebelum proses salinan membuat ID baru. Nilai terakhir, nilai awal, batas, langkah, siklus dan ukuran cache harus cocok. Setelah uji salinan, keadaan sumber harus tetap. Perbandingan ini melengkapi pemeriksaan 20 tabel dan unduhan XLSX. Pemulihan VM Ubuntu/OMV dan uji kontinu 24 jam tetap terbuka.

### v20 · Pemulihan jadwal dan berkas Excel · 17 Desember 2026

- [CI 8108ee3](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49968551251/job/154020883694) lulus untuk 17 tabel dan tiga pengamatan dashboard mode smoke. Perluasan berikut menambahkan access_audit, contact_policy dan report_schedule. Jumlah tabel merupakan cakupan pembandingan, bukan jumlah seluruh tabel basis data.
- Pada basis data lab, buat kebijakan supervisor WIT dan jadwal laporan satu hari WITA. Majukan waktu eksekusi pertama supaya scheduler Rust menghasilkan XLSX sebelum backup. Unduh melalui API dan periksa struktur ZIP, CRC dan lembar pertama. Setelah pemulihan, unduh lagi melalui API salinan lalu cocokkan SHA-256 kedua berkas.
- Bandingkan 20 tabel sebelum menghapus sesi salinan. Setelah salinan dihentikan, cocokkan ulang antrean, kontak, kebijakan serta jadwal dengan sumber. Audit dapat bertambah karena permintaan baru. Verifikasi lagi sumber untuk memastikan isinya tetap.
- Cakupan hanya PostgreSQL sementara pada loopback. Konfigurasi OS, volume Docker, rollback image dan pemulihan VM Ubuntu/OMV masih terbuka.

### v19 · Waktu sampai nilai baru terbaca · 17 Desember 2026

- [CI 0a8eb8c](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49967500254/job/154017426004) lulus simulasi SMTP, gangguan HTTP dan revisi kontak setelah masa klaim berakhir. Pengukuran berikut ditambahkan sesudahnya.
- Pada setiap putaran endurance.py, satu host bergilir langsung dicari setelah HTTP 204. Pastikan hanya satu layanan CPU cocok dan nilainya sama dengan yang baru dikirim. Waktu dari awal POST sampai nilai terverifikasi adalah batas atas visibilitas lewat API. Waktu tersebut mencakup respons ingest dan pembacaan API. Render browser tidak diukur.
- Log cpu-v1 merekam host, ingest_ms, search_ms dan visible_ms. verify-endurance.py memeriksa 720 pengamatan, urutan host dan kesesuaian durasi. Baca probe_to_dashboard_p95_ms terhadap target 30.000 ms, probe_search_p95_ms untuk pencarian dan probe_over_30s untuk jumlah pelampauan. Ini sampel satu laporan per putaran, bukan persentil seluruh 7,2 juta laporan.
- Log lama tanpa pengukuran menghasilkan probe_count nol dan latensi null. Lima uji parser memakai data buatan. Mode smoke memakai tiga putaran dan tidak memenuhi persyaratan 24 jam.

### v18–v19 · Gangguan kanal dan pemulihan antrean · 17 Desember 2026

[CI e8adafd](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49965970218) memverifikasi keputusan eskalasi di transaksi yang dibatalkan. Pengujian lanjutan menjalankan worker Rust terhadap dua listener sementara di 127.0.0.1, dengan basis data baru dan kontak fiktif. Setelah build release di lingkungan lab PostgreSQL yang sama dengan CI, jalankan `python3 scripts/delivery_lab.py` atau seluruh `scripts/test-upgrade.py`. Port dipilih saat listener dibuka. Lab tidak menerima URL tujuan dari pengguna.

| Skenario | Kriteria penerimaan |
|---|---|
| Satu transisi CRIT | Tiga pekerjaan dengan ID notifikasi sama. Periksa penerima, isi dan nomor pekerjaan SMTP serta isi dan kunci idempotensi HTTP per kanal. |
| WhatsApp menerima 503 lalu 204 | Dua percobaan dengan kunci sama, satu berhasil. |
| Telegram selalu 503 | Lima percobaan dengan jeda minimal 2, 4, 8 dan 16 detik, lalu due kosong tanpa waktu sukses. Email tetap diterima sekali. |
| Revisi Cardbook berubah setelah klaim | Simulasikan masa klaim habis pada tiga pekerjaan WARN. Worker mengambil kembali pekerjaan, menutupnya tanpa menghubungi kontak lama. |

Batas pengujian mencakup simulator lokal saja. Kunci yang stabil belum menjamin penyedia menangani duplikasi. Skenario klaim kedaluwarsa belum menggantikan penghentian worker sebenarnya. Uji gangguan penyimpanan, beban kontinu 24 jam, pemulihan VM dan pembandingan dengan AddOn tetap terbuka.

### v18 · Cardbook dari kartu NOC · 17 Desember 2026

- [CI 26b4c3f](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49974788356) lulus sebelum perubahan ini. Acuan [AddOn-cmk-Rust](https://github.com/Dot-Dodik/AddOn-cmk-Rust) menyediakan editor kontak di detail kartu host. Di sini tombol Cardbook berada di bawah detail layanan pada kartu. Wallboard menyembunyikan tombol. Aksi kirim manual dan kesetaraan visual belum diverifikasi.
- Query NOC membedakan host_id dari ID layanan dan tidak memuat isi kontak. Buka Cardbook untuk memuat tiga peran melalui API dengan private, no-store. Viewer tidak memiliki akses, Operator hanya membaca dan Admin dapat menyimpan. Kembali dari NOC mengembalikan fokus. Kembali ke Discovery mempertahankan filter.
- Uji tests/dashboard.cjs mencakup akses API, fokus dan simulasi konflik. scripts/test-upgrade.py menggunakan dua salinan revisi awal pada host sintetis. Penyimpanan pertama harus berhasil, salinan lama menerima 409, email tidak valid menerima 422. Pengosongan membuat revisi baru dan penulisan lama tetap ditolak. Konflik mempertahankan isian lokal sampai pengguna mengonfirmasi pemuatan ulang.

### v18 · Eskalasi Cardbook · 17 Desember 2026

- Di lab PostgreSQL terisolasi, scripts/test-upgrade.py memeriksa satu notifikasi pada tiga kanal. PIC dan supervisor memakai email yang sama dan nomor WhatsApp yang berbeda hanya pada tanda tambah. Harus ada dua pekerjaan langsung untuk PIC dan satu eskalasi Telegram untuk supervisor dengan ID notifikasi yang sama.
- Periksa jadwal tepat pukul 08.00 WITA pada Jumat dan satu milidetik sesudahnya. Slot kedua harus bergeser ke Senin. Setelah ACK, pesan eskalasi kosong. Setelah ACK dicabut dan notifikasi baru muncul, hanya eskalasi terbaru menghasilkan pesan. Saat pulih, keduanya kosong.
- Semua perubahan antrean dibatalkan dalam transaksi. Pengujian ini belum membuktikan perilaku retry penyedia, pengiriman ujung ke ujung atau kesetaraan AddOn.
- [CI af1464b](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49964882491) lulus untuk pita v16, navigasi fokus, daftar berbagi v17, pemulihan 17 tabel dan benchmark singkat. Uji eskalasi tambahan di atas menyusul setelah commit tersebut.

### v18 · SLA layanan dalam laporan gabungan · 17 Desember 2026

- [CI f328222](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49956485183) lulus untuk detail layanan, navigasi per jam, rekonsiliasi workbook harian, pembatalan dan pemulihan 17 tabel.
- Pada scope service_sla dan lembar SLA layanan 24 jam dalam scope full, K–N memuat maintenance, CRIT saat maintenance, waktu terukur di luar maintenance dan persentase ketersediaan pembanding. Kolom A–J tetap. Data host terpisah dari jadwal layanan.
- Uji comparison_workbooks menggabungkan dua interval tumpang tindih dengan total unik 180 detik CRIT. Sisa 50 detik OK menghasilkan 100% di luar maintenance. Periksa nilai kosong saat penyebut nol dan host lain dengan nama layanan sama. Kalender layanan dan kesetaraan visual masih terbuka.

### v16 · Maintenance dalam SLA layanan · 17 Desember 2026

- [CI ca1c8dc](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49947870305) memverifikasi simulasi ambang, penggantian draf dan pembatalan aktivasi.
- Migrasi 27 merekam interval maintenance dan memotong durasi saat pembatalan. Saat upgrade hanya jadwal terakhir yang tersedia di checks bisa dipulihkan. Jangan menafsirkan jadwal yang sudah ditimpa sebelumnya sebagai histori lengkap.
- Buka detail layanan. Pilih satu dari 24 batang durasi untuk menyorot jam terkait pada tabel lokal. SLA utama tetap menghitung maintenance. Pembanding menghitung waktu OK dan WARN di luar maintenance dibagi waktu terukur di luar maintenance. Penyebut nol menghasilkan nilai kosong. UNKNOWN dan jeda tidak masuk penyebut. Jumlah maintenance dapat mencakup jeda sehingga tidak ditambahkan ke total durasi status.
- Cocokkan API detail dengan XLSX layanan harian, Ringkasan SLA B15–B18 dan SLA 24 jam J–M. Uji tests/sla.sh dan scripts/test-upgrade.py mencakup pembatalan, interval bertumpuk, lintas jam, pemotongan batas jendela dan nol cakupan. Fixture kedua memiliki 340 detik maintenance, 180 detik CRIT saat maintenance, 50% SLA utama dan 100% di luar maintenance. scripts/benchmark.py membandingkan 17 tabel saat pemulihan.
- [Referensi Checkmk](https://docs.checkmk.com/latest/images/avail_timeline.png) menunjukkan urutan transisi dan tabel kejadian. Batang kandidat merangkum proporsi per jam, tanpa urutan transisi di dalam jam tersebut. Kalender layanan dan uji visual Ultimate tetap terbuka.

### v16 · Bandingkan periode sebelumnya · 17 Desember 2026

1. Pilih layanan numerik dan satu dari 15 rentang tetap lalu centang Bandingkan periode sebelumnya. Garis hijau dan garis kuning putus-putus memakai skala yang sama. Sumbu X mengikuti periode pilihan, tooltip memakai waktu asli. Tabel lokal memuat rentang, jumlah sampel, minimum, rerata berbobot jumlah observasi dan maksimum. Awal atau Terbaru memperbesar kedua kurva. Terbaru pada pemilih rentang mematikan pembanding.
2. Viewer dapat membuka `GET /api/checks/{id}/comparison?seconds=300` atau memakai days. Dua jendela setengah terbuka berbagi satu waktu akhir PostgreSQL. Maksimal 1.825 interval per jendela. Dua slot pembaca dibagi dengan grafik biasa. Data ringkasan memakai waktu awal bucket, sehingga interval yang memotong bucket lama bersifat perkiraan. Grafik biasa dan XLSX tetap memakai batas interval epoch dan tidak mengekspor pembanding.
3. Uji `period_comparison` di scripts/test-upgrade.py memeriksa urutan, nilai nol, celah, satuan berbeda, observasi mentah bercampur ringkasan, batas durasi dan akses anonim. tests/dashboard.cjs memeriksa legenda, zoom dan reset. Interval kosong tidak dihitung. Rerata ini tidak menyatakan SLA.
4. [Contoh resmi grafik CPU](https://docs.checkmk.com/latest/images/graphing_cpu_utilization.png) menggunakan area bertumpuk, kisi dan statistik per seri. HWMonitoring membandingkan satu metrik lintas waktu. Zoom roda tetikus, geser bebas dan pin serentak seperti [navigasi grafik Checkmk](https://docs.checkmk.com/latest/en/graphing.html) masih terbuka. Belum ada verifikasi kesetaraan visual Ultimate.

### v17 · Tampilan dashboard per site · 17 Desember 2026

- [CI de79e86](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49973660849/job/154037750224) lulus kalender layanan pada tiga zona, pencocokan API dengan XLSX dan pemulihan 20 tabel.
- Pilih Dashboard → Site → Tampilan tersimpan. Beri nama unik dan simpan. Pindah site, buka lagi tampilan tersebut dari Dashboard atau Customize. Site asal dan tata letak terbarunya harus muncul. Filter teks dan status layanan dikosongkan. Tampilan Services dan NOC lama tetap dapat dibaca.
- Maksimal 30 nama di penyimpanan lokal per identitas atau peran token. Saat daftar sudah berbeda dari ketika dialog dibuka, penyimpanan dan penghapusan ditolak dan daftar dimuat ulang. Uji tests/dashboard.cjs mensimulasikan perubahan di tab lain sebelum penghapusan. Pemeriksaan ini tidak menjamin dua penulisan serentak bersifat atomik. Sinkronisasi filter lintas perangkat dan pembagian ke grup masih terbuka.

### v17 · Daftar tata letak lebih dari 100 entri · 17 Desember 2026

- Periksa server menampilkan salinan sendiri terlebih dahulu. Berikutnya mengambil maksimal 100 salinan bersama setelah ID terakhir dengan parameter after. Periksa server kembali ke halaman awal dan memuat ulang izin. Halaman berikut mempertahankan isian pembaca milik sendiri. Jika tepat 100, permintaan berikutnya bisa kosong dan halaman terakhir tetap tampil.
- Uji 105 salinan bersama, lima privat dan satu milik sendiri di scripts/test-upgrade.py. Periksa pencabutan izin dari halaman pertama dan penolakan kombinasi after dengan id. Uji dashboard memeriksa perpindahan halaman tanpa kehilangan isian.
- [Lab v16](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49963184829) lulus untuk perhitungan interval tetapi gagal menyorot baris saat fokus keyboard. Perbaikan menggunakan listener fokus pada fase capture dengan uji yang sama.

### v17 dan v20 · Salinan server · 17 Desember 2026

1. Dashboard → Atur widget → Periksa server. Admin menyimpan satu tata letak per site atau semua site. Konfirmasi menyalin urutan dan lebar empat kartu. Pilih salinan di perangkat lain dan gunakan Salin ke browser. Perintah ini membuat revisi lokal. Penyimpanan server tidak menghapus revisi lokal.
2. Pembaca tambahan dapat berupa local/hwadmin, ldap/nama atau token/viewer, token/operator, token/admin. Masukkan identitas yang tepat. Semua pemegang token peran terkait berbagi akses. Kosongkan pembaca lalu simpan lagi untuk mencabut akses. Berkas atau salinan lokal yang sudah diterima tidak dapat ditarik kembali. Hak tata letak tidak memberi hak tambahan terhadap data monitoring.
3. Migrasi 26 menyimpan pemilik berdasarkan identitas sesi. GET /api/layouts?site=fixture mengembalikan metadata hingga 100 entri. Tambahkan &id=1 untuk membaca isi dengan pengecekan hak baru, termasuk saat ekspor JSON. POST /api/layouts menerima site, order, wide, reader serta revision 0 untuk pembuatan. Pembaruan memerlukan id dan revisi terakhir milik aktor. Konflik menghasilkan 409. Periksa ulang sebelum mengganti salinan. Filter layanan tersimpan tetap lokal.
4. Uji dashboard mencakup Admin, Viewer terpilih, Operator tanpa akses, penolakan anonim, duplikat, revisi lama dan pembacaan setelah pencabutan. Uji pemulihan membandingkan 16 tabel dan membaca tata letak melalui HTTP pada salinan lab. [Contoh dashboard Checkmk](https://docs.checkmk.com/latest/images/dashboards_responsive_01.png) menampilkan kisi bebas. Panel ini tetap empat kartu dengan dua ukuran, satu pembaca dan pemindahan manual. Belum ada bukti kesetaraan Ultimate.

### v17 · Revisi lokal tata letak · 17 Desember 2026

- [CI v16 · 0148d59](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49915700424) lulus untuk jendela berurutan, bobot sampel, celah dan zoom bersama. Tiga putaran sintetis menerima masing-masing 10.000 laporan. Uji 24 jam masih terbuka.
- Dashboard → Atur widget. Atur urutan dan lebar, buka kembali site, pilih revisi dan Pulihkan revisi. Perubahan dan reset menyimpan hingga sepuluh revisi sebelumnya dalam satu entri v2 per aktor, peran dan site di browser. Pemulihan menambah revisi sehingga bisa dibatalkan. Data v1 tetap tersedia.
- Uji DOM di tests/dashboard.cjs memeriksa batas riwayat, pemulihan, fokus, perubahan di tab lain dan jumlah permintaan. Bila nilai tersimpan sudah berbeda saat dibaca, editor memuat versi terbaru dan meminta pengulangan. Tidak ada jaminan transaksi lintas tab yang menulis tepat bersamaan.
- [Contoh tata letak Checkmk](https://docs.checkmk.com/latest/images/dashboards_responsive_01.png) menempatkan widget berbeda ukuran pada kisi dengan pegangan di sudut. Di sini tersedia empat kartu berlebar ringkas atau penuh. Pengaturan bebas, penyimpanan server, hak berbagi, pencabutan akses dan pengujian visual perangkat tetap terbuka.

### Verifikasi v15–v16 · 16 Desember 2026

- Di detail layanan numerik sebagai admin, pilih Tambah draf lalu Simulasikan dampak. Bandingkan status sekarang dan prediksi dengan nilai serta waktu sampel. Membatalkan draf membersihkan hasil. Aktivasi memeriksa ulang revisi. Sampel bisa berubah antara simulasi dan laporan berikutnya.
- [Acuan Checkmk, bagian 3.1](https://docs.checkmk.com/latest/en/wato_rules.html) menampilkan aturan efektif dan indikator kecocokan per kondisi. Di HWMonitoring tabel dampak hanya mencakup layanan yang dipilih. Urutan aturan, pewarisan folder, indikator per kondisi, riwayat aktivasi dan kesetaraan visual Ultimate belum diverifikasi.
- `scripts/test-upgrade.py` memeriksa bahwa simulasi tidak mengubah objek pemeriksaan dan bahwa konflik membatalkan seluruh grup. `tests/dashboard.cjs` memeriksa tabel dan pembatalan. Uji ini tidak membuktikan kesetaraan tampilan.
- SLA 24 jam mempertahankan `unknown_seconds` sebagai jumlah `unknown_state_seconds` dan `gap_seconds`. Fixture selama 86.400 detik terdiri dari 240 tersedia, 120 gangguan, 180 UNKNOWN dan 85.860 jeda. Penyebut ketersediaan 360 detik. Jendela kosong tidak punya nilai ketersediaan. Pengecualian maintenance dan kalender layanan masih terbuka.

### Rekonsiliasi dan editor v16–v17 · 16 Desember 2026

- Ekspor harian menambahkan lembar Ringkasan SLA. Di SLA 24 jam, G dan H memisahkan UNKNOWN dan jeda dari total D. I adalah durasi terukur. Tanpa sampel grafik, layanan yang ada tetap menghasilkan kedua lembar SLA. Tidak ada grafik buatan. Ketersediaan kosong saat cakupan nol.
- Uji `workbook_sla_check` memeriksa sel XLSX terhadap API untuk layanan kosong dan tiga sampel kedaluwarsa. Masing-masing sampel OK, CRIT dan UNKNOWN berlaku 180 detik. Hasil yang diharapkan 360 detik terukur dan ketersediaan 50%. Permintaan API dan XLSX memakai waktu kueri masing-masing. Pengujian memakai interval yang sudah berakhir supaya durasi tidak berubah.
- [Acuan editor Checkmk 2.5](https://docs.checkmk.com/latest/en/dashboards.html) menyediakan penataan responsif dan pengubahan ukuran bebas. Di sini empat kartu bisa diurutkan dan lebarnya ringkas atau penuh. Buka Atur widget, pindahkan kartu, ganti site, lalu kembali. Urutan dan lebar harus pulih tanpa kueri per kartu. Reset hanya untuk site saat ini. Tata letak lama tidak dihapus.
- `tests/dashboard.cjs` menjalankan handler DOM dengan data sintetis. Uji pointer nyata di beberapa resolusi, berbagi lintas akun dan pencabutan hak ekspor masih terbuka.

**Contoh sintetis.** Gunakan jalur `Wilayah/Cabang`. Pada Wilayah isi tag `jenis=server,zona=timur`, pada Cabang isi `zona=barat`. Nilai efektif jenis berasal dari Wilayah, zona dari Cabang. Jika zona diisi lagi pada tingkat host, sumber menjadi host. Menutup dialog membuang simulasi.

`POST /api/folder-preview` hanya untuk Admin. Endpoint menerima site, pasangan ID dan revisi, satu jalur dengan 1–8 tingkat, serta pengecualian bersama untuk host terpilih. Draf tidak mengubah konfigurasi dan tetap melalui audit permintaan. Tolak ID ganda atau jalur invalid dengan 400, akses tanpa peran Admin dengan 403, serta revisi lama atau site yang tidak cocok dengan 409.

**Bukti untuk diperiksa** — [uji dashboard dan navigasi](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49752369391/job/153266655869) dan [uji gabungan termasuk pratinjau](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49752916065). Status di bawah merekam audit awal sebelum perubahan ini.

Angka v11–v20 menyatakan urutan pekerjaan. Versi paket saat ini 0.3.0. Acuan historis desain berada pada [e9fd44a737](https://github.com/Dot-Dodik/HWMonitoring/tree/e9fd44a73755d4819de5b5af72343eb1863870e051f2302174abf60bf0befc33). [PRD](PRD.md) dan [catatan Upgrade 1](UPGRADE1-STATUS.md) tetap berlaku. Jangan menutup v8, v9 atau v10 hanya karena pekerjaan desain dimulai.

## Dasar evaluasi

Tujuh dokumen audit lokal mencakup pengamatan UI (01), matriks fitur (02), sistem desain (03), navigasi (04), AddOn (05), performa (06) dan rancangan tahap (07). Perbandingan Checkmk Community terbatas pada referensi visual halaman host. Kemampuan Ultimate adalah sasaran yang perlu dirinci dan diuji. Tidak ada audit langsung seluruh menu Ultimate.

Matriks 02 memuat **53 butir**. Sebanyak 12 terlihat berfungsi dalam lingkup audit, 16 terlihat sebagian dan 25 belum diperiksa. Tidak ada yang dinyatakan hilang secara pasti. Hitungan ini tidak mengukur persentase kesetaraan. NOC muncul sebagai navigasi dan sebagai integrasi. Kolom berikut mempertahankan hasil pengamatan awal sebelum verifikasi kode.

| Area | Terlihat | Sebagian | Belum diperiksa |
|---|---|---|---|
| Navigasi | Sidebar, Header, Breadcrumb, Search global, Monitor | Setup, Customize, Notifikasi, NOC Command Center | User menu |
| Monitoring | All Services | Main dashboard, All Hosts, Problems | Host detail, Service detail, History, Performance graph, Inventory, Availability, SLA |
| Administration | — | Host management, Service discovery, Agent management | Folder hierarchy, Host attributes, Host tags, Rulesets, User management, Permissions, Pending changes, Activate changes |
| Native AddOn | — | NOC, Excel Exporter | Cardbook, WhatsApp, Telegram, Email, Escalation, Scheduled reports, Custom cmkagent-rust |
| Visual design dan interaksi | Layout, Warna, Typography, Icon, Spacing, Filter | Table density, Dropdown, Modal, Pagination | Responsive design, Context menu |

## Hasil pencocokan dengan kode

| Temuan | Bukti kandidat | Keputusan |
|---|---|---|
| Daftar host tercampur dengan pengelolaan pada audit 01 | [Navigasi](web/index.html#L1067), [matriks](web/index.html#L1790) dan [peralihan mode](web/index.html#L1894) memisahkan isi tetapi keduanya mengaktifkan goHosts | Uji kedua alur secara terpisah. Pindahkan operasi administratif ke Setup. |
| Detail layanan, grafik dan responsivitas belum diperiksa auditor | [Grafik](tests/dashboard.cjs#L123), [1.000 host dan penelusuran kembali](tests/dashboard.cjs#L507), [Chrome](tests/dashboard.cjs#L565) dan [login](tests/dashboard.cjs#L626) memiliki uji sintetis | Pertahankan cakupan ini. Uji layar sempit dengan nama panjang dan data kosong. |
| Tampilan tersimpan | [Penyimpanan browser](web/index.html#L1124) tersedia | Pisahkan preferensi lokal dari berbagi dashboard lintas perangkat. |
| Pengaturan massal dan histori | [Router](src/bin/server.rs#L521) menangani perubahan grup, histori, kontak, Accept All dan aturan pemeriksaan | Tambahkan draf, pratinjau dampak dan aktivasi lintas objek. Riwayat edit saja belum membuktikan aktivasi atomik. |
| Ekspor dan SLA | [Ekspor](src/export.rs) mengenali 15 durasi langsung. Empat durasi jadwal didukung. [Uji laporan](scripts/test-delivery.py) tersedia | Bandingkan tujuh cakupan AddOn, target jamak dan kalender layanan. |
| Custom agent | [Uji migrasi dan agen](scripts/test-upgrade.py) mencakup rescan, penerimaan, ignored dan vanished | Pertahankan pilihan layanan agen. Jangan memaksa pemilihan ulang. |
| Kanal dan eskalasi | [Pengiriman](src/delivery.rs) dan [aturan](src/rules.rs) memiliki implementasi | Verifikasi penerima, jeda, jam lokal dan duplikasi dengan simulator saja. |

Bukti pada SHA acuan meliputi [UI dan Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49718265128/job/153155252266), [lab terisolasi](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49718265128/job/153155252695), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49718265129) dan [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49718265134). Uji singkat dan pemulihan delapan tabel belum memenuhi syarat 24 jam dan pemulihan seluruh mesin.

## Urutan implementasi

P0 wajib sebelum melanjutkan ke pekerjaan yang bergantung padanya. P1 memperluas fungsi. Setiap tahap membutuhkan bukti positif dan negatif pada SHA yang sama. Seluruh pengujian menggunakan lab sintetis tanpa tujuan eksternal. Tidak ada izin merge, rilis, deployment, akses produksi atau penulisan ke repositori referensi.

### v11 · Navigasi dan tampilan dasar · P0

**Prasyarat** — Komponen web saat ini dan matriks peran.

Pisahkan Monitor › Overview › All Hosts dari Setup › Hosts › Host management. Arahkan Hosts ke matriks. Pindahkan Poll workers, Add host dan edit ke Setup. Buat panel ringkasan kanan yang dapat dilipat, kelompokkan tindakan di toolbar, perbaiki favicon 404. Pertahankan tema dan fokus keyboard.

**Uji penerimaan** — Uji 390, 1.024, 1.440 serta 925 piksel saat toolbar membungkus. Setiap layar memiliki satu penanda aktif sesuai breadcrumb. Escape memulihkan fokus. Viewer tidak mendapat aksi admin. Cegah hilangnya filter ketika kembali dari detail.

### v12 · Dashboard operasional · P0

**Prasyarat** — v11 dan agregat site.

Pisahkan dashboard dari daftar Services. Sediakan widget host, layanan bermasalah, laporan terlambat, tren dan waktu pembaruan. Tampilkan keadaan memuat, kosong, gagal dan data lama.

**Uji penerimaan** — Bandingkan total terhadap seluruh site saat halaman berisi 50 baris. Simulasikan respons terlambat dan pergantian site. Respons lama tidak boleh menimpa filter terkini. Jangan menampilkan ONLINE sebagai bukti ping UP.

### v13 · Pengelolaan host · P0

**Prasyarat** — v11, ID host, revisi, izin.

Bangun pohon folder, tag, atribut dan pewarisan. Tampilkan sumber nilai efektif dan pengecualian lokal. Siapkan model draf sebelum menghubungkan editor.

**Uji penerimaan** — Uji nama sama di dua site, pindah folder, siklus, perubahan massal dan konflik revisi. Pratinjau harus menyebut objek terdampak. Jangan mengaktifkan editor draf terhadap konfigurasi aktif sebelum v15.

### v14 · Layanan dan discovery · P0

**Prasyarat** — v13 dan parser agen.

Pertahankan Add Host → Rescan → Accept All untuk cmkagent-rust. Bedakan monitored, new, ignored dan vanished. Tampilkan hasil perbandingan dan detail status, nilai, histori serta waktu pengamatan.

**Uji penerimaan** — Ulangi rescan dua kali. Tidak ada duplikasi atau pengaktifan ignored. Jika data berubah sejak pratinjau, tolak penerimaan lama. Payload tidak valid tidak menghapus hasil terakhir.

### v15 · Rulesets dan Activate Changes · P0

**Prasyarat** — v13–v14 dan transaksi PostgreSQL.

Definisikan prioritas, cakupan dan simulasi aturan. Kelompokkan draf berdasarkan revisi dasar. Validasi seluruh perubahan, tampilkan dampak, minta persetujuan sesuai peran dan simpan versi aktif serta jejak audit.

**Uji penerimaan** — Buktikan bahwa dua editor tidak saling menimpa. Satu entri invalid menggagalkan seluruh transaksi. Uji pembatalan draf dan pemulihan versi terdahulu. ACK operasional tetap terpisah dari aktivasi konfigurasi.

### v16 · Grafik, availability dan SLA · P1

**Prasyarat** — v14 dan agregasi waktu.

Tambahkan zoom, pembanding periode dan kalender layanan. Bedakan waktu tersedia, gangguan, UNKNOWN, celah data dan maintenance. Nyatakan zona waktu dan penyebut perhitungan.

**Uji penerimaan** — Cocokkan UI, API dan workbook untuk hari tanpa data, downtime bertumpuk dan rentang lintas hari. Nol cakupan harus tampil tanpa nilai SLA. Jumlah durasi per jam harus sesuai total harian.

### v17 · Editor dashboard dan tampilan · P1

**Prasyarat** — v12, v16 dan izin objek.

Atur posisi dan ukuran widget melalui mouse atau keyboard. Simpan versi, pemilik, filter dan izin berbagi. Pertahankan tampilan lokal sampai migrasi berhasil.

**Uji penerimaan** — Uji pemilik, pembaca dan pengguna tanpa akses. Pencabutan hak berlaku juga pada ekspor. Batasi jumlah kueri dan cegah satu permintaan per widget saat refresh.

### v18 · Integrasi AddOn native · P1

**Prasyarat** — v8 terbuka, v11–v16, antrean dan audit.

Lengkapi matriks NOC, Cardbook, ekspor dan eskalasi pada bagian berikut. Gunakan Rust dan data internal. Repositori AddOn dan agen hanya menjadi referensi baca.

**Uji penerimaan** — Setiap baris memerlukan hasil pembanding, kegagalan terkontrol dan uji izin. Catat selisih serta keputusan pemilik. Jangan menandai setara selama masih ada cakupan yang belum dipetakan.

### v19 · Kapasitas satu server · P0

**Prasyarat** — v9 terbuka dan pola beban v12–v18.

Ukur ingest bersamaan dengan pencarian, dashboard dan ekspor pada 1.000, 5.000 lalu 10.000 host. Verifikasi hasil per profil di bawah.

**Uji penerimaan** — Jalankan gangguan worker, jaringan dan penyimpanan dalam uji terpisah. Periksa antrean pulih, laporan hilang dan duplikasi. Jangan menyambung sesi yang terputus menjadi bukti kontinu.

### v20 · Kesiapan operasional · P0

**Prasyarat** — v10 terbuka dan bukti v11–v19.

Uji instalasi Ubuntu dan OMV di mesin lab terpisah, migrasi, backup, restore, pergantian versi dan pemulihan image lama dengan database yang kompatibel. Dokumentasikan hak akses, TLS, retensi, lisensi dan observabilitas.

**Uji penerimaan** — Pulihkan volume, konfigurasi, kredensial lab dan antrean tanpa pengiriman ulang. Cabut sesi salinan. Ukur waktu pemulihan dan kehilangan data terhadap target yang disepakati. Wajib ada hasil uji operator dan keputusan rilis terpisah.

## Matriks pembuktian AddOn

| Area | Skenario sintetis | Bukti minimum |
|---|---|---|
| NOC | INFRA dan endpoint terlambat, baterai dan penyimpanan, wallboard | Urutan, kelas, usia sampel serta jumlah alarm sesuai fixture, termasuk host di luar halaman |
| Cardbook | Dua editor, kontak kosong, akses terbatas | Konflik ditolak dan kontak disamarkan sesuai peran |
| Excel | Petakan tujuh cakupan dari [AddOn](https://github.com/Dot-Dodik/AddOn-cmk-Rust) pada revisi yang dicatat. Uji 14 preset referensi dan satu opsi lama, offline, SLA serta loss dan latency multi-target | Bandingkan nama kolom, baris, nilai, grafik, zona waktu dan cakupan filter. Tandai ekspor halaman secara eksplisit |
| Jadwal dan eskalasi | WIB, WITA, WIT, akhir pekan, cooldown, ACK, gangguan provider dan pengulangan | Simulator email, WhatsApp dan Telegram mencatat penerima fiktif yang benar, waktu dan ID korelasi tanpa duplikasi |
| [Agen custom](https://github.com/Dot-Dodik/cmkagent-rust) | Dua snapshot identik, satu layanan diabaikan dan satu menghilang | Hasil UI cocok dengan data tersimpan dan daftar pilihan agen |

### Excel native · 16 Desember 2026

Acuan baca [portal AddOn](https://github.com/Dot-Dodik/AddOn-cmk-Rust/blob/main/crates/cmk-exporter/src/portal.html), blob Git `e2762cf33d2462471f711f95a3f879deecd49eab`. Pemetaan ini membandingkan pilihan dan alur. Belum ada pembandingan tampilan berdampingan atau verifikasi kesamaan workbook dengan sumber.

| Cakupan AddOn | Implementasi dan kesenjangan |
|---|---|
| live_services | Laporan → Excel → Status layanan terkini. Host enabled dan layanan aktif saja. Waktu UTC, nilai numerik, satuan dan status laporan CURRENT, STALE atau VANISHED. Belum ada pemilih daftar layanan. |
| alerts | Laporan → Excel → Riwayat kejadian. Jendela tetap 24 jam, termasuk discovery, perubahan status dan kejadian lain termasuk ACK. Teks bebas dikecualikan. Rentang kustom masih terbuka. |
| service_sla | Laporan → Excel → SLA layanan. Satu baris per layanan aktif pada host enabled, maksimal 500 layanan per site atau host. Lembar detail per jam tetap di detail layanan. |
| host_sla | Laporan → Excel → SLA host. Observasi eksplisit di lab, durasi per status dan cakupan 24 jam. [Exporter AddOn](https://github.com/Dot-Dodik/AddOn-cmk-Rust/blob/main/crates/cmk-exporter/src/main.rs) (blob `e6e05ba1a533ee07f397d46b348d4089fd1e0ff4`) memakai statehist host, membedakan UP, DOWN, UNREACHABLE dan tidak terpantau. Sampel layanan tidak cukup untuk menyimpulkan riwayat host. |
| rrd | Detail layanan → XLSX dari sampel dan agregat internal. Belum ada nilai terakhir per bucket. |
| rrd_matrix | Laporan → Excel → Matriks dan grafik. Satu host, 2–8 layanan numerik aktif dengan satuan sama. Bandingkan loss (%) dan latency (ms) dalam workbook terpisah. Belum ada pemilih rentang atau pengelompokan otomatis menurut target. |
| full | Gabungan 24 jam untuk satu host atau 2–50 host dalam satu site dengan lima lembar dasar. Dua lembar tambahan untuk matriks dan grafik bila dipilih. Rentang kustom, pola nama host dan kesamaan visual masih terbuka. |

`GET /api/reports/xlsx?scope=live_services&site=fixture&host=node-1` menerima Viewer ke atas. Site wajib. Matriks memerlukan satu host. Workbook gabungan menerima satu host atau daftar nama persis. Filter ini tidak memberikan pemisahan hak akses per site. Untuk cakupan selain matriks dan workbook gabungan, tanpa host hasil mencakup seluruh site terpilih meskipun tabel inventaris berpaginasi. Ekspor berbagi dua slot proses dengan workbook layanan. Respons kosong 404, parameter salah 400, melewati batas 413 tanpa pemotongan (500 host atau layanan untuk SLA, 10.000 baris untuk status dan kejadian). Batas ini menghitung baris, bukan kapasitas host.

Uji `scoped_workbooks` memeriksa 1.515 layanan pada 68 host sintetis, 23 layanan satu host, waktu kejadian, catatan privat dan overflow. `tests/dashboard.cjs` memeriksa akses Viewer, permintaan anonim, pilihan host dan hasil kosong. Bukti ini belum mencakup pengujian 10.000 host selama 24 jam.

### Uji SLA layanan dan perbandingan metrik

- `scope=service_sla` menghitung 24 jam hingga waktu kueri. Gunakan masa berlaku sampel 180 detik seperti detail. Bila terukur nol, kolom ketersediaan kosong. Data yang sudah dipadatkan tanpa durasi status tidak dipakai untuk mengisi celah.
- `scope=rrd_matrix` memakai nama layanan persis dengan pemisah `||` seperti portal referensi. Form menampilkan pilihan dari inventaris host pada halaman saat ini. Urutan kolom mengikuti urutan permintaan. Setiap titik adalah rerata sampel pada interval lima menit, termasuk nilai nol, selama 24 jam. Interval tanpa nilai dibiarkan kosong. Nama yang berisi pemisah tidak ditawarkan. Grafik tidak menggabungkan satuan.
- `comparison_workbooks` memeriksa 50 detik tersedia, 180 detik gangguan dan 180 detik UNKNOWN, cakupan kosong, 288 interval, dua seri, urutan terbalik, rata-rata, target hilang, duplikasi dan satuan berbeda. Uji DOM memeriksa penggantian cakupan, validasi dan nama unduhan. Verifikasi visual Excel dan perbandingan dengan ekspor AddOn nyata tetap terbuka.

### SLA host · 17 Desember 2026

- Migrasi 24 menambahkan riwayat terpisah. [Kontrak API](PRD.md#sla-02--observasi-host-eksplisit) memerlukan Admin untuk menulis. Tidak ada perubahan pada agen. Tanpa sumber observasi, seluruh rentang tidak terukur.
- `host_history_check` memeriksa durasi 300 detik UP, 60 DOWN, 60 UNREACHABLE dan 85.980 tidak terukur. Host dengan heartbeat tanpa observasi harus menghasilkan cakupan nol. Periksa konflik revisi, batas peran, pause dan restore tabel berisi data.
- Acuan [Availability Checkmk](https://docs.checkmk.com/latest/en/availability.html) menyertakan tampilan timeline. Kandidat baru menyediakan pilihan ekspor dan tabel XLSX. Uji visual berdampingan, pengumpulan status independen, pemilihan rentang, maintenance dan validasi kapasitas tetap terbuka. Laporan belum setara dengan histori Livestatus.

### v18 · Cari layanan bersama · 17 Desember 2026

- [CI ac14ea7](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49926349570) lulus uji akses tata letak, pembacaan setelah pencabutan, konflik revisi dan pemulihan 16 tabel.
- Di Laporan → Excel → banyak host, centang 2–8 host lalu klik Cari layanan bersama. Pilih saran pada kolom grafik. Mengubah pilihan menghapus nama dan mengabaikan respons lama. Tanpa grafik masih dapat memilih hingga 50 host.
- Viewer dapat memanggil `GET /api/reports/metrics?site=compare&hosts=peer,probe`. Satu kueri memeriksa nama dan satuan di seluruh host aktif. Hasil kosong jika target hilang. Duplikat dan jumlah di luar batas ditolak. Unduhan selalu memvalidasi lagi. Uji lab mencakup perbedaan satuan, izin, respons terlambat dan isi workbook. Pilihan eksplisit masih berbeda dari pola host AddOn.

### v18 · Pemilihan banyak host · 17 Desember 2026

- Prasyarat [filter riwayat host](https://github.com/Dot-Dodik/HWMonitoring/commit/0c17bfe9410353866a23d6d3eee843267abd751848498a30ec6dd63c36b4cfa6). Di Laporan → Excel pilih site dan Workbook gabungan · banyak host. Centang 2–50 host pada halaman yang sama. Perubahan site mengosongkan pilihan. Batas 500 layanan dan 10.000 kejadian berlaku untuk seluruh pilihan.
- Contoh sintetis `GET /api/reports/xlsx?scope=full&site=compare&hosts=peer,probe&metric=Loss%20A`. Tanpa `metric` tersedia lima lembar. Dengan grafik, pilih 2–8 host dengan layanan numerik aktif yang sama dan satuan identik. Urutan seri mengikuti parameter hosts. Layanan atau host hilang menghasilkan 404. Duplikat, satuan campuran dan kombinasi dengan host atau services menghasilkan 400.
- Uji penerimaan melalui `scripts/test-upgrade.py` dan `tests/dashboard.cjs` di Rust and Compose. Periksa isolasi site, pengecualian host lain, nilai dan urutan seri serta reset pilihan. Portal AddOn memiliki hostRegex. Di sini pilihan eksplisit terbatas pada halaman aktif dan pengguna dapat mengetik atau mencari nama layanan. Pemilihan lintas halaman, kesetaraan visual Ultimate dan pemeriksaan di Excel masih terbuka.

### v19 · Sebaran layanan dan pembacaan bersamaan · 17 Desember 2026

[Baseline e492193](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49936782505/job/153914220993) menggunakan satu koneksi bersama untuk pencarian dan dashboard. Pada 10.000 host × 10 layanan, p95 ingest 8,287 ms, pencarian 409,154 ms, dashboard 266,597 ms, ekspor 239,658 ms dan pengiriman hingga terbaca 479,674 ms. Pemulihan PostgreSQL sintetis mencatat pembacaan 0,599 detik dan hasil tulis terlihat 0,605 detik. Tiga sampel bertahan setelah proses berhenti. Smoke hanya memverifikasi 900 sampel.

- Server kini membuka satu koneksi PostgreSQL tambahan untuk pencarian teks pada dashboard dan NOC. Worker tetap tanpa koneksi pencarian. Pernyataan SQL disiapkan terpisah per koneksi. Perhitungkan satu slot tambahan per proses HTTP.
- Setelah tiga tahap awal, aktifkan 20 layanan tambahan pada 5.000 host terakhir. Pastikan 5.000 × 10 + 5.000 × 30 = 200.000 layanan. Pada setiap tahap simpan jumlah sampel per layanan sebelum gelombang dan pastikan bertambah tepat satu. Hanya basis data uji sementara yang memakai tabel wave_baseline.
- Bandingkan keluaran concurrent per ukuran di job isolated-benchmark. Perbedaan runner dan cache membatasi kesimpulan sebab akibat. Pengukuran loopback ini tidak membuktikan kapasitas produksi atau uji kontinu 24 jam.

### v19–v20 · Pengujian kapasitas dan pemulihan · 17 Desember 2026

- [CI 05eb14c](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49927652926) lulus pemilihan metrik lintas host dan pemulihan 16 tabel. Profil baru diuji dalam job isolated-benchmark melalui `python3 scripts/benchmark.py`, `python3 scripts/endurance.py smoke` dan `python3 scripts/test-upgrade.py` pada loopback.
- Profil concurrent memakai basis data baru yang bertambah dari 1.000 ke 5.000 lalu 10.000 host, masing-masing 10 layanan aktif. Setelah discovery dan ANALYZE, 20 gelombang per ukuran menjalankan delapan penulis, satu pengirim uji, pembacaan dashboard, pencarian dan ekspor XLSX 20 host. Cache tidak dikosongkan. Pencarian site dan teks host+CPU memakai kueri dashboard yang sama dengan UI. Periksa jumlah baris ekspor dan jumlah sampel per layanan.
- Periksa p95 dan maksimum dalam milidetik. ingest mengukur respons HTTP seluruh laporan. probe_to_dashboard mengukur sejak klien mulai mengirim satu host per gelombang hingga menerima nilai CPU baru dari pencarian. Ini batas atas untuk 20 pengamatan per tahap. exact_search mencakup pembacaan respons tersebut. dashboard dan xlsx diukur terpisah. Waktu render browser, beban tidak merata 200.000 layanan dan kontinuitas 24 jam tetap terbuka. Lulus uji fungsional tidak menjamin target waktu.
- Pemulihan mencatat read_seconds dan write_visible_seconds dari awal pg_restore hingga inventaris terbaca dan tiga nilai baru terlihat di dashboard. Setelah proses server berhenti, periksa ketiga sampel di PostgreSQL, antrean tetap dan manifest asli utuh. Hasil tidak mencakup pemulihan volume, sistem operasi atau syarat RPO/RTO.
- Bukti 24 jam baru harus memiliki run_id konsisten dan verified_samples kumulatif per putaran. Pemeriksaan database membandingkan jumlah, identitas layanan unik dan nilai terkini sejak awal putaran. Lihat UPGRADE1-STATUS.md. Jangan menyatakan lulus berdasarkan fixture parser atau smoke.

### v19 · Ekspor saat ingest

Di lab loopback 1.000 host, `scripts/benchmark.py` memulai unduhan 20 host × 25 layanan bersamaan dengan delapan penulis dan pembacaan dashboard. Periksa isi lembar status dan SLA, ukuran dan durasi respons serta penolakan 525 layanan (413). Satu unduhan tidak mengukur p95 ekspor atau membuktikan kontinuitas 10.000 host selama 24 jam.

Pada [ef78182](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/49892637093/job/153757416138), penyiapan 1.000 host mendapat HTTP 429 sebelum ekspor karena sembilan pekerja berbagi delapan slot ingest. Pisahkan satu pembaca dari delapan pengirim. Pertahankan pemeriksaan 1.000 respons 204 tanpa mengulang permintaan yang ditolak.

### v20 · Antrean setelah pemulihan di PostgreSQL sementara

Rust and Compose menjalankan `scripts/test-upgrade.py`. Di basis data sementara, buat satu pekerjaan tertunda dan satu selesai untuk masing-masing antrean kontak dan webhook. Bandingkan 14 tabel setelah restore, cabut sesi salinan, lalu periksa ulang isi kedua antrean dan Cardbook setelah server salinan berhenti. Tidak ada tujuan pengiriman yang dikonfigurasi. Catat `restore_probe_seconds` dari pg_restore sampai proses pemeriksaan HTTP dan penghentian server salinan selesai. Angka ini tidak mengukur pemulihan sistem penuh. Pengiriman oleh worker aktif, pemulihan volume serta konfigurasi VM Ubuntu dan OMV tetap terbuka.

### Workbook gabungan · 17 Desember 2026

1. Buka Laporan → Excel, pilih site, satu host dan Workbook gabungan. Tanpa seri grafik, periksa Ringkasan, Status layanan, SLA host 24 jam, SLA layanan 24 jam dan Kejadian 24 jam.
2. Untuk menambah Matriks dan Grafik, pilih 2–8 layanan aktif bersatuan sama dari satu host pada halaman inventaris. Interval tanpa data tetap kosong. Hanya seri yang dipilih masuk grafik, sedangkan tabel layanan tetap mencakup layanan aktif host tersebut.
3. `GET /api/reports/xlsx?scope=full&site=compare&host=probe` membutuhkan Viewer atau lebih tinggi. Contoh parameter tambahan `services=Loss%20B%7C%7CLoss%20A`. Batas 500 layanan dan 10.000 kejadian berlaku sebelum berkas dibuat. Kegagalan satu bagian membatalkan seluruh unduhan.
4. Satu koneksi tambahan per ekspor gabungan memakai transaksi PostgreSQL baca saja REPEATABLE READ dengan batas 12 detik per pernyataan. Dua slot ekspor dibagi dengan laporan lain. Pembuatan berkas berlangsung setelah transaksi berakhir.
5. Uji `comparison_workbooks` membandingkan jumlah baris, waktu akhir SLA, urutan lembar dan referensi grafik. Uji DOM memeriksa pilihan kosong, satu dan dua seri, hak Viewer dan penolakan anonim. Perbandingan dengan [exporter AddOn](https://github.com/Dot-Dodik/AddOn-cmk-Rust/blob/main/crates/cmk-exporter/src/main.rs) sebatas alur dan susunan data. Verifikasi visual di Excel, biaya transaksi saat beban puncak dan perbandingan isi lintas implementasi masih terbuka.

## Ukuran penerimaan kapasitas

Angka dari audit 06 adalah usulan sasaran. Catat CPU, RAM, disk, versi, hash binary, retensi dan jumlah klien sebelum mulai. Tentukan batas sumber daya dan kondisi penghentian pada mesin lab. Ukur PostgreSQL dan sistem operasi secara terpisah dari RSS server Rust.

| Profil | Kriteria |
|---|---|
| Inventaris | 10.000 host dan 100.000 layanan sebagai skenario dasar. Ulangi dengan 200.000 layanan dan distribusi tidak merata |
| Daftar host dan layanan | p95 API ≤ 1,5 detik dan p95 render ≤ 1 detik sesudah respons diterima |
| Filter umum | p95 ≤ 1 detik. Catat jenis filter, indeks, jumlah hasil dan kondisi cache |
| Ingest | p95 sejak diterima sampai terlihat ≤ 30 detik tanpa kehilangan laporan saat lonjakan terkendali |
| Kontinuitas v9 | 720 putaran × 10.000 host, interval 120 detik, tiga metrik per host. Wajib 7.200.000 laporan, 722 baris JSONL dan verifikasi hash binary |

Ikuti [prosedur lab](UPGRADE1-STATUS.md) dan [pemeriksa](scripts/verify-endurance.py). Uji 24 jam merupakan syarat minimum. Perluasan sampai 72 jam bersifat opsional. Laporan harus memisahkan latensi permintaan dari waktu sampai data terlihat. Pemeriksa kontinuitas saja tidak menilai seluruh target p95 di atas.

## Serah terima

1. Periksa PR terbuka, HEAD, CI dan pekerjaan aktif. Jika ada perubahan bersamaan, cocokkan ulang sebelum menulis.
2. Mulai v11 dengan uji navigasi untuk login lokal, token dan LDAP simulasi. Rekam tujuan, breadcrumb, menu aktif dan kondisi filter sebelum mengubah UI. Gunakan data sintetis.
3. Catat SHA, perubahan, perintah uji, hasil, bukti CI dan bagian yang belum diuji untuk setiap tahap. Jangan mencantumkan identitas pengguna, alamat perangkat atau kredensial.
4. Jika kuota terputus, lanjutkan dari uji terakhir yang belum lulus. Hentikan perubahan bila PR ditutup atau pekerjaan tuntas.

## Uji fisik terbatas v10–v20 · OMV

Uji v9 selama 24 jam ditunda untuk percobaan ini. Status penerimaan kapasitas v19 tetap terbuka. Gunakan mesin lab terpisah dengan Docker Compose yang mendukung configs.content, Git, Python 3 dan curl. Siapkan image dan dependensi build sebelum uji. Gunakan jaringan lab terisolasi. Pastikan proyek hwmon-v20-lab, volume dengan awalan hwmon-v20-lab_ dan port 18444 belum dipakai. Gunakan checkout Git bersih dan tetap pada revisi yang sama.

```sh
sh scripts/omv-lab.sh init IP_PRIVAT_LAB
sh scripts/omv-lab.sh start
sh scripts/omv-lab.sh check
```

Ganti IP_PRIVAT_LAB dengan IPv4 mesin lab. Build Rust dapat memakai lebih banyak memori daripada batas runtime. Profil memakai PostgreSQL sendiri, server di jaringan internal dan Caddy pada HTTPS 18444. Tanpa collector fisik. Perintah check memverifikasi TLS, menyalin CA publik ke .git/omv-lab-root.crt lalu mengirim satu laporan sintetis. Jalankan sebelum mengaktifkan TOTP karena verifikasi menggunakan token Admin. Untuk akses browser percayai hanya CA lab di profil uji, periksa fingerprint dari konsol lab. Aktivasi hwadmin memakai ADMIN_TOKEN dari .env lokal. Simpan .env secara privat. Google dan TOTP default OFF.

1. v10–v13. Periksa login, navigasi keyboard, dashboard site lab, pencarian demo-omv dan pratinjau folder.
2. v14–v15. Periksa discovery dan Accept All. Jalankan check lagi, periksa duplikasi layanan, buat draf ambang lalu tinjau dampak dan batalkan.
3. v16–v18. Periksa sampel CPU 96, memori 81, disk 21, celah histori, simpan tata letak lalu bandingkan ekspor dengan data layar. Laporan tunggal akan menjadi STALE setelah 180 detik.
4. v19–v20. Catat sumber daya dan SHA. Jalankan sh scripts/omv-lab.sh stop lalu start. Periksa host, pengaturan dan login sebelum mengirim sampel baru. Stop mempertahankan volume. Untuk melanjutkan gunakan start pada checkout yang sama.

CI memeriksa tiga sampel sebelum ingest ulang, membandingkan CA setelah restart, lalu memulihkan dump pada volume baru di proyek terpisah. Seluruh tabel publik dibandingkan sebelum server salinan dinyalakan. Dashboard salinan harus menampilkan demo-omv. Skenario ini memakai database sintetis sebelum aktivasi pengguna. Pemeriksaan operator, persistensi seluruh data, restore VM Ubuntu/OMV, rollback image, kesetaraan Ultimate dan 24 jam kontinu memerlukan bukti tersendiri.

### v10/v20 dan v13 · 26 Desember 2026

[CI c9bc448](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51892309339/job/160436351264) lulus restart, perbandingan CA, restore ke volume baru dan pembacaan dashboard sebelum ingest ulang. Lingkup uji mencakup Compose di runner Linux dengan data sintetis sebelum aktivasi. Pemulihan VM dan rollback image masih terbuka.

Di Setup, pilih host satu site, buka Pratinjau folder, periksa hasil dan pilih Jadikan hasil sebagai acuan. Ubah jalur, tag atau atribut dan periksa lagi. Bandingkan penambahan, penghapusan, perubahan nilai serta perpindahan sumber meski nilainya sama. Acuan hanya berlaku selama dialog terbuka. Draf persisten dan aktivasi konfigurasi folder masih terbuka.

### v13 · Draf folder per Admin

Migrasi 42 menyimpan satu draf per aktor, site dan kumpulan ID host. Periksa hasil lalu Simpan draf. Pilih kembali host yang sama dan Buka draf tersimpan. Setelah perubahan revisi host, periksa ulang simulasi terhadap host terkini. Konflik penyimpanan menghasilkan 409. Buka kembali draf sebelum menyunting versi baru. Draf belum mengubah konfigurasi aktif. Uji UI mencakup pembukaan ulang dan dua penulis bersamaan. [CI pembanding ea17fb8](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51893080188).

### v13 · Pemindahan cabang draf

[CI 1aff69c](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51896074302) lulus untuk penyimpanan draf. Migrasi 43 menyusun pohon per Admin dan site dari jalur draf. Di Pratinjau folder pilih Pohon draf saya, muat pohon dan periksa ID host terdampak. Isi jalur tujuan lengkap. Induk harus ada dengan pewarisan konsisten. Tujuan yang telah dipakai, siklus, kedalaman lebih dari delapan dan snapshot lama ditolak. Setelah pindah buka kembali draf. Aktivasi konfigurasi host tetap menunggu v15.

### v15 · Aktivasi metadata folder

[CI b70ff7c](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51899873581) lulus termasuk konflik dua editor dan penolakan siklus pohon draf. Migrasi 44 menambahkan riwayat aktivasi dan referensi pada host. Admin memeriksa simulasi, menyimpan draf, memilih Aktifkan draf tersimpan lalu mengonfirmasi daftar host. Transaksi memeriksa isi dan revisi draf serta semua revisi host, mencatat aktor, waktu, jalur, nilai efektif dan asalnya, lalu memperbarui referensi dan revisi host. Penerapan ambang dari folder serta pemulihan versi lewat UI tetap terbuka.

### v15 · Pemulihan metadata folder

[CI 2452e8a](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51900848022/job/160463704114) lulus untuk aktivasi, konflik dan peran. Pilih kembali kumpulan host yang sama, buka Pratinjau folder → Buka draf tersimpan → Riwayat aktivasi saya. Daftar menampilkan maksimal sepuluh aktivasi Admin tersebut di site ini. Penanda aktif berarti seluruh pilihan masih merujuk aktivasi itu. Pratinjau pemulihan menggunakan revisi host terkini. Pembanding otomatis tersedia jika versi aktif bersama ada di daftar. Simpan hasil pemeriksaan lalu konfirmasi aktivasi untuk mencatat versi baru. Pembatalan konfirmasi mempertahankan draf dan konfigurasi aktif. Lingkup pemulihan mencakup jalur, tag, atribut serta sumber pewarisan. Ambang layanan tetap mengikuti pengelolaan aturan layanan.

### v15 · Ambang persentase folder · 26 Desember 2026

[CI 6a3fbfd](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51905588840/job/160478816635) lulus untuk pemulihan versi folder. Migrasi 45 menyimpan ambang efektif pada host saat aktivasi. Gunakan atribut hw.cpu_pct=75/90, hw.memory_pct=80/95 atau hw.disk_pct=85/95. Setiap pasangan harus memenuhi 0 ≤ WARN < CRIT ≤ 100. Prioritas dari tertinggi ke terendah adalah aturan layanan dengan unit sesuai, nilai lokal host, folder terdalam, induk lalu status agen. Ambang berlaku pada laporan native baru untuk CPU, Memory dan Filesystem / dalam persen. Aktivasi lama memerlukan pemeriksaan dan aktivasi ulang agar ambang diterapkan. Mengaktifkan draf tanpa atribut ambang menghapus ambang folder. Histori lama, replay dan pemeriksaan custom berada di luar cakupan evaluasi ini.

### v15 · Metrik native tambahan · 26 Desember 2026

[CI 14e5e23](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51912671484/job/160501326821) lulus untuk ambang persentase bawaan. Untuk ID layanan native tambahan gunakan atribut hw.metric.Radio=dBm/-70/-80 atau hw.metric.Delay=ms/20/40. ID peka huruf besar kecil dan seluruh kunci maksimal 100 karakter. Ambang berlaku jika unit laporan sama persis dengan %, °C, dBm, ms atau s yang dipilih. WARN lebih tinggi daripada CRIT berarti nilai rendah memicu alarm. Nilai kosong tetap UNKNOWN. Pratinjau menunjukkan arah perbandingan. Prioritas aturan layanan dan aktivasi mengikuti bagian sebelumnya. Cakupan ini terbatas pada laporan native baru. Jalur local check cmkagent terpisah.

### v15 · Local check cmkagent · 26 Desember 2026

[CI 5a31469](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51918437558/job/160519730531) lulus untuk metrik native tambahan. Gunakan hw.local.Info_CPU=%/10/20 pada draf folder untuk pemeriksaan Info_CPU dari cmkagent. Nama peka huruf besar kecil dan mengikuti batas ID atribut, termasuk panjang kunci maksimum 100 karakter. Nama dengan spasi dan tanda kurung belum terjangkau. Ambang berlaku saat polling berikutnya untuk pembacaan numerik dengan unit yang sama. UNKNOWN dan status tanpa angka tetap mengikuti agen. Aturan individual layanan lebih diutamakan. Keputusan ignored tetap berlaku.

Aktivasi folder meneruskan revisi registrasi yang sesuai dengan ID host, site, nama, dan revisi sebelumnya serta belum dicabut. Uji menggunakan agen TCP sintetis dan baris registrasi sintetis terpisah setelah polling. Uji gabungan aktivasi dan polling mTLS dengan binary asli masih terbuka.

CI 106b772 (run 51924486959) failed at the CPU WARN assertion. Pin the earlier two-editor service override to disk so CPU inherits its folder limits regardless of discovery order. Keep the separate NVMe override assertion.


### v15 · Nama layanan lokal lengkap · 26 Desember 2026

[CI 1368425](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51925420661) lulus setelah uji ulang job integrasi yang sebelumnya berhenti pada startup SNMP. Log memuat bukti ambang folder local check, prioritas aturan layanan, unit tidak sesuai, UNKNOWN dan kontinuitas registrasi. Lima workflow pada SHA tersebut lulus. Uji aktivasi registrasi tetap memakai identitas sintetis terpisah dari polling.

Atribut seperti `hw.local.Power Supply (1)=%/10/20` kini menerima nama layanan dengan spasi internal dan tanda kurung. Nama harus cocok persis, termasuk besar kecil huruf, dan panjang seluruh kunci maksimal 100 byte UTF-8. Koma dan tanda sama dengan tetap dibatasi oleh editor pasangan nama=nilai. Tag, nama folder, dan ID metrik native tetap memakai aturan ID sebelumnya. Uji baru mencakup pratinjau, simpan-buka draf, penolakan kunci tidak valid, serta polling local check numerik dengan dua nama yang berbeda hanya kapitalisasi. Layanan baru tetap berstatus discovery new.

CI 87feeb6 pada [run 51931683029](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51931683029) berhenti di pemeriksaan rustfmt. Terapkan format yang dilaporkan tanpa perubahan logika. Verifikasi uji integrasi menunggu SHA berikutnya.

Job [isolated-benchmark 87feeb6](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51931690958/job/160561938863) lulus, termasuk aktivasi draf, polling nama lokal dengan pencocokan kapitalisasi dan kontinuitas registrasi. Uji DOM masih menunggu job test. Rustfmt tetap perlu diperbaiki sebelum melanjutkan.


### v13/v15 · Pohon folder aktif per site · 26 Desember 2026

[CI e672630](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51932572282) lulus, termasuk [uji DOM](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51932572282/job/160564709692) dan [uji integrasi](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51932572282/job/160564709904) untuk nama local check lengkap, pencocokan huruf besar-kecil, keputusan discovery dan kontinuitas registrasi. Keseluruhan enam workflow lulus.

Setup → pilih host satu site → Pratinjau folder → Pohon folder aktif. Admin dapat menampilkan jalur aktif dari referensi aktivasi pada host, jumlah langsung dan subtotal per subtree, serta jumlah host tanpa folder aktif. Definisi folder yang berbeda pada jalur yang sama ditandai Bertentangan. Pengecualian lokal host tidak dihitung sebagai perbedaan definisi folder. Host paused dan archived tetap masuk hitungan. Endpoint GET /api/folder-active?site=lab&after=/wilayah membatasi 101 baris; UI menampilkan 100 baris dan memakai baris tambahan sebagai penanda halaman berikutnya. Setiap halaman adalah snapshot tersendiri. Uji mencakup draf tidak aktif, pemulihan, konflik, cursor dan isolasi site/role. Tidak ada perubahan schema.

Pohon ini hanya membaca konfigurasi aktif. Pemindahan subtree tetap melalui pohon draf dan persetujuan aktivasi. Konflik antar definisi aktif ditampilkan untuk pemeriksaan; belum ada penolakan aktivasi global lintas kelompok atau perbaikan konflik otomatis.

CI 94516f4 pada [run 51933794205](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51933794205) berhenti di rustfmt. Format pemanggilan query disesuaikan persis dengan log; belum ada kesimpulan penerimaan API/DOM dari job tersebut.


### v16 · Jam layanan yang diwarisi · 26 Desember 2026

[CI ccc820e](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51934569250/job/160571079941) lulus 6 workflow termasuk bukti `PASS active folder tree, subtree totals, conflict detection, cursor, site isolation and restore`.

Atur atribut `hw.service_hours=1-7/07:30/16:00` pada draf folder atau pengecualian host. Hari ISO 1=Senin sampai 7=Minggu, awal/akhir inklusif, waktu pembukaan inklusif dan penutupan eksklusif dalam format 24 jam. Penutupan 24:00 diperbolehkan. Tolak hari/jam di luar batas, rentang terbalik, dan waktu lintas tengah malam. Aktivasi menyimpan jadwal tervalidasi dengan sumber pewarisan. Bila tidak tersedia, pakai Senin–Jumat 08:00–17:00. Detail SLA dan Ringkasan SLA XLSX memakai jadwal yang sama untuk WIB/WITA/WIT. Uji mencakup override host, hari Minggu, rekonsiliasi durasi, penolakan masukan invalid dan label workbook. SLA utama tetap memakai seluruh 24 jam.

Batas: jadwal berlaku untuk seluruh layanan dalam host, satu rentang hari berurutan dan satu rentang waktu per hari. Kalender aktif saat ini diterapkan ke jendela historis 24 jam yang sedang dilihat; belum ada versi kalender historis per layanan, hari libur atau beberapa shift. Tidak ada migrasi skema. Aktivasi lama yang menyimpan atribut generik perlu ditinjau dan diaktifkan kembali agar jadwal diterapkan.


### v17 · Berbagi tata letak ke beberapa identitas · 26 Desember 2026

[CI b5546ea](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51935732535) lulus 6 workflow. [Job integrasi](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51935732535/job/160574716466) memverifikasi kalender host, Minggu dan label Excel. [Job test](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51935732535/job/160574716677) memverifikasi pratinjau pewarisan, penolakan jadwal invalid dan UI SLA.

Migrasi 46 menambahkan daftar pembaca dengan indeks GIN dan menyalin pembaca tunggal sebelumnya. API lama reader tetap didukung; permintaan baru readers menerima maksimal delapan identitas berbeda, termasuk token/peran, LDAP, akun lokal dan Google berdasarkan subject (misalnya google/1234567890). Pemilik dapat mengisi satu identitas per baris di Dashboard → Atur widget → Periksa server. Hanya pemilik menerima daftar pembaca; hak baca diperiksa lagi saat mengambil dan mengekspor layout. Perbarui daftar dengan revisi terakhir untuk mencabut satu atau beberapa pembaca. Salinan browser yang sudah diterima tidak bisa dicabut. Uji mencakup dua peran, pencabutan selektif, duplikat, identitas pemilik, permintaan mencampur reader/readers dan batas daftar. Grup dinamis, widget bebas serta uji sesi Google asli untuk pembacaan layout masih terbuka.

CI 31deb7e pada [run 51936998105](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51936998105) berhenti pada format deklarasi migrasi dan query pembaruan layout. Terapkan format rustfmt tanpa perubahan perilaku.

[Isolated benchmark 31deb7e](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51937001968/job/160578741429) lulus termasuk migrasi 46 dan pengujian lab. Uji DOM dan format seluruh kandidat menunggu perbaikan berikutnya.


### v18 · Pemilihan host laporan lintas halaman · 26 Desember 2026

[CI 075bde7](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51937814461/job/160581306841) lulus 6 workflow. Uji DOM membuktikan daftar beberapa pembaca tata letak, pencabutan selektif dan penolakan ACL invalid. Migrasi 46 dan regresi mTLS/OIDC lulus.

Laporan → Excel → Workbook gabungan banyak host. Pemilih mengambil halaman host khusus site melalui API reports, hingga 100 host per halaman. Pilih hingga 50 total, atau 2–8 dengan grafik. Pilihan tetap tersimpan ketika berpindah halaman di dialog; daftar nama yang dipilih mengikuti urutan pemilihan. Perubahan site, perubahan cakupan atau Hapus semua pilihan mereset daftar dan metrik. Uji fleet sintetis 1.000 host mencakup memilih dua host dari halaman berbeda, kembali dan memastikan centang, mencari metrik bersama, ekspor XLSX serta reset. Batas 500 layanan dan 10.000 kejadian tetap berlaku. Belum ada hostRegex dan pemeriksaan kesetaraan AddOn menggunakan data referensi nyata.


### v19 · Metrik kapasitas campuran dan sumber daya · 26 Desember 2026

[CI 4e45c73](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51938899862/job/160584687335) lulus lima workflow. Uji fleet 1.000 host membuktikan pilihan lintas halaman dan workbook gabungan dengan metrik bersama.

Profil singkat concurrent pada scripts/benchmark.py kini mencatat latensi p95/p99/maksimum ingest, dashboard, pencarian, workbook, daftar host serta filter host pada 1.000, 5.000 dan 10.000 host (hingga 200.000 layanan). Setiap gelombang memeriksa nama dan urutan halaman (termasuk baris penanda ke-51), filter host tunggal, dan verifikasi jumlah sampel per layanan. Rekam SHA-256 binary, CPU logis runner, RAM, ruang disk di filesystem DB, ukuran DB, RSS/HWM server Rust dan jumlah RSS backend PostgreSQL yang terbaca pada awal/akhir tahap. Penjumlahan RSS PostgreSQL dapat menghitung halaman bersama berkali-kali. Catat jumlah proses yang teramati dan berhasil disampel. Hasil p95 dibandingkan secara eksplisit dengan sasaran daftar host 1.500 ms, filter 1.000 ms dan visibilitas 30.000 ms; flag hasil bukan jaminan pada mesin fisik pengguna. Render UI, latensi pada OMV, gangguan fisik, serta endurance 24 jam tetap belum terbukti. V9 dan seluruh uji endurance 24 jam ditunda sesuai instruksi; profil ini hanya gelombang singkat.


### v20 · Pemulihan konfigurasi dan volume TLS di Compose · 26 Desember 2026

[CI 4b828b9](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51939970254/job/160588061142) lulus semua lima workflow. Profil concurrent pada runner 4 CPU logis dan RAM 16.078.396 KiB mencatat:

| Host | Layanan | Daftar host p95 | Filter host p95 | Visibilitas p95 | Ingest p95 |
|---:|---:|---:|---:|---:|---:|
| 1.000 | 10.000 | 6,724 ms | 2,232 ms | 41,937 ms | 6,452 ms |
| 5.000 | 50.000 | 14,188 ms | 7,769 ms | 179,443 ms | 6,550 ms |
| 10.000 | 100.000 | 23,947 ms | 9,695 ms | 358,528 ms | 6,666 ms |
| 10.000 | 200.000 | 15,012 ms | 5,261 ms | 684,242 ms | 10,242 ms |

Seluruh flag sasaran p95 terpenuhi. Pada gelombang terakhir, RSS server 13.388 KiB (HWM sama), jumlah RSS 13 backend PostgreSQL 1.263.356 KiB (mungkin menghitung halaman bersama berulang), DB 216.169.495 byte. CI juga lulus pemeriksaan 32 tabel dan 11 sequence, penghapusan sesi/token pada salinan, antrean, XLSX dan sampel tanpa re-ingest. Hasil tidak membuktikan kapasitas fisik OMV, render UI atau endurance; v9 dan uji 24 jam tetap ditunda.

Uji tests/omv-recovery.sh kini mencadangkan konfigurasi Compose, .env privat, database dan dua volume Caddy setelah penghentian gateway/server. Backup hanya sementara pada runner GitHub-hosted, tanpa upload artefak. Verifikasi checksum, pulihkan basis data ke volume baru dan cocokkan seluruh tabel publik sebelum server dimulai. Gunakan konfigurasi salinan untuk mengembalikan volume TLS serta memeriksa identitas image, CA asli, HTTPS loopback dan dashboard sebelum ingest ulang. Catat waktu pemulihan Compose. Ini bukan prosedur pemulihan produksi; skenario sebelum aktivasi pengguna tidak membuktikan pemulihan sesi live, pergantian ke image versi berbeda maupun pemulihan seluruh VM Ubuntu/OMV. Hasil uji perubahan ini menunggu CI SHA berikutnya.


### v20 · Uji pergantian image dan rollback terpisah · 26 Desember 2026

[Job test 85566e3](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51940849881/job/160590822692) lulus verifikasi konfigurasi privat, volume TLS, CA yang sama, HTTPS loopback dan dashboard di salinan. Waktu pemulihan Compose 11 detik. Job benchmark percobaan pertama berhenti saat startup fixture SNMP, sebelum profil dijalankan. [Pengulangan job](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51940849881/job/160593299000) lulus SNMPv3, semua sasaran p95, pemulihan 32 tabel, antrean dan XLSX; seluruh lima workflow akhirnya lulus. Penyebab pasti proses SNMP/DB yang berhenti belum diketahui. Fixture sekarang memilih tiga port loopback sementara, menyebut proses yang berhenti tanpa mencetak kredensial, dan tidak mengulang operasi yang mengubah data.

Skenario baru tests/omv-rollback.sh membangun image baseline 0.3.0 dari SHA a302e34587f8da7ad4bd2370b501d1949c783f9f213cb19c87480e545ab124d9, berbeda dari image kandidat. Pada runner GitHub-hosted, masukkan tiga sampel sintetis, hentikan server, cocokkan snapshot tabel dan backup sebelum upgrade. Mulai image kandidat pada volume sumber, periksa sampel lama dan masukkan tiga sampel pada host baru. Hentikan server kandidat dan pulihkan dump sebelum upgrade ke volume terpisah yang dibaca image baseline. Pastikan ID image, sampel lama dan dashboard, ketiadaan host baru, serta snapshot sumber hasil migrasi tetap. Catat durasi restore. Pemulihan titik sebelum upgrade sengaja tidak mencakup laporan yang masuk setelah backup. Jangan downgrade skema aktif atau anggap skenario ini sebagai panduan rollback produksi. Hasil menunggu CI SHA berikutnya; VM Ubuntu/OMV dan uji operator masih terbuka.


### Bukti checkpoint v20 · 26 Desember 2026

[PR #36, HEAD ab3fd54](https://github.com/Dot-Dodik/HWMonitoring/commit/ab3fd54ecdfc30ca07e56b72bf83d5ea62569cc2c32404708b5b801734f2fc2f): lima workflow lulus, termasuk [job Rust/Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51942477396/job/160595938519) dan [isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51942477396/job/160595938654). Job PR menjalankan SHA merge test b24341b611d07534908c3353a362a2f261cb041c858ea166c61623c8a20e9691, bukan merge ke main.

- Konfigurasi, volume TLS, CA asli, HTTPS dan dashboard tanpa ingest ulang: PASS, restore_compose_seconds=10.
- Image lama dari a302e34, migrasi dengan kandidat, backup sebelum upgrade, salinan volume yang dibaca image lama, dashboard dan sumber hasil migrasi tetap: PASS, rollback_restore_seconds=9. Tiga sampel sebelum backup tetap ada; laporan setelah backup tidak muncul di salinan lama. Tidak ada downgrade database aktif.
- Fixture SNMPv3 port dinamis: PASS. Kapasitas profil 10.000 host/200.000 layanan: p95 daftar host 14,257 ms, filter 5,128 ms dan visibilitas 676,638 ms. Seluruh flag sasaran semua profil terpenuhi. Pemulihan PostgreSQL 32 tabel dan sesi/token/antrean tetap lulus.
- Uji DOM folder, aktivasi, pemulihan, kalender layanan, pemilih laporan lintas halaman serta Chrome 390/925/1.024/1.440 piksel lulus.
- **Batas**: bukan uji VM Ubuntu/OMV, target RTO/RPO organisasi belum disepakati, tidak membuktikan paritas Ultimate/AddOn atau endurance 24 jam. Belum ada keputusan rilis. Paket tetap 0.3.0 dan PR tetap draft. Tidak ada akses atau perubahan produksi.

### v13/v15 · Cegah konflik folder saat aktivasi · 26 Desember 2026

Migrasi 47 membandingkan setiap lapisan draf dengan definisi aktif pada jalur yang sama dan site yang sama, termasuk jalur induk. Kunci transaksi PostgreSQL per site membuat pemeriksaan dan penerapan berjalan berurutan. Perbandingan mengecualikan host yang seluruhnya sedang diganti definisinya dalam transaksi yang sama dan mengabaikan override lokal host. Aktivasi bertentangan mendapat HTTP 409, dengan draf dan revisi host tetap utuh. Konflik lama tetap terlihat di pohon aktif. Uji CI mencakup penolakan sebelum riwayat berubah, persetujuan definisi konsisten, dan dua persetujuan yang dikirim bersamaan melalui API. Uji API tersebut belum membuktikan dua replika server. Acuan sebelum perubahan: [HEAD 1992ba6](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51943474358), lima workflow lulus. Paket tetap 0.3.0.

Pada [CI 610e8e9](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51951151542/job/160623151412), pengujian folder berurutan lulus. Fixture konkurensi gagal sebelum memanggil logika aktivasi karena callback meneruskan indeks array sebagai argumen header, sehingga dua permintaan mendapat 401. Koreksi fixture mempertahankan header Admin. Panel aktivasi kini mengarahkan operator untuk memeriksa revisi dan definisi di pohon folder aktif ketika menerima 409.

### v13/v15 · Konflik aktivasi lintas replika · 26 Desember 2026

Kandidat dasar [04c6531](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51952186437) lulus lima workflow, termasuk penolakan konflik pada satu proses Rust. Fixture tambahan menjalankan dua proses Rust pada port loopback berbeda dengan cluster PostgreSQL sementara yang sama. Gerbang transaksi menunggu PostgreSQL mencatat satu permintaan tertahan pada tabel draf dan satu permintaan tertahan pada kunci aktivasi site. Setelah gerbang dibuka, uji menuntut satu HTTP 200 dan satu HTTP 409, tepat satu riwayat aktivasi, draf yang ditolak tetap bisa dibaca dengan revisi awal, dan proyeksi pohon yang sama dari kedua replika. Pengujian ini tidak mensimulasikan PostgreSQL multi-primary atau penerimaan operator di VM Ubuntu/OMV. [CI 793cfbe](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51957866901/job/160644226032) lulus fixture lintas replika dan seluruh lima workflow.

### v15 · Aktivasi folder dan polling binary agen mTLS · 26 Desember 2026

Fixture agen Linux dengan SHA-256 yang dipin kini menyimpan dan mengaktifkan draf folder lewat API Admin sesudah discovery. Verifikasi revisi host dan registrasi naik bersama, sementara UUID dan pin sertifikat tetap. Poll ulang lewat mTLS dan periksa keputusan ignored tetap. Fixture memperluas job registrasi dalam container `--network none`. Tidak ada perubahan pada server, agen, atau paket 0.3.0. [CI b0710c9](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51964821555/job/160666075657) lulus kedua tes binary asli, bersama enam workflow kandidat.

### v16 · Kalender layanan dengan beberapa shift · 26 Desember 2026

Atribut `hw.service_hours` menerima sampai empat shift yang dipisahkan tanda `+`, misalnya `1-5/08:00/12:00+1-5/13:00/17:00`. Tolak jam beririsan pada hari yang sama, input kosong, rentang terbalik dan lintas tengah malam. Shift yang bersentuhan boleh digunakan. Bentuk JSON kalender satu shift dan default lama tetap terbaca. Pewarisan dan override menggunakan aturan yang sama dengan kalender tunggal. SLA jam layanan serta label XLSX mengikuti shift aktif per zona. SLA 24 jam tetap memakai seluruh jendela.

Uji kandidat meliputi batas jumlah shift, tumpang tindih sebagian hari, shift bersentuhan, durasi Minggu di WIB/WITA/WIT, CRIT selama jeda WIB tetapi dalam shift WIT, serta label gabungan di XLSX. Tidak ada migrasi skema. Hari libur, kalender historis per layanan dan validasi operator belum tercakup. [CI 0e53cc0](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51971659803/job/160687745466) lulus uji split shift dan enam workflow.

### v16 · Pengecualian tanggal lokal · 26 Desember 2026

Gunakan `hw.service_excluded_dates=2026-12-20+2026-12-25` pada folder atau override host. Maksimal 12 tanggal Gregorian ISO unik. Nilai yang lebih dekat ke host mengganti daftar induk. `none` mengosongkan daftar warisan. Jam layanan mengabaikan shift pada tanggal yang dikecualikan dalam zona WIB/WITA/WIT masing-masing. Tanggal dan sumber pewarisan tersedia di API, label kalender di panel dan XLSX juga menyertakan tanggal. SLA rolling 24 jam dan maintenance tetap memakai cakupan sebelumnya. Tidak ada migrasi atau pengambilan hari libur otomatis.

Uji sintetis mencakup tanggal invalid, duplikat, tahun kabisat, durasi lintas tanggal lokal, override kosong, SLA 24 jam dan label XLSX. [CI 6426355](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51978675548/job/160709852960) lulus uji kalender dan enam workflow. Kalender historis per layanan dan penerimaan operator masih terbuka.

### v17 · Tata letak dengan sesi OIDC/TOTP · 27 Desember 2026

Fixture penyedia TLS sintetis dalam container tanpa jaringan sekarang mengambil token dari alur Google OIDC dan TOTP, lalu memakai token Viewer itu pada API tata letak. Uji penolakan untuk subject yang berbeda huruf besar-kecil, akses tanpa autentikasi, site lain, dan percobaan menulis oleh pembaca. Sesudah dibagikan, daftar hanya menampilkan metadata dan detail hanya menampilkan isi kepada pembaca yang berhak, tanpa daftar pembaca serta dengan `private, no-store`. Cabut subject Google dan periksa bahwa sesi itu masih sah untuk dashboard tetapi tidak lagi bisa menemukan atau membaca tata letak; pembaca lain tetap dapat mengaksesnya. Workflow juga berjalan saat `src/layouts.rs` berubah. [Percobaan fc42ada](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51986012679/job/160733140536) berhenti pada HTTP 401 karena kebijakan TOTP menonaktifkan token statis. Fixture berikutnya memakai sesi Admin lokal dengan TOTP dan dua sesi Google/TOTP yang subject-nya hanya berbeda kapitalisasi. Koreksi tidak melonggarkan kebijakan. [Percobaan adb49a5](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51987066099/job/160736459161) lulus ACL dan gagal pada restore karena fixture berbagi kode pemulihan sekali pakai. Uji ACL kini memakai kode terpisah; kode pemulihan restore tidak berubah. [CI 89e43cd](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51988219899/job/160740149620) lulus ACL dan pemulihan PostgreSQL sekaligus. Penyedia Google eksternal, browser dan paritas Ultimate tidak diuji.

### v18 · Rentang UTC untuk XLSX kejadian · 27 Desember 2026

Laporan → Excel → Riwayat kejadian menerima dua tanggal opsional dalam UTC dan menambahkan lembar Periode. API `scope=alerts` menerima `from` dan `through` berformat YYYY-MM-DD, keduanya inklusif, maksimum 31 tanggal. Filter mencakup sejak tengah malam awal hingga sebelum tengah malam setelah tanggal akhir, dengan kejadian masa depan dikecualikan. Tanpa tanggal, jendela rolling 24 jam dan lembar lama dipertahankan. Tanggal pada cakupan lain ditolak. Koneksi baca khusus untuk rentang kustom memakai batas kueri 12 detik, permit ekspor dan batas 10.000 baris yang sama. Catatan bebas tetap dikecualikan.

Fixture memeriksa batas tengah malam, tahun kabisat, rentang kosong, data site/host terpilih, validasi input, metadata periode dan UI. [CI aa232ec](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/51992982815/job/160755294258) lulus integrasi XLSX dan seluruh enam workflow. Rentang kustom cakupan lain dan paritas AddOn/Ultimate belum dibuktikan.

### v18 · Pola host untuk workbook gabungan · 27 Desember 2026

Laporan → Excel → Workbook gabungan · pola host menerima regex PostgreSQL maksimum 96 byte, termasuk contoh `^router-[0-9]+$`. API `scope=full&host_regex=...` mencocokkan nama host aktif dalam satu site, mengurutkan hasil dengan kolasi C, dan memakai snapshot baca yang sama untuk pemilihan host dan isi workbook. Batas 1–50 host, 500 layanan dan 10.000 baris status/kejadian berlaku tanpa pemotongan. Pola salah menghasilkan HTTP 400, hasil kosong 404, pola melewati batas waktu kueri 408, dan laporan yang melewati batas 413. Ringkasan mencantumkan pola dan nama host hasil seleksi. Ekspor membutuhkan peran Viewer atau lebih tinggi. Site adalah batas seleksi laporan, sesuai kebijakan otorisasi yang berlaku. Mode pola menghasilkan lima lembar, sedangkan pemilihan host persis tetap mendukung grafik.

Uji mencakup pemisahan site, host paused, pola salah, kombinasi yang ditolak, satu hasil, overflow, dan pengiriman parameter UI. [CI 048f701](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52001072891/job/160781207445) berhenti pada fixture DOM karena unduhan tidak terjadi untuk nama host dari stub metrik. Fixture berikutnya memakai nama host dari ekspor yang sudah berhasil. [CI 93e49e7](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52002043716) lulus kelima workflow. Belum ada klaim paritas sintaks AddOn/Ultimate.

### v18 · Grafik workbook dari hasil pola host · 27 Desember 2026

Pada Workbook gabungan · pola host, pengguna dapat memasukkan nama layanan bersama yang persis. API `scope=full&host_regex=...&metric=...` memakai hasil pola yang sama untuk isi laporan dan seri grafik. Tanpa metrik, cakupan tetap satu sampai 50 host. Dengan metrik, diperlukan 2–8 host aktif, satu layanan numerik aktif pada setiap host, dan unit yang sama. Hasil pola diurutkan berdasarkan nama host. Grafik tetap memakai 288 interval lima menit selama 24 jam dan menyisakan interval tanpa sampel kosong. Host yang terlalu banyak ditolak tanpa pemotongan; metrik hilang atau campuran unit juga ditolak. Nama layanan untuk grafik pola dimasukkan manual.

Uji API memeriksa urutan seri, nilai sampel, isolasi host paused/site, metrik hilang, satuan campuran, dan batas host. Uji DOM memeriksa parameter opsional dan penolakan grafik satu host. Bukti runtime menunggu Actions; paritas AddOn/Ultimate dan penerimaan Excel operator belum diverifikasi.

### v19 · Render All Hosts di Chrome · 27 Desember 2026

Pada CI PR, Compose mengisi 10.000 host dan 30.000 layanan sintetis di PostgreSQL. Chrome headless membuka aplikasi di loopback dengan token Viewer lab, menguji 12 perpindahan halaman dan 12 perubahan filter, termasuk pencarian host terakhir. Log Actions mencatat p95 dan maksimum dari akhir respons API hingga dua frame browser pada viewport 1.440 × 900. Batas p95 adalah 1.000 ms untuk setiap jenis interaksi. Cakupan ini mengukur sampel render browser dan tidak mencakup latensi sebelum akhir respons API, referensi Ultimate, perangkat fisik atau endurance 24 jam. Status penerimaan v19 tetap terbuka.

[CI 50d359a](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52021607199/job/160847071619) mengisi seluruh fixture, lalu Chrome gagal membuka halaman loopback. Aturan resolver browser kini mengecualikan `127.0.0.1` dari blokir nama host dan mencatat kode galat navigasi bila tersedia. [CI koreksi 01f0c47](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52022617955/job/160850237780) lulus. Dari 12 pengamatan per jenis, p95 sekaligus maksimum tercatat 33,2 ms untuk paginasi dan 28,5 ms untuk filter. Fixture memakai sampel pendek pada runner Ubuntu dan nilai ini tidak mencakup waktu permintaan atau respons API.


### v18 · Perbandingan cakupan Excel · 27 Desember 2026

Acuan baca saja [portal AddOn pada 80693af](https://github.com/Dot-Dodik/AddOn-cmk-Rust/blob/80693af45dff45dcd2374df6d56f0301ddc1bc19/crates/cmk-exporter/src/portal.html). Cakupan kandidat sebelum penambahan statistik dibaca dari `src/scoped_export.rs`. Baris di bawah memetakan kontrak yang terlihat pada sumber. Nama cakupan yang sama belum membuktikan hasil workbook sama.

| Cakupan AddOn | HWMonitoring pada kandidat | Selisih yang terbuka |
| --- | --- | --- |
| `full` | Workbook gabungan untuk satu, beberapa atau pola host. Ketiga pilihan tetap memakai cakupan `full`. | Isi dan grafik perlu dibandingkan pada dataset yang sama. |
| `live_services` | Status layanan aktif pada host enabled dengan penanda CURRENT, STALE atau VANISHED. | Query kandidat mengosongkan nilai numerik untuk unit status. Bukti kode AddOn yang sudah dibaca menunjukkan sel kosong pada matriks bila titik tidak tersedia. Perbandingan perilaku nilai terakhir pada laporan live tetap terbuka. |
| `host_sla` dan `service_sla` | Dua cakupan 24 jam. | Preset dan rentang lain belum tersedia di cakupan ini. |
| `alerts` | Rolling 24 jam atau rentang tanggal UTC inklusif sampai 31 hari. | Preset menit dan jam serta rentang lebih panjang belum tersedia. |
| `rrd_matrix` | Sampel PostgreSQL dibagi ke 288 interval lima menit selama 24 jam. | Samakan interval dan data contoh sebelum membandingkan hasil dengan RRD dan Excel. |
| `rrd` | Belum ada cakupan khusus untuk Min, Avg, Peak, dan Last. | Cakupan ketujuh serta perbandingan visual Excel masih terbuka. |

Portal AddOn menyediakan 14 preset tetap, dari 5 menit sampai 4 tahun, dengan default 30 hari. Pada saat pembandingan ini kandidat memiliki **enam cakupan API** dan pilihan beberapa host atau pola host pada workbook gabungan. Bukti ini berasal dari inspeksi sumber, tanpa menjalankan AddOn, Excel atau Checkmk Ultimate.

### v19 · Antrean agen saat koneksi ditolak · 27 Desember 2026

Fixture Linux menahan port loopback tanpa menerima koneksi dan menjalankan agen native dua kali. Kedua laporan harus tersimpan tanpa sampel di PostgreSQL. Setelah relay lab mulai mendengar, satu laporan baru harus tampil sebagai nilai aktif dan dua laporan lama harus masuk sebagai histori dengan stempel waktu semula. Percobaan replay berikutnya tidak boleh mengubah jumlah sampel atau nilai aktif. Uji menilai penolakan TCP lokal dan penyimpanan dua laporan. [CI 5be7231, job isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52023603711/job/160853396949) lulus penolakan koneksi, pemulihan dua laporan, dan deduplikasi replay. Gangguan jaringan fisik, antrean pada 10.000 agen dan endurance 24 jam belum tercakup.

### v18 · Statistik metrik 24 jam · 27 Desember 2026

Laporan → Excel → Statistik metrik · 24 jam memerlukan site dan satu host aktif. API `scope=rrd` mengekspor jumlah sampel dan Min, Avg, Peak, Last, serta waktu sampel terakhir dalam UTC per layanan numerik aktif. Statistik memakai sampel PostgreSQL selama 24 jam dengan satuan yang sama seperti layanan saat ini. Nilai dan waktu tetap kosong bila jumlah sampel nol. Batasnya 500 layanan dan permintaan yang melampaui batas ditolak.

Uji workbook dan DOM memeriksa kontrak XLSX, batas sampel, satuan yang berbeda, site, host paused, izin yang sudah berlaku dan pilihan baru di form. Statistik ini memakai nilai mentah PostgreSQL. Grafik, preset lain, agregasi arsip RRD dan hasil di Excel operator masih perlu dibandingkan. [CI 91b61be](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52024538520/job/160856361925) lulus uji statistik 24 jam dan kelima workflow.

### v18 · Preset statistik hingga 24 jam · 27 Desember 2026

Laporan → Excel → Statistik metrik menyediakan tujuh pilihan dari 5 menit sampai 24 jam. API `scope=rrd` menerima `range` dengan nilai `5m`, `15m`, `30m`, `1h`, `5h`, `12h`, atau `24h`. Parameter yang dihilangkan tetap memakai 24 jam dengan nama dan bentuk lembar sebelumnya. Nama lembar memuat rentang terpilih. Min, Avg, Peak, Last dan jumlah sampel memakai batas waktu yang sama. Parameter ditolak pada cakupan lain.

Uji penerimaan memeriksa ketujuh preset, perubahan jumlah dan nilai agregat pada batas 5 menit, judul lembar, penolakan nilai di luar daftar, dan pengiriman preset dari form. Cakupan masih memakai sampel mentah PostgreSQL. [CI 6aff452](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52028643774/job/160869478204) lulus ketujuh preset pendek. Pada checkpoint ini preset 7 hari hingga 4 tahun belum ditambahkan dan penerimaan Excel operator masih terbuka.

### v18 · Preset statistik arsip hingga 1460 hari · 27 Desember 2026

Statistik XLSX menambahkan `7d`, `30d`, `90d`, `180d`, `365d`, `730d`, dan `1460d`. Keempat belas durasi cocok dengan nilai detik pada [portal AddOn yang dibaca](https://github.com/Dot-Dodik/AddOn-cmk-Rust/blob/80693af45dff45dcd2374df6d56f0301ddc1bc19/crates/cmk-exporter/src/portal.html). Default HWMonitoring tetap 24 jam. Rentang yang lebih panjang menggabungkan sampel mentah dan bucket arsip PostgreSQL yang seluruhnya masuk jendela. Rerata dihitung dari total dibagi jumlah observasi. Workbook mencatat jumlah observasi arsip dan batas UTC. Last mentah tetap kosong apabila hanya tersedia arsip, karena bucket tidak menyimpan nilai observasi terakhir.

Uji memeriksa seluruh durasi, rerata berbobot, pemisahan satuan, arsip tanpa data mentah, pengabaian bucket parsial, dan pemilihan durasi panjang pada form. [CI e3b4153](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52029608808/job/160872628254) lulus uji statistik pendek dan panjang. Cakupan ini untuk statistik satu host. Penyamaan isi dengan arsip RRD, preset pada cakupan lain, grafik dan evaluasi Excel operator tetap terbuka.

### v18 · Preset riwayat kejadian · 27 Desember 2026

Laporan → Excel → Riwayat kejadian menerima sembilan rentang bergulir dari 5 menit sampai 30 hari, sesuai masa simpan kejadian. API `scope=alerts&range=...` memakai rentang sampai saat kueri berjalan. Workbook menambahkan lembar Periode untuk preset yang dipilih. Pilihan dua tanggal UTC tetap bisa dipakai secara terpisah. API menolak gabungan preset dan tanggal, serta preset yang melebihi 30 hari. Pemanggil lama tanpa parameter menerima format 24 jam sebelumnya.

[CI dcb2494](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52030625302/job/160875967927) lulus uji batas waktu, kejadian masa depan, batas retensi preset dan parameter yang saling bertentangan. Cakupan ini mempertahankan retensi kejadian dan kontrak laporan SLA.

### v18 · Preset Matriks dan Grafik XLSX · 27 Desember 2026

Laporan → Excel → Matriks dan grafik menerima 14 preset `range` dari 5 menit sampai 1.460 hari untuk 2–8 layanan satu host dengan satuan yang sama. Resolusi memakai preset ekspor historis yang sama. Default dan matriks di workbook gabungan tetap 288 interval lima menit untuk 24 jam. Rentang lebih dari 24 jam memakai bucket UTC yang lengkap, dengan akhir pada batas interval terakhir. Sampel mentah dan bucket arsip yang terliput dihitung sesuai jumlah observasi. Sel kosong tetap menjadi gap grafik. Batas referensi seri mengikuti jumlah baris aktual.

[CI 94eb805](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52032394810/job/160881741820) lulus uji semua preset, formula referensi seri, sel kosong, rerata berbobot, penolakan preset tak dikenal dan isolasi satuan. Hasil ini untuk workbook kandidat di lab sintetis. Evaluasi Excel operator serta pembandingan numerik dan visual dengan RRD AddOn masih terbuka.

### v18 · Grafik Excel satu layanan · 27 Desember 2026

Matriks dan Grafik menerima satu sampai delapan layanan aktif pada satu host. Workbook untuk satu layanan menghasilkan satu seri grafik, tetap mempertahankan gap pada interval kosong, serta mengikuti preset terpilih. Workbook gabungan dengan opsi perbandingan tetap memerlukan dua layanan. Pada [sumber AddOn 80693af](https://github.com/Dot-Dodik/AddOn-cmk-Rust/blob/80693af45dff45dcd2374df6d56f0301ddc1bc19/crates/cmk-exporter/src/main.rs), grafik dibentuk ketika daftar seri tidak kosong dan sel matriks tanpa titik ditulis kosong. Perbandingan ini hanya memeriksa pemilihan seri dan representasi data kosong pada sumber.

### v18 · Rentang grafik workbook gabungan · 27 Desember 2026

Workbook gabungan menerima 14 preset grafik ketika layanan pembanding dipilih. Ini berlaku untuk satu host, daftar host yang dipilih, atau pola host. Ringkasan memisahkan jendela SLA dan kejadian 24 jam dari rentang grafik, resolusi, dan awal bucket UTC yang dipakai. Tanpa pilihan rentang, kontrak grafik lama tetap memakai 24 jam. API menolak preset pada workbook gabungan tanpa grafik.

Fixture memeriksa workbook untuk ketiga cara pemilihan host, batas referensi native chart, jendela SLA yang tetap 24 jam, dan parameter yang dikirim form. Bukti ini untuk workbook kandidat pada lab sintetis. Kesetaraan dengan RRD AddOn dan penerimaan operator Excel masih terbuka.

[CI a12bd1d](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52034802316/job/160889563305) gagal pada pemeriksaan format Rust. Koreksi ini menerapkan dua perubahan baris yang diminta `rustfmt`. [Benchmark pada commit yang sama](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52034802316/job/160889563036) lulus ketiga skenario workbook gabungan.

### v18 · Preset SLA host dan layanan · 27 Desember 2026

Laporan SLA mandiri menerima tujuh preset antara 5 menit dan 24 jam. API `scope=host_sla` dan `scope=service_sla` menerima `range`, dengan default 24 jam dan nama lembar lama. Jendela observasi, gap, cakupan dan maintenance menggunakan durasi yang sama; nilai tanpa cakupan tetap kosong. Batas 500 sasaran dan timeout kueri 12 detik dipertahankan. Rentang di atas 24 jam ditolak karena belum ada agregat durasi status historis yang dapat dipakai dengan aman. Workbook gabungan tetap memakai SLA 24 jam. Fixture API dan browser ditambahkan; CI masih diperlukan. Paritas AddOn/Ultimate dan penerimaan operator belum dibuktikan.


### v9/v19 · Identitas executable selama endurance · 27 Desember 2026

Arahan pemilik mengaktifkan kembali gerbang v9. Baseline [6105c53](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52054036240) lulus lima workflow (termasuk [push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52054030052)). Runner sesi ini tidak memiliki Rust, PostgreSQL atau Docker; belum tersedia runner lab yang dipastikan dapat berjalan kontinu lebih dari 24 jam. Uji 10.000 host selama 720 putaran belum dimulai.

Penghasil bukti sekarang menghitung SHA-256 executable proses Rust yang benar-benar berjalan melalui `/proc/<pid>/exe`, mensyaratkan identitas berkas yang sama dengan binary release pada awal, setiap putaran dan akhir, lalu memeriksa hash lagi di akhir sebelum menulis hasil lulus. Pemeriksa menuntut dua hash runtime yang sama dengan hash awal apabila format `proc-exe-v1` tercantum. Hasil lama tetap dapat dibaca dengan `runtime_identity_recorded=false`; untuk percobaan baru gunakan `binary_checked=true` dan `runtime_identity_recorded=true`. Ini memperkuat konsistensi bukti, bukan tanda tangan log atau pembuktian runtime independen.

Delapan unit test Python lulus lokal, termasuk berkas executable yang berbeda/identik tetapi berbeda inode serta log parser dengan hash atau penanda runtime hilang/salah. Fixture parser bukan log endurance. Pemeriksaan sintaks Python dan `git diff --check` lulus. CI kandidat baru diperlukan. Tidak ada perubahan runtime Rust, migrasi, versi paket, atau akses produksi. v9/v19 tetap parsial.


### v9/v19 · Telemetri sumber daya runner dan PostgreSQL · 27 Desember 2026

Checkpoint sebelumnya [6b9518f](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52060143435) lulus 5 workflow, termasuk [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52060139068), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52060143462), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52060143429) dan [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52060143455).

Endurance sekarang mencatat jumlah CPU logis runner, RAM total/tersedia, jumlah backend PostgreSQL yang teramati dan berhasil disampel, serta jumlah RSS backend per putaran. Ruang bebas diukur pada filesystem direktori data PostgreSQL sementara. Pemeriksa menolak penanda format salah, kolom hilang, tipe tidak valid, hasil tanpa backend tersampel, cakupan proses yang mustahil dan nilai RAM di luar batas. Laporan merangkum RSS PostgreSQL maksimal yang tersampel, RAM tersedia minimum, dan jumlah putaran dengan cakupan backend parsial. Untuk percobaan baru wajib `lab_telemetry_recorded=true` selain gerbang binary sebelumnya. Log lama tetap terbaca tanpa mengklaim telemetri ini.

RSS merupakan jumlah per proses yang dapat menghitung halaman bersama berulang kali, bukan konsumsi RAM fisik. Statistik ini hanya snapshot per putaran, bukan puncak kontinu; utilisasi CPU masih perlu dicatat terpisah. Sepuluh unit test Python lulus lokal (termasuk fixture sampler, data parsial dan penolakan data tidak konsisten), syntax check dan pemeriksaan diff lulus. CI kandidat baru diperlukan. Runner 24 jam, VM pemulihan Ubuntu/OMV dan penerimaan Ultimate belum tersedia. Tidak ada uji endurance nyata, akses produksi, perubahan Rust atau versi paket; v9 dan v19 belum lulus.


### v9/v19 · CPU runner dan waktu CPU proses Rust · 27 Desember 2026

Checkpoint [8f7d483](https://github.com/Dot-Dodik/HWMonitoring/commit/8f7d48300558de3deb5cdcaac9546c7849cbee5f531b97738896b9f453a193ff) lulus kelima workflow: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52066297184), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52066293268), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52066297171), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52066297173) dan [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52066297208).

Penghasil log menambahkan counter CPU agregat dari `/proc/stat`, waktu CPU user+system dari `/proc/<pid>/stat` proses Rust, frekuensi tick dan identitas waktu mulai proses. Data direkam pada awal, setiap putaran dan akhir. Perubahan identitas proses atau counter tidak konsisten segera menghentikan pengujian. Pemeriksa menilai delta counter (tanpa hitung ganda guest), menolak nilai hilang, tipe salah, counter mundur dan pergantian proses; mengeluarkan rerata CPU runner, maksimum rerata CPU per interval, detik CPU Rust dan rerata ekuivalen inti CPU. Wajib `cpu_telemetry_recorded=true` pada percobaan baru. Log lama tetap dapat dibaca dengan flag false.

Utilisasi runner merupakan proporsi waktu di luar idle/iowait, termasuk steal, bukan pemakaian efektif CPU PostgreSQL atau persentase kuota container. Maksimum interval bukan puncak sesaat. Dua belas unit test Python dan pengambilan counter proses Python lokal lulus; pemeriksaan sintaks dan diff lulus. Fixture parser bukan bukti endurance. CI kandidat baru diperlukan. Runner 24 jam, VM Ubuntu/OMV dan referensi Ultimate belum tersedia. Tidak ada perubahan Rust, paket, produksi, rilis atau deployment.


### v9/v19 · Pemeriksaan log smoke asli di CI · 27 Desember 2026

Checkpoint [6c8e135](https://github.com/Dot-Dodik/HWMonitoring/commit/6c8e1356d10c6c5db024108bb801c9ce2806324bc2a55e2de702d604f3b85f12) lulus lima workflow: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52071671148), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52071667564), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52071671052), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52071671037) dan [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52071671033).

Job isolated-benchmark sebelumnya hanya menjalankan penghasil smoke dan fixture parser secara terpisah. Sekarang log aktual dari release binary CI disimpan dan langsung diperiksa dengan `scripts/verify-endurance.py --smoke LOG SERVER_BINARY`. Mode tersebut wajib memakai binary yang cocok dan seluruh identitas/telemetri terbaru, memvalidasi 100 host × 3 putaran × 3 metrik (300 laporan, 900 sampel), durasi minimal 12 detik dan urutan waktu. Ringkasan selalu `mode=smoke` dan `endurance_24h=false`. Pemeriksaan default tetap mengharuskan 722 baris, 720 putaran, 10.000 host, durasi minimal 86.400 detik. Hasil default juga mencantumkan mode dan penanda profil 24 jam; penanda itu saja tidak membuktikan kecocokan binary atau keaslian log.

Tiga belas unit test Python lulus lokal, termasuk penolakan log smoke di mode default, binary salah, jumlah sampel salah, waktu mundur dan telemetri hilang. Syntax dan diff lulus. Uji smoke asli serta regresi Rust menunggu CI. Runner kontinu 24 jam belum tersedia; v9/v19 masih terbuka. Tidak ada perubahan paket 0.3.0, produksi, rilis, deployment atau merge.


### v9/v19 · Audit akhir jumlah sampel tersimpan · 27 Desember 2026

Checkpoint [664b56e](https://github.com/Dot-Dodik/HWMonitoring/commit/664b56e0e9d7d11a546f24e058ee5482a22f06fa273afc4280cc85e83d59d981) lulus lima workflow: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52078551660), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52078546336), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52078551614), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52078551624), [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52078551703). [Log smoke aktual](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52078551660/job/161029564388) menunjukkan 300 laporan, 900 sampel, 12,000 detik, hash binary cocok dan seluruh telemetri saat itu lulus; `endurance_24h=false`.

Sesudah jendela beban kontinu, penghasil melakukan audit agregat SQL atas seluruh basis data sementara. Untuk 24h harus ada tepat 30.000 layanan aktif pada 10.000 host, total 21.600.000 sampel mentah dan tepat 720 sampel per layanan. Mode smoke harus membuktikan 300 layanan, 900 sampel dan tiga sampel per layanan. Audit menolak layanan tambahan, seri hilang, sampel kurang atau jumlah yang tidak merata. Pemeriksa menilai struktur, angka, penanda `raw-series-v1` serta hasil `final_inventory_checked=true`. Batas SQL 120 detik, durasi audit maksimum 125 detik dan dicatat terpisah dari durasi beban. Durasi beban dan metrik CPU tetap tidak memasukkan audit. Hasil lama dapat dibaca tanpa mengklaim audit akhir.

Lima belas unit test Python lulus lokal; fixture mensimulasikan hasil SQL, bukan bukti penyimpanan aktual. Smoke dengan audit PostgreSQL asli menunggu CI. Audit akhir memeriksa jumlah dan cakupan seri, bukan checksum setiap nilai historis; pemeriksaan nilai per putaran tetap berlaku. Belum ada runner 24 jam atau mesin VM Ubuntu/OMV terisolasi. Paket 0.3.0 tetap; tidak ada perubahan produksi, merge, deploy atau rilis.


### v9/v19 · Audit yang mempertahankan semantik retensi · 27 Desember 2026

Checkpoint [9535ad1](https://github.com/Dot-Dodik/HWMonitoring/commit/9535ad1e374f86b5f15cc0acedbef38a667e7ee8a3a76d4c54459a612e5d5c8e) lulus lima workflow: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52085122549), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52085118518), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52085122583), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52085122586), [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52085122565). [Smoke aktual](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52085122549/job/161050712100) mencatat 900 sampel mentah, 300 layanan dan audit sekitar 0,011 detik.

`compact_samples()` memindahkan sampel mentah berumur lebih dari 24 jam ke rollup dalam transaksi atomik. Karena observasi awal dapat melewati batas usia saat audit akhir, audit raw-only bisa keliru menyatakan observasi hilang. Format `retained-series-v2` sekarang menjumlahkan jumlah baris mentah dan `sum(observations)` arsip pada snapshot SQL yang sama, kemudian memeriksa cakupan layanan, total serta minimum/maksimum per layanan. Kedua komponen dicatat terpisah dan harus berjumlah sesuai ekspektasi. Gerbang baru `retention_accounted=true`; log `raw-series-v1` historis tetap dapat dibaca dengan flag false. Ini bukan pemeriksaan ulang nilai per observasi yang sudah diagregasi.

Uji integrasi `scripts/test-endurance-retention.py` menggunakan tabel serta fungsi pemadatan aktual dalam cluster sementara. Fixture 100 host × 3 layanan menempatkan dua observasi lama dalam satu bucket dan satu observasi baru mentah untuk setiap layanan. Harus terbukti 300 baris mentah dan 600 observasi arsip pada 300 bucket; pengurangan satu observasi harus ditolak. Fixture bukan ingest maupun endurance. Enam belas unit test Python lulus, bersama pemeriksaan sintaks dan diff; integrasi PostgreSQL menunggu CI. Runner 24 jam dan VM Ubuntu/OMV belum tersedia. Paket tetap 0.3.0 tanpa akses produksi, merge, deploy atau rilis.


### v19 · Skalabilitas audit 21,6 juta observasi sintetis · 27 Desember 2026

Checkpoint [98fa696](https://github.com/Dot-Dodik/HWMonitoring/commit/98fa696fa428f8b686be4147c0c7a969ef9e829c7d2d95c9fe4bf5609e886151) lulus lima workflow: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52091205402), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52091199301), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52091205362), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52091205407), [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52091205336). [Job isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52091205402/job/161070199221) lulus smoke dengan hash binary cocok dan uji retensi aktual (300 mentah + 600 observasi rollup, kehilangan satu observasi ditolak).

Job `isolated-audit-scale` menjalankan release binary kandidat pada cluster PostgreSQL sementara. Fixture `scripts/test-endurance-scale.py` membangun 10.000 host × 3 layanan, masing-masing 719 baris mentah dan satu observasi yang dipadatkan oleh fungsi retensi aktual, total 21.600.000 observasi. Indeks, FK, dan deduplikasi `sample_ms` tetap aktif. Seeding langsung melalui SQL menggunakan batch 3.000 layanan dengan batas waktu dan ruang disk minimum. Audit akhir harus selesai dalam 125 detik; uji negatif mengurangi satu observasi pada satu layanan dan menambah satu pada layanan lain sehingga total sama, tetapi audit per seri harus menolaknya. Catat waktu seeding, audit positif/negatif, ukuran DB, ruang kosong, versi PostgreSQL, CPU logis dan hash binary. Job mahal hanya dijalankan bila tip PR mengubah file audit, skema, server, build atau workflow terkait, bukan untuk setiap perubahan dokumentasi.

Skenario ini memakai waktu sintetis yang dipadatkan dan pengisian SQL langsung; tidak mengirim 7,2 juta laporan HTTP, tidak menghasilkan log 24 jam, tidak membuktikan ingress, latensi operasional atau kestabilan selama sehari. Pemeriksaan sintaks Python, 16 unit test parser/sampler dan diff lulus lokal. Eksekusi skala aktual menunggu Actions. Runner kontinu >24 jam dan VM Ubuntu/OMV belum tersedia. Paket tetap 0.3.0 tanpa merge, rilis, deployment atau akses produksi.


### v19 · Beban HTTP campuran dengan histori 21,6 juta observasi · 27 Desember 2026

Checkpoint [924c7bb](https://github.com/Dot-Dodik/HWMonitoring/commit/924c7bbe02cce1dc334a13d0452e102c95a98cd086c5451f39cbc4aa7d73018b) lulus lima workflow: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52098465290), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52098459405), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52098465252), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52098465236), [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52098465237). [Job skala SQL](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52098465290/job/161093580150) membuktikan 30.000 layanan pada 10.000 host, 21.570.000 sampel mentah + 30.000 observasi arsip; audit positif 1,398 detik, uji negatif 1,325 detik, database 3.791.789.079 byte dan seeding 235,059 detik pada 4 CPU logis PostgreSQL 16.16. Total yang sama dengan distribusi per seri keliru ditolak.

Fixture skala besar sekarang diikuti satu gelombang HTTP aktual berisi 10.000 laporan (20 kelompok × 500 host). Delapan penulis paralel, satu penulis probe, satu pembaca dashboard/daftar/filter dan satu ekspor workbook gabungan berjalan bersamaan per kelompok. Uji memeriksa HTTP 204, nilai CPU terbaru pada satu host per kelompok, cakupan halaman host, filter persis, 60 baris layanan untuk 20 host per workbook, serta 30.000 nilai aktif akhir. Audit setelah gelombang harus membuktikan 21.630.000 observasi, tepat 721 per seri; kehilangan dan duplikasi dengan total tetap diuji setelah gelombang. Catat p95/maksimum, jumlah probe, RSS PostgreSQL, RAM runner, ruang disk serta flag sasaran p95 dashboard/daftar 1.500 ms, filter 1.000 ms dan visibilitas 30.000 ms.

Data histori awal dibuat langsung melalui SQL, bukan berasal dari 7,2 juta laporan HTTP. Hanya satu gelombang 10.000 laporan diukur; ini bukan uji browser, 24 jam kontinu atau paritas Ultimate. Pemeriksaan sintaks dan diff lulus lokal; eksekusi HTTP aktual menunggu Actions. Runner >24 jam dan VM Ubuntu/OMV belum tersedia; paket 0.3.0 tetap, tanpa merge, deployment, rilis atau produksi.

### v20 · Integritas data saat promosi PostgreSQL · 27 Desember 2026

[Checkpoint 28aef1e](https://github.com/Dot-Dodik/HWMonitoring/commit/28aef1e7f1b9a60f1e817bc7609c3ebb920f1de2c0ecc441b595dca1e8011738) lulus lima workflow. [Uji HTTP campuran histori besar](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52104987458/job/161114552156) mencapai 21.630.000 observasi (21.600.000 seed SQL + 30.000 dari 10.000 laporan HTTP); seluruh sasaran p95 yang diukur lulus. Ini bukan endurance. [Job isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52104987458/job/161117491724) lulus pada pengulangan setelah startup standby gagal, tanpa bukti akar penyebab gagal pertama.

Perbaikan independen v20 di `scripts/test-db-failover.sh`: alokasi port loopback sementara; pemeriksaan identitas direktori data; batas tunggu startup/promosi; verifikasi WAL replay secara eksplisit; digest SHA-256 kanonis seluruh baris sampel sebelum replay, setelah promosi dan untuk sampel lama setelah ingest baru. Ini mendeteksi perubahan nilai dengan jumlah baris tetap. Log startup/dua proses API ditampilkan secara terbatas bila gagal, setelah penyamaran kredensial fixture. Tidak ada retry mutasi. Port dilepas sebelum daemon bind sehingga kemungkinan race tetap diuji sebagai kegagalan, bukan disembunyikan.

Simulasi lokal atas kegagalan startup standby (stub, tanpa PostgreSQL) membuktikan status keluar nonnol, nama tahap, log kegagalan, redaksi password dan cleanup; sintaks shell dan diff lulus. Integrasi PostgreSQL sebenarnya menunggu CI. Pemulihan seluruh VM Ubuntu/OMV, RPO/RTO operasional, failover tak terencana dan penerimaan operator masih terbuka. Runner endurance v9 tetap belum tersedia. Tidak ada klaim paritas, kenaikan versi, merge, rilis, deploy atau akses produksi.

### v19/v20 · Pemulihan setelah penghentian PostgreSQL immediate · 27 Desember 2026

[Checkpoint 9299d73](https://github.com/Dot-Dodik/HWMonitoring/commit/9299d736db09b4319e5804e0b585e838bd2ada6265320ee4788eeb5c973692cc) lulus semua lima workflow: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52112073883), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52112068420), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52112073861), [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52112073855) dan [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52112073895). [Job isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52112073883/job/161137200376) membuktikan kesamaan digest replay/promosi, pemulihan 32 tabel, serta smoke dengan hash binary cocok. Audit besar tidak diulang karena file audit tidak berubah.

Skenario baru pada cluster hasil promosi memastikan fsync, full_page_writes dan synchronous_commit aktif pada sesi pemeriksa. HTTP 204 untuk laporan crash-probe disusul pembacaan nilai sebelum menghentikan PostgreSQL melalui `pg_ctl -m immediate`. Kontrol cluster harus masih berstatus in production (bukan shutdown bersih), API lama harus berhenti, dan cluster harus kembali sebagai primary dengan waktu startup baru. Bandingkan jumlah dan SHA-256 seluruh sampel sebelum dan sesudah restart. API baru harus membaca tiga nilai lama tanpa mengirim laporan pengganti. Setelah satu laporan baru, jumlah bertambah tepat tiga dan digest sampel lama tetap sama.

Output JSON `profile=immediate-db-stop` mencatat durasi monotonic dari awal penghentian sampai verifikasi database, pembacaan API, dan penulisan baru. Ini mencakup waktu penghentian/restart proses dan pemeriksaan fixture; bukan durasi outage jaringan atau ukuran RPO/RTO produksi. Shutdown immediate merupakan simulasi crash PostgreSQL, bukan kehilangan daya fisik. Sintaks shell, stub HTTP loopback (pembacaan tanpa resend, penolakan nilai salah) dan fixture waktu lulus lokal; pengujian aktual menunggu Actions. Gerbang v9 kontinu, pemulihan VM Ubuntu/OMV dan penerimaan operator tetap terbuka. Paket tetap 0.3.0, tanpa merge, deploy, rilis atau akses produksi.

### v18 · Rentang tanggal untuk statistik metrik XLSX · 27 Desember 2026

[Checkpoint d61668c](https://github.com/Dot-Dodik/HWMonitoring/commit/d61668c7c4ccd311b80edcae4b57766301838b35932fe31dcfdaf7adb1292fd1) lulus lima workflow. [Isolated benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52119045079/job/161159393315) membuktikan penghentian PostgreSQL immediate, kesamaan 9 sampel sebelum/sesudah restart, pembacaan tanpa resend dan 12 sampel setelah laporan baru. Durasi verifikasi DB/HTTP read/HTTP write 0,300/1,010/1,096 detik pada fixture; pemulihan 32 tabel 3,90 detik. Smoke 900 sampel, hash binary cocok, bukan endurance 24 jam atau simulasi kehilangan daya.

Statistik metrik XLSX sekarang menerima pasangan tanggal UTC di UI dan API `scope=rrd&from=YYYY-MM-DD&through=YYYY-MM-DD`. Keduanya inklusif sebagai tanggal, maksimum 31 tanggal; batas waktu mentah adalah awal UTC inklusif hingga awal hari setelah tanggal akhir eksklusif (akhir dibatasi saat kueri). Preset tidak dapat digabung dengan tanggal. Rentang kalender selalu menyertakan arsip utuh, meski hanya satu hari, dengan rerata berbobot. Lembar Cakupan statistik menampilkan batas waktu aktual dan tanggal yang dipilih. Last mentah kosong apabila hanya tersedia arsip. Tanggal mulai di masa depan tidak memiliki hasil. Batas 500 layanan, site/host aktif, unit, timeout 12 detik dan kontrak preset tetap. Form menonaktifkan preset saat tanggal diisi dan mengosongkan tanggal saat cakupan berubah.

Fixture API menguji batas tengah malam, bucket parsial, raw/arsip, rerata berbobot, unit berbeda, tahun kabisat, 31 tanggal, rentang terbalik/berlebih, preset konflik, cakupan lain dan host paused. Uji DOM memeriksa tanggal berpasangan, batas 31 hari, pengiriman query dan isolasi cakupan. Pemeriksaan sintaks Python/JavaScript dan diff lulus lokal; Rust dan integrasi PostgreSQL/DOM menunggu Actions. Perbandingan numerik/visual RRD AddOn, tanggal kustom matriks/SLA/workbook gabungan, endurance v9 dan VM Ubuntu/OMV tetap terbuka. Paket 0.3.0; tanpa akses produksi, merge, deploy atau rilis.

[CI fe36dfd](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52126364775) lulus job benchmark, termasuk `PASS UTC metric date windows, exact bounds, archive weights, future and validation`. Rust push dan job test PR berhenti pada rustfmt karena susunan argumen kueri dan satu baris kosong akhir berkas. Koreksi menerapkan persis format dari log CI tanpa mengubah logika; pengujian DOM dan seluruh workflow perlu dijalankan ulang.

### v18 · Rentang tanggal Matriks dan Grafik XLSX · 27 Desember 2026

[Checkpoint b95c1a7](https://github.com/Dot-Dodik/HWMonitoring/commit/b95c1a72a9908dd91b1aad507a296f8dd63baf5003c7c15906537b2c774a2ee5) lulus lima workflow, termasuk [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52127538412) dan [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52127532676). Koreksi format statistik tidak mengubah logika.

Matriks satu host dengan layanan numerik aktif dan unit sama kini menerima pasangan tanggal UTC inklusif (1–31 hari yang telah selesai) sebagai alternatif preset. Resolusi harian, rata-rata berbobot jumlah observasi, bucket arsip utuh dalam satu hari, dan celah tetap kosong. Lembar Cakupan grafik mencatat tanggal dan resolusi; preset dan workbook gabungan tidak berubah. Validasi hari selesai menggunakan waktu database dan peringatan UI memakai waktu UTC browser.

Fixture API mencakup tahun kabisat, dua seri, referensi grafik, batas arsip harian, campuran sampel mentah/arsip, celah, maksimum 31 tanggal, penolakan tanggal saat ini/masa depan, konflik preset, unit campuran, dan layanan tidak ditemukan. Fixture DOM mencakup pemilihan tanggal, penolakan hari berjalan, query dan reset cakupan. Sintaks Python/JS serta diff lulus lokal; kompilasi Rust, integrasi DB dan DOM menunggu Actions. SLA kalender, workbook gabungan kalender, pembandingan AddOn/Ultimate, endurance v9 satu runner >24 jam dan pemulihan VM Ubuntu/OMV tetap terbuka. Paket 0.3.0; tidak ada akses produksi, merge, deploy atau rilis.

[CI a21f8ae](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52134042490) lulus isolated-benchmark dengan `PASS UTC calendar matrix, completed days, weighted archive, exact gaps and chart refs` serta isolated-audit-scale. Android, Windows dan OIDC lulus; job test PR/push berhenti pada rustfmt (satu baris vektor label). Koreksi mengikuti format log CI tanpa perubahan logika; DOM dan seluruh workflow perlu diuji kembali.

### v18 · Ekspor SLA kalender UTC · 28 Desember 2026

[Checkpoint 6e10cea](https://github.com/Dot-Dodik/HWMonitoring/commit/6e10cea2689242d51d54a11908d556bcf462b4425d7c9d7e66fd529b58bae477) lulus lima workflow, termasuk [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52135217237). Uji API matriks, DOM laporan, benchmark dan audit skala lulus. Smoke tetap bukan endurance.

SLA host dan layanan kini menerima pasangan tanggal UTC inklusif 1–31 hari yang sudah selesai sebagai alternatif preset. Batas akhir eksklusif tengah malam UTC berikutnya, durasi dipotong pada batas periode dan observasi berlaku maksimal 180 detik; UNKNOWN/jeda tidak diubah menjadi UP. Layanan membaca sampel mentah saja, bukan inferensi durasi dari rollup; gabungan maintenance dipotong pada periode dan dihitung tanpa tumpang tindih. Lembar Periode SLA mencatat tanggal, durasi dan batas data. Preset serta workbook gabungan masih memakai jendela lama; maksimum 500 target dan timeout 12 detik tetap.

Fixture API menilai tahun kabisat, observasi tepat sebelum/di akhir periode, maintenance bertumpuk dan lintas tengah malam, host tanpa observasi, penolakan tanggal/preset konflik dan batas 31 hari. Fixture DOM memeriksa penolakan hari berjalan serta reset cakupan. Sintaks Python/JS dan diff lulus lokal; Rust/DB/DOM menunggu Actions. Kalender workbook gabungan, pembandingan AddOn/Ultimate, VM Ubuntu/OMV dan endurance v9 satu runner >24 jam tetap terbuka. GitHub-hosted runner maksimal 6 jam per job; belum tersedia runner lab tersendiri yang dapat berjalan kontinu 24 jam. Tidak menggunakan OMV produksi. Paket 0.3.0, tanpa merge, deploy, rilis atau akses produksi.

### v19 · Chrome 200.000 layanan, API dan waktu interaksi · 28 Desember 2026

[Checkpoint d7f50a3](https://github.com/Dot-Dodik/HWMonitoring/commit/d7f50a34bf372fca6ce4dc6cb5ec881aba77c7613cd43595abcd14a5b75d8f8e) lulus lima workflow: [Rust PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52141232561), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52141227793), Android, Windows dan OIDC. API SLA kalender, DOM, audit skala dan benchmark lulus. Sesuai instruksi terbaru pemilik, fokus beralih ke v19/v20; endurance v9 tetap terbuka sampai tersedia runner khusus.

Fixture Chrome kini membuat 5.000 host dengan 10 layanan dan 5.000 host dengan 30 layanan (200.000 layanan), campuran OK/WARN/CRIT/UNKNOWN. SQL menolak ukuran fixture salah dan menjalankan ANALYZE sebelum browser membuka halaman. Uji 12 paginasi pada kelompok ringan/padat dan 12 filter (prefix, subset padat, host persis termasuk host terakhir) memeriksa identitas, site, jumlah setiap status dan total setiap baris yang tampil. Ukur p95 dan maksimum browser Resource Timing mulai permintaan hingga respons, respons hingga dua frame, serta aksi hingga dua frame termasuk debounce 250 ms pada pencarian. Batas API daftar 1.500 ms, filter 1.000 ms dan render 1.000 ms; waktu interaksi dicatat terpisah tanpa batas tambahan.

Sintaks JavaScript dan diff lulus lokal; eksekusi Chrome/Compose menunggu Actions. Fixture SQL tidak mengukur ingest simultan, jaringan fisik, referensi Ultimate atau 24 jam. Pengujian pemulihan VM Ubuntu/OMV tetap terbuka. Paket 0.3.0, tanpa merge, deploy, rilis atau akses produksi.

### v20 · Integritas pemulihan volume Compose · 28 Desember 2026

[Checkpoint 11804be](https://github.com/Dot-Dodik/HWMonitoring/commit/11804be9d62b1c0df37fccb9740363c311aeda3aba10af73986d4a425d6a59a5) lulus lima workflow. [Chrome 200.000 layanan](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52142763820/job/161235328195) lulus 12 pengamatan tiap jenis. P95 daftar API/render/interaksi 8,1/29,4/34,3 ms, filter 9,8/42,6/300 ms. Seluruh ambang API/render terpenuhi. Ini bukti fixture pendek berbasis SQL, bukan ingest simultan atau endurance.

Penguatan `tests/omv-recovery.sh` memverifikasi manifest salinan backup sebelum dan setelah korupsi terkontrol; salinan rusak harus ditolak sebelum restore dan arsip asli tidak berubah. Digest kanonis SHA-256 tiga sampel demo dibandingkan sebelum restart, setelah restart, setelah pemulihan ke volume PostgreSQL baru dan setelah pembacaan HTTP. API wajib mengembalikan CPU 96, Memory 81 dan Filesystem / 21 pada site/host yang benar tanpa resend. Verifikasi ID image container yang benar-benar berjalan pada sumber, restart dan salinan; pemeriksaan seluruh tabel, CA, volume TLS serta sertifikat HTTPS tetap berlaku. Catat waktu monotonic hingga DB, TLS dan pembacaan API terverifikasi. Uji ini tidak mengukur RTO/RPO operasional, pemulihan seluruh VM atau kehilangan daya.

Sintaks shell dan fixture lokal untuk nilai API benar/salah, waktu monotonic dan checksum korupsi lulus. Eksekusi Compose sebenarnya menunggu Actions. Tahap v19/v20 tetap parsial: runner endurance dan VM Ubuntu/OMV khusus belum tersedia; penerimaan operator dan keputusan rilis terpisah. Tidak ada akses produksi, merge, deployment, rilis atau perubahan versi paket.

### v19 · Ingest HTTP bersamaan dengan navigasi Chrome · 28 Desember 2026

[Checkpoint 4912370](https://github.com/Dot-Dodik/HWMonitoring/commit/4912370d180187de16980d638adc4570c1b959a1fb28ca0d84976f8e05ef2763) lulus lima workflow. [Rust PR/job test](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52144411746/job/161240543894) membuktikan penolakan backup rusak, digest tiga sampel dan ID image aktual sama, pembacaan tanpa resend; waktu DB/TLS/HTTP 4,416/10,318/10,881 detik di fixture Compose. Chrome 200.000 layanan dan rollback baseline juga lulus.

Perluasan `tests/chrome-fleet.cjs` menjalankan delapan penulis HTTP loopback bersamaan dengan pengujian 12 paginasi dan 12 filter pada inventaris sintetis 10.000 host/200.000 layanan. Penulis menggunakan site terpisah `chrome-load` (hingga 1.000 host tambahan, tiga metrik), partisi host per penulis, batas 2.000 laporan per penulis dan 45 detik. Setiap jendela permintaan API browser harus beririsan waktu dengan setidaknya satu ingest HTTP yang berakhir 204. Laporkan latensi API, render dan interaksi dengan ambang yang sama. Audit pasca-uji memeriksa jumlah host, tiap host/layanan, jumlah sampel, multiset nilai historis (termasuk kehilangan/duplikasi dengan jumlah tetap), nilai aktif terbaru dan total sampel terhadap laporan yang diakui. Tidak memakai tujuan dinamis; hanya loopback di disposable GitHub-hosted Compose.

Sintaks JavaScript dan fixture audit lokal lulus, termasuk penolakan histori salah dengan jumlah sama serta jendela tanpa overlap. Eksekusi HTTP/Chrome/SQL aktual menunggu CI. Selisih: penulis memakai site tambahan tiga metrik, tidak mengubah seluruh 200.000 layanan yang dibaca, dan uji pendek bukan endurance. VM, gangguan fisik dan penerimaan operator tetap terbuka. Paket 0.3.0; tidak ada merge, deploy, rilis atau akses produksi.

[CI c44b562](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52149119225) gagal pada bukti overlap permintaan filter; Rust push, benchmark, audit skala, Android, Windows dan OIDC lulus. Uji tidak dinyatakan lulus. Naikkan batas keselamatan per penulis dari 2.000 menjadi 4.000 sambil tetap membatasi 45 detik, stagger awal delapan penulis, tolak bila penulis mencapai batas sebelum browser selesai, serta cetak jumlah laporan, rentang waktu dan indeks jendela yang tidak overlap. Syarat 24/24 API overlap dan audit sampel tidak dilonggarkan. Eksekusi ulang menunggu CI.

### v20 · Pembacaan dan penulisan setelah rollback image · 28 Desember 2026

[Checkpoint 0eb4fad](https://github.com/Dot-Dodik/HWMonitoring/commit/0eb4fadcfcd3cf01e950e68c02aafc2d33c6e501f869d57cfd8b13d11bf4249a) lulus kelima workflow. [Rust PR/job test](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52150402892/job/161259750646) membuktikan 24/24 permintaan API browser overlap dengan 13.837 ingest HTTP 204 dari delapan penulis, 41.511 sampel terverifikasi, p95 daftar API/render/interaksi 17,6/38,7/59,3 ms dan filter 23,4/71,4/333,2 ms. Inventaris SQL 10.000 host/200.000 layanan, penulis hingga 1.000 host tambahan pada site lain, jendela 5,858 detik. Bukan endurance dan bukan pengukuran ingest seluruh inventaris.

Uji `tests/omv-rollback.sh` kini menuntut HTTP 204 untuk ingest baseline, kandidat dan salinan rollback, serta tiga nilai eksak pada dashboard (site, host, nama layanan, nilai). Digest SHA-256 sampel baseline harus sama setelah migrasi, sebelum server salinan aktif, setelah pembacaan tanpa resend dan setelah ingest host baru pada image baseline. Salinan harus menerima tiga sampel baru tanpa mengubah histori lama; tiga sampel yang ditulis setelah backup hanya ada di sumber kandidat, sesuai titik pemulihan yang dipilih. Semua tabel sumber migrasi dibandingkan lagi setelah salinan ditulis. Catat waktu monotonic sampai verifikasi DB, baca HTTP, dan tulis HTTP pada salinan. Tidak menganggap rollback mengembalikan data pasca-backup atau mengukur RTO/RPO mesin fisik.

Sintaks shell, diff dan fixture lokal (nilai/host salah ditolak, status non-204 ditolak, timing terbalik ditolak) lulus. Eksekusi Compose nyata menunggu Actions. VM Ubuntu/OMV, uji operator, paritas Ultimate dan endurance v9 kontinu tetap terbuka. Paket 0.3.0; tanpa merge, deploy, rilis atau akses produksi.

### v19 · Audit nilai lengkap pada empat profil HTTP campuran · 28 Desember 2026

[Checkpoint e8ba136](https://github.com/Dot-Dodik/HWMonitoring/commit/e8ba1367fece62a49a1e3c814db26413bd20e9aa4d306afa90ee4d9202381e39) lulus kelima workflow. [Rust PR/job test](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52155608383/job/161276450567) membuktikan rollback baseline: DB/baca/tulis 4,027/8,619/9,220 detik, tiga sampel awal utuh, tiga sampel baru di salinan, tiga sampel pasca-backup tetap hanya di sumber migrasi. Chrome juga lulus 24/24 overlap, 23.705 laporan dan 71.115 sampel; bukan endurance. [Isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52155608383/job/161276450167) lulus keempat profil campuran; pada 10.000 host/200.000 layanan p95 daftar/filter/visibilitas 22,966/10,250/851,126 ms. Dashboard dan pencarian persis 560,902/841,729 ms.

Perkuat `scripts/benchmark.py`: empat profil 1.000 × 10, 5.000 × 10, 10.000 × 10 dan 5.000 × 10 + 5.000 × 30. Setiap gelombang memiliki timestamp laporan unik pada lingkup basis data uji; seluruh host dalam tahap memakai penanda sama. Triplet CPU/memori/disk berbeda per host. Oracle SQL independen membangkitkan identitas layanan dan nilai yang diharapkan, menolak host/layanan hilang atau tambahan, nilai aktif salah, sampel bertimestamp salah, dan selisih jumlah. Digest SHA-256 baris histori kanonis per layanan sebelum gelombang harus sama sesudah gelombang (dengan mengecualikan timestamp baru). Pada 1.000 host, dua transaksi rollback-only mengubah satu nilai baru dan satu nilai historis tanpa mengubah jumlah baris; masing-masing harus ditolak, lalu audit positif diulang. Pengujian ini tidak mengubah sumber selain DB fixture, tidak mengirim keluar loopback.

Catat jumlah sampel yang terverifikasi, timestamp gelombang, durasi audit serta p95. Jadikan flag sasaran daftar host 1.500 ms, filter host 1.000 ms, visibilitas 30.000 ms sebagai gerbang CI; tambahkan dashboard 1.500 ms dan pencarian persis 1.000 ms berdasarkan sasaran daftar/filter. Tidak menambah sasaran XLSX. Hasil negatif difailkan, bukan dilonggarkan atau diulang diam-diam. Uji lokal kompilasi Python, diff, triplet unik dan alur penolakan dengan SQL stub lulus; SQL PostgreSQL serta ambang aktual menunggu Actions. Fixture pendek ini tidak menggantikan v9 kontinu, VM Ubuntu/OMV atau uji operator. Paket 0.3.0, tanpa merge/deploy/rilis/akses produksi.

### v20 · Verifikasi keamanan HTTPS pemulihan Compose · 28 Desember 2026

[Checkpoint 20d45fe](https://github.com/Dot-Dodik/HWMonitoring/commit/20d45fedca9dfb438a80c2f072f558d7a404b27e7652e6b3b51a2551c01d8154) lulus kelima workflow. [Isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52164114913/job/161303642432) membuktikan empat profil HTTP campuran dengan 10.000/50.000/100.000/200.000 sampel baru terverifikasi, digest histori sama, dan kedua korupsi nilai dengan jumlah tetap terdeteksi lalu di-rollback. Seluruh lima sasaran p95 terpenuhi pada setiap profil. Profil terbesar 10.000 host/200.000 layanan: p95 daftar 15,919 ms, filter 5,989 ms, dashboard 466,952 ms, pencarian persis 684,774 ms, visibilitas 691,632 ms, ingest 10,577 ms, audit 2,797 detik. Bukan endurance dan bukan bukti kapasitas fisik.

Perluas `tests/omv-recovery.sh`: pada sumber, restart sumber, dan salinan hasil restore, periksa binding port aktual melalui Docker inspect. Hanya gateway 443/tcp yang boleh dipetakan ke 127.0.0.1:18444; database dan server tidak memiliki published port. HTTPS lab memakai CA dari arsip sebagai satu-satunya trust anchor, pemeriksaan nama host dan sertifikat tetap aktif. Trust store kosong wajib gagal sebelum HTTP dikirim. Dashboard HTTPS harus menolak tanpa token, token acak salah, dan token agen (401), serta menerima admin dari konfigurasi arsip dengan role/actor admin dan tiga nilai asli eksak. Token dibaca dari file privat tanpa mencetak atau meneruskan nilai ke command line. Uji tidak memasukkan kredensial pengguna nyata, tidak mengirim ke luar loopback, dan tidak memodifikasi kebijakan login. Digest sampel harus tetap sama setelah pemeriksaan. Waktu verifikasi internal HTTP tetap dicatat terpisah dari waktu hingga seluruh pemeriksaan keamanan HTTPS selesai.

Sintaks shell, diff, fixture TLS lokal dengan CA dan sertifikat IP loopback (termasuk penolakan simulasi token agen diterima, nilai salah, file kredensial terlalu terbuka), serta fixture port wildcard/backend lulus. Integrasi Caddy/Compose nyata menunggu Actions. Bukti ini tidak menggantikan validasi firewall/jaringan VM Ubuntu/OMV, sesi operator, OIDC/TOTP produksi, sertifikat publik atau endurance v9 24 jam. Paket 0.3.0, tanpa merge, deploy, rilis atau akses produksi.

### v19 · Render daftar Services dan filter status saat ingest · 28 Desember 2026

[Checkpoint 149ef25](https://github.com/Dot-Dodik/HWMonitoring/commit/149ef254beb0700077a85d0fa7d4d8dbe799dec2ae3f6b97c20f5b16463a925c) lulus kelima workflow. [Rust PR/job test](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52170439274/job/161324087092) membuktikan HTTPS sumber, restart dan restore dengan CA/admin arsip, penolakan CA tak dipercaya serta tanpa/invalid/token agen; binding gateway hanya loopback, port backend tidak dipublikasikan. Waktu DB/TLS/baca internal/keamanan HTTPS 4,322/10,100/10,838/11,118 detik, digest sampel sama. Rollback baseline tulis 9,578 detik. Chrome 24/24 overlap, 17.899 laporan dan 53.697 sampel. Bukti Compose/fixture pendek, bukan VM atau endurance.

Perluas `tests/chrome-fleet.cjs`: selain 12 paginasi dan 12 pencarian All Hosts, buka Services sebagai Viewer dengan site fixture 10.000 host/200.000 layanan. Uji enam halaman CRIT, filter WARN/UNKNOWN/OK/PROBLEM, prefix kelompok 30 layanan, host terakhir pada masing-masing kelompok 10 dan 30 layanan, dan reset pencarian (delapan filter). Oracle identitas independen memeriksa jumlah hasil 40.000 CRIT/WARN/UNKNOWN, 80.000 OK, 120.000 PROBLEM, urutan prioritas, host, layanan, nilai, site serta tombol paginasi dan larangan aksi massal Viewer. Hitung waktu API, render dua frame dan interaksi; batas p95 API daftar 1.500 ms, filter 1.000 ms, render 1.000 ms tetap. Tidak memanggil endpoint luar.

Fase Services memakai delapan penulis HTTP pada site sintetis terpisah (maksimum 1.000 host, 8.000 laporan per penulis, 45 detik) sehingga seluruh 14 jendela API harus beririsan dengan ingest 204; fase All Hosts tetap 24/24 dan batas 4.000/penulis. Audit per site memeriksa seluruh nilai dan histori penulis, tanpa menggabung log atau mengklaim endurance. Sintaks JavaScript dan fixture oracle/overlap lokal lulus; Chrome/Compose aktual menunggu Actions. Pengujian belum mencakup UI NOC pada skala tersebut, VM fisik, gangguan fisik, operator, paritas Ultimate atau v9 kontinu. Paket 0.3.0, tanpa merge/deploy/rilis/akses produksi.

[CI 0413ee3](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52178336853) lulus job browser/API/Compose, Android, Windows, OIDC, Rust push dan audit-scale. [Job test](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52178336853/job/161349595421) membuktikan Services 14/14 overlap, 15.555 laporan/46.665 sampel, p95 daftar API/render 433,3/40,6 ms, filter 509,6/41,1 ms. All Hosts 24/24, 14.432 laporan/43.296 sampel. [Isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52178336853/job/161349595783) gagal pada tahap 200.000 layanan: pencarian persis p95 1.054,583 ms, melewati batas 1.000 ms. Empat profil data/audit lulus, tetapi workflow tidak hijau. Tidak mengulang diam-diam atau melonggarkan ambang.

Optimalkan `src/dashboard.sql`: agregat host/stale dan distribusi state melalui satu GROUPING SETS atas inventaris aktif. Gunakan hasil ringkasan bersama yang kecil, tanpa materialisasi seluruh relasi layanan; inlining memungkinkan perencana PostgreSQL menerapkan filter layanan sebelum join host. Baris lengkap hanya untuk halaman yang diminta; total site tetap independen dari pencarian/status dan berada pada snapshot satu statement. Tidak mengubah kontrak API, pemilihan host enabled, status layanan, urutan, wildcard literal, ataupun menambah migrasi. Chrome kini juga memeriksa ringkasan 10.000 host/200.000 layanan/120.000 masalah tetap pada setiap filter. Model lokal ekuivalensi grup (termasuk site kosong, nama host sama lintas site, stale, state lain), sintaks JS, dan diff lulus; SQL PostgreSQL dan gerbang p95 menunggu CI ulang. Paket 0.3.0, tanpa akses produksi.

### v19 · NOC skala 10.000 host saat ingest · 28 Desember 2026

[Checkpoint 16c6f54](https://github.com/Dot-Dodik/HWMonitoring/commit/16c6f54c7434b51d3061428f6b62b4d57b032160b27da31364e51612f09f4dc8) lulus lima workflow. [Isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52179787319/job/161354230163) lulus seluruh lima gerbang pada empat profil, termasuk pencarian persis 830,131 ms dan dashboard 506,752 ms pada profil terbesar. [Chrome](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52179787319/job/161354230218) lulus All Hosts 24/24 dan Services 14/14 overlap (20.531/18.749 laporan, 61.593/56.247 sampel); Services p95 API daftar/filter 203,1/329 ms dan render 35,8/46,6 ms. Tidak ada perubahan ambang.

Tambahkan fase NOC Viewer pada inventaris SQL 10.000 host/200.000 layanan: empat paginasi dan sembilan perubahan filter termasuk pencarian nama layanan, host persis ringan/padat serta ACK kosong. Oracle memeriksa urutan menurut kepadatan CRIT/WARN, fokus layanan sesuai filter, status keseluruhan host, klasifikasi, total dan hitungan status, ringkasan site tetap, kontrol Viewer dan hasil kosong. Fase independen memakai delapan penulis loopback di site sintetis ketiga; semua 13 permintaan API wajib overlap dengan ingest 204, audit setiap host/layanan dan histori tetap. Gerbang p95 API daftar/filter 1.500/1.000 ms, render 1.000 ms; interaksi dicatat. Uji sintaks dan oracle lokal lulus; eksekusi Chrome/Compose aktual menunggu CI. Tidak membuktikan kondisi hardware nyata, jaringan fisik, VM, paritas Ultimate atau v9 kontinu. Paket 0.3.0; tanpa merge/deploy/rilis/akses produksi.

[CI 9d40249](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52184865191/job/161370722004) gagal pada fase NOC: penulis mencapai batas keselamatan sebelum probe selesai; All Hosts 24/24 dan Services 14/14 overlap, seluruh gerbang keduanya lulus. Benchmark, audit-scale, Rust push, Android, Windows dan OIDC lulus. Karena cleanup penulis dapat menutupi penyebab probe, pertahankan kegagalan probe asli dan catat waktu API jika probe selesai tetapi penulis gagal. Optimasi `src/noc.sql`: gunakan relasi scoped NOT MATERIALIZED, agregasi kecocokan setiap host tanpa sortir fokus seluruh layanan, pilih fokus dengan lateral hanya untuk 50 kartu halaman, serta materialisasi nilai hardware hanya pada layanan hardware yang cocok. Ringkasan seluruh site dan prioritas/status/ACK/hardware historis tidak berubah; snapshot tetap satu statement. Model lokal kesetaraan pemilihan fokus dan predikat hardware lulus; PostgreSQL nyata dan ambang browser menunggu CI ulang. Batas penulis, 13 overlap dan seluruh ambang p95 tetap.

### v20 · Pemulihan kredensial dan isolasi sesi HTTPS Compose · 28 Desember 2026

[Checkpoint 0b0fba5](https://github.com/Dot-Dodik/HWMonitoring/commit/0b0fba55c7a92b50bd19559804e1c15d19eeaf29bb65d11e1505972ef8f0173b) lulus kelima workflow. [Chrome/Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52186330606/job/161375429430) membuktikan NOC 10.000 host/200.000 layanan, 13/13 overlap, 12.184 laporan HTTP 204 dan 36.552 sampel; p95 API daftar/filter 426,9/577 ms serta render 36,2/301,1 ms. All Hosts, Services, benchmark dan regresi autentikasi lulus. Tidak ada perubahan ambang.

Perluas `tests/omv-recovery.sh` dengan `tests/omv-session-recovery.py`. Di profil Compose disposable, buat akun lokal melalui HTTPS tervalidasi CA arsip, dua sesi nyata, cabut satu sebelum backup. Setelah restart dan restore, sesi aktif harus menampilkan tiga nilai asli tanpa resend, sesi tercabut harus tetap 401. Pada salinan, password salah harus ditolak, cabut sesi arsip melalui API logout, login kembali memakai password arsip, lalu cabut sesi baru; ketiganya wajib 401 dan tabel sesi kosong. Hentikan salinan sebelum memulai sumber pada port loopback yang sama; sesi sumber yang aktif harus masih diterima, sesi yang sebelumnya tercabut tetap ditolak. Digest kanonis tabel kredensial lokal dan sesi sumber harus identik, digest sampel tetap sama. Catat waktu monotonic hingga pencabutan sesi salinan terverifikasi secara terpisah. Credential fixture tersimpan sementara dengan izin privat, tanpa mencetak nilainya atau mengirim keluar loopback; cleanup menghapus kedua stack dan volume lab termasuk saat gagal.

Sintaks shell/Python dan model transport palsu lokal (siklus dua sesi, restore, pencabutan salinan, sumber tidak berubah dan izin file yang terlalu terbuka ditolak) lulus. Eksekusi HTTPS/Compose/PostgreSQL nyata menunggu CI. Ini bukan rotasi kredensial produksi, bukan bukti OIDC/TOTP pada pemulihan VM, bukan pengukuran RTO/RPO mesin atau endurance 24 jam. Paket 0.3.0, tanpa merge/deploy/rilis/akses produksi.

### v19 · Audit isi workbook saat ingest pada semua profil · 28 Desember 2026

[Checkpoint 833af18](https://github.com/Dot-Dodik/HWMonitoring/commit/833af18ad04776dcb640c5c095beb9662f2fe1d0c59ada8f9cf68e3644efa346) lulus kelima workflow. [Compose/Chrome](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52192059719/job/161393861144) membuktikan akun lokal/sesi melalui HTTPS, sesi yang dicabut tidak hidup lagi setelah restore, pencabutan sesi salinan tanpa memengaruhi sumber; waktu DB/TLS/baca HTTP/keamanan HTTPS/pencabutan 4,631/10,864/11,872/12,249/14,201 detik. Digest histori dan kredensial sumber sama, tanpa resend. Benchmark dan regresi browser lulus.

Perluas benchmark empat profil pendek: tiap gelombang ekspor 20 host yang mencakup host yang sedang ditulis, bukan 20 host tetap. Pada profil terakhir pilih lima host ringan dan 15 padat (500 layanan tepat), lalu cek permintaan 510 layanan ditolak HTTP 413. Oracle workbook independen memeriksa lima nama lembar, cakupan Ringkasan, seluruh identitas unik status dan SLA host/layanan, nilai, state dan satuan. CPU pada host di gelombang berjalan boleh berasal dari nilai sebelum atau sesudah laporan itu; host di luar gelombang harus memiliki nilai sesuai fase. Periksa kesamaan akhir snapshot SLA, jumlah durasi/jeda 86.400 detik, konsistensi penyebut cakupan, ketersediaan numerik atau kosong bila tanpa pengamatan, serta tidak ada maintenance fixture. Kejadian wajib berada di cakupan dan sesuai jumlah ringkasan, bukan oracle riwayat kejadian lengkap. Setiap jendela HTTP ekspor harus overlap dengan sekurangnya satu ingest 204 dalam gelombang yang sama; ukur latensi HTTP tanpa waktu parsing lokal. Lima ambang p95 lain tetap dan waktu XLSX dilaporkan tanpa menetapkan ambang baru.

Dua unit test oracle lokal lulus termasuk sembilan perubahan nilai, duplikasi, cakupan, unit/status, SLA dan metadata dengan jumlah baris tetap; sintaks Python dan diff lulus. Tambahkan unit test ke CI sebelum benchmark nyata. Eksekusi SQL/HTTP/XLSX dan gerbang latensi menunggu Actions. Ini bukan validasi visual Excel, ekspor semua 200.000 layanan sekaligus, paritas Ultimate, gangguan fisik atau endurance v9. Paket 0.3.0; tanpa merge/deploy/rilis/akses produksi.

### v20 · Antrean tertunda dan sequence pada pemulihan Compose · 28 Desember 2026

[Checkpoint a249885](https://github.com/Dot-Dodik/HWMonitoring/commit/a249885a4bcaff799164bc17518ddd1e2ba29d390bc3934d86fecfda3959d049) lulus lima workflow. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52199428795/job/161417543927) membuktikan 80/80 unduhan workbook overlap ingest, 22.000 baris layanan terverifikasi, permintaan 510 layanan ditolak 413, ekspor 500 layanan p95 779,380 ms pada profil 200.000 layanan; seluruh lima gerbang performa tetap lulus. Regresi Compose/Chrome dan autentikasi lulus.

Perluas pemulihan Compose disposable: setelah gateway/server berhenti, isi dua antrean sintetis (contact/webhook) masing-masing satu pekerjaan lewat jatuh tempo, satu delivered dan satu terminal failed, tanpa alamat penerima; buat gap sequence lima ID untuk lima tabel. Sebelum backup, setelah restart sumber, sebelum dan setelah startup salinan serta setelah tulis di salinan, cek hitungan/status/attempt dan digest kanonis antrean serta Cardbook. Periksa lingkungan container dan konfigurasi database bahwa kanal pengiriman tidak aktif. Bandingkan last_value dan is_called seluruh sequence publik sebelum backup dan segera setelah pg_restore, tidak hanya max(id).

Setelah pembacaan dan pencabutan sesi di salinan lulus, kirim satu laporan baru melalui HTTPS loopback dengan CA arsip; harus 204, tiga nilai benar, tiga sampel tersimpan tanpa duplikasi, ID host/check/event/notifikasi melampaui high-water sebelum backup. Histori awal dan antrean tidak berubah. Hentikan salinan lalu mulai sumber; laporan baru tidak boleh ada di sumber, digest antrean, histori, autentikasi dan sequence sumber sama. Catat waktu monotonic hingga tulis dan audit salinan terverifikasi. Sintaks shell/Python serta oracle lokal nilai salah, ID terpakai ulang, baris hilang dan jumlah salah lulus; SQL dan Compose aktual menunggu Actions. Tidak menguji pengiriman aktif/pemulihan VM, RTO/RPO mesin, paritas Ultimate atau endurance v9. Paket 0.3.0; tanpa merge/deploy/rilis/akses produksi.

### v19 · Kehilangan ACK transport pada 1.000 host · 28 Desember 2026

[Checkpoint 841a37c](https://github.com/Dot-Dodik/HWMonitoring/commit/841a37c95111e97e2a7cfee586d664d71c4b074755284f7ccbdcd2cc53471f1e) lulus lima workflow. [Compose/Chrome](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52206018647/job/161438610583) membuktikan enam pekerjaan antrean tanpa pengiriman, seluruh sequence termasuk gap, tiga sampel baru lewat HTTPS pada salinan, sumber tidak berubah; pemulihan hingga tulis terverifikasi 15,627 detik.

Tambahkan skenario terpisah benchmark: relay HTTP loopback memutus 500 permintaan sebelum diteruskan dan membuang 500 respons setelah upstream benar-benar 204. Seluruh 1.000 klien harus mengalami RemoteDisconnected; selain itu tidak dihitung sebagai ACK hilang. Setelah relay pulih, kirim laporan lebih baru untuk semua host, tandai ACK fixture dan rekam keadaan aktif, lalu replay laporan lama dua kali. Oracle SQL memeriksa identitas, timestamp, nilai, kardinalitas 6.000 sampel unik, histori lama yang sudah committed dan tidak berubahnya state, ACK serta jumlah kejadian/antrean. Sampel yang baru dipulihkan bersifat history-only. Sintaks dan relay palsu lokal (termasuk penolakan 503) lulus; Rust/PostgreSQL aktual menunggu Actions. Ini simulasi transport aplikasi, bukan spool agen nyata, gangguan jaringan fisik, pemulihan VM, paritas Ultimate atau endurance 24 jam.

### v20 · Pemulihan Compose dengan volume histori 10.000 host · 28 Desember 2026

[Checkpoint 3cff747](https://github.com/Dot-Dodik/HWMonitoring/commit/3cff747b14fa4cb9a57b5fffcdb68af11ebde5111d5513659bb8b583765c7421) lulus lima workflow setelah satu ulang CI. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52213400335/job/161462332593) membuktikan 1.000 ACK hilang, 3.000 laporan pemulihan/replay dan 6.000 sampel unik; state/ACK serta histori committed tetap. [Upaya awal Chrome](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52213400335/job/161462332323) gagal filter p95 NOC 1.200,5 ms; [ulang](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52213400335/job/161465871909) lulus 509,8 ms tanpa mengubah runtime atau ambang, 13/13 overlap. Variasi runner tetap menjadi keterbatasan; pemulihan Compose sampai tulis 15,455 detik.

Perluas fixture backup Compose disposable dengan 10.000 host, 100.000 layanan aktif dan 300.000 sampel sejarah melalui SQL saat server berhenti. Setiap host 10 layanan; tiga timestamp berbeda per layanan, state, nilai, ACK dan unit tertentu. Simpan timestamp fixture dari transaksi awal. Oracle SQL independen membandingkan seluruh identitas host/layanan/sampel, nilai/state/ACK/unit, timestamp serta jumlah unik dan digest seluruh baris host/check/sample (termasuk ID). Verifikasi sebelum backup, setelah restart sumber, setelah restore sebelum server mulai, setelah tulis pada salinan dan setelah kembali ke sumber. Pemeriksaan HTTPS dengan CA/admin arsip memeriksa total 10.000 host/100.000 layanan dan nilai seluruh layanan pada host batas pertama/terakhir setelah restart dan restore. Semua gerbang antrean, sequence, sesi, checksum rusak, isolation dan tulis yang sudah ada tetap berlaku. Catat waktu pg_dump, ukuran backup, pemulihan DB termasuk audit skala, dan waktu hingga baca/tulis terverifikasi. Sintaks shell/Python serta wrapper oracle (jumlah salah, delta salah, digest cacat dan baris ekstra) lulus lokal; PostgreSQL, Compose, HTTPS aktual menunggu Actions. SQL fixture bukan bukti ingest 300.000 sampel aktual, VM fisik, RTO/RPO operasional atau endurance; tidak ada akses/pengiriman produksi.

### v19 · Konsolidasi agregat ringkasan NOC · 28 Desember 2026

[Checkpoint 023d5a3](https://github.com/Dot-Dodik/HWMonitoring/commit/023d5a32b73f8ec5cd166f6ab1298b5ad230dd793fe594c9b9b1cb2b405cfd0c) lulus lima workflow. [Compose/Chrome](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52220410736/job/161484747533) membuktikan fixture SQL 10.000 host, 100.000 layanan, 300.000 sampel, oracle dan digest semua identitas tetap setelah restore/penulisan salinan/sumber. pg_dump 0,920 detik/2.341.452 byte; DB/TLS/baca/pemeriksaan HTTPS/pencabutan/tulis dan audit 25,274/31,402/32,606/33,387/35,260/47,594 detik. Semua gerbang keamanan dan antrean lulus. NOC API p95 filter 932,6 ms mendekati ambang 1.000 ms; kegagalan 1.200,5 ms pada checkpoint sebelumnya tetap tercatat.

Kurangi pembacaan inventaris berulang pada `src/noc.sql` dengan GROUPING SETS ((site,host),(state)). Agregat host mempertahankan stale, tier, prioritas, status count, dan predicate pencarian/status/ACK; agregat state memberikan total layanan dan seluruh distribusi state (termasuk nilai legacy yang mungkin ada). Materialisasi hanya hasil kecil grup, bukan seluruh layanan. Hardware/fokus/paginasi dan summary independen dari filter tetap, satu snapshot statement. Tambahkan log kasus API NOC per filter/status/halaman sintetis sebelum evaluasi ambang untuk mengidentifikasi probe lambat, tanpa menaikkan batas, mengurangi overlap atau mengganti oracle. Model ekuivalensi 192 kombinasi lokal (site kosong, host sama lintas site, legacy state, wildcard literal, ACK dan stale), sintaks JS serta diff lulus; PostgreSQL aktual dan p95 menunggu CI. Tidak klaim performa stabil lintas runner, paritas, VM atau endurance.

### v19 · Pencarian persis dashboard saat ingest padat · 28 Desember 2026

[CI 69518f1](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52222194550) lulus [Chrome/Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52222194550/job/161490496392) NOC 13/13 overlap, 10.114 laporan/30.342 sampel, API p95 daftar/filter 343,8/495 ms (semua kasus tercatat); pemulihan Compose skala hingga tulis 40,981 detik. Namun [benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52222194550/job/161490496324) gagal gerbang terpisah pencarian persis dashboard 1.097,208 ms >1.000 ms di 200.000 layanan, dashboard 781,196 ms, audit/XLSX dan empat gerbang lain lulus. Status keseluruhan 4/5, bukan hijau.

Perbaiki ringkasan `src/dashboard.sql`: agregasikan check aktif per site/host/state sebelum join ke host enabled; materialisasi hanya kelompok yang enabled, bukan seluruh layanan. Host/stale/pending dan distribusi state disusun dari kelompok kecil itu menggunakan count/sum/max, termasuk state legacy dan site kosong. Jalur hasil filter/pencarian tetap memakai scoped NOT MATERIALIZED, literal substring, prioritas dan pagination yang sama. Tetap satu snapshot, tanpa migrasi atau perubahan ambang. Model lokal 180 profil dengan host disabled/orphan, site kosong, state legacy, pending dan stale lulus; PostgreSQL nyata serta seluruh batas p95 menunggu CI ulang. Jangan menyimpulkan optimasi NOC menyebabkan kegagalan dashboard atau bahwa variasi runner telah teratasi.

### v9/v19 · Peak RSS observasi yang dapat diverifikasi · 28 Desember 2026

[CI b776971](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52223890755) membuktikan [benchmark kapasitas](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52223890755/job/161495923577) exact_search p95 697,510 ms (sebelumnya 1.097,208 ms), dashboard 444,944 ms pada 200.000 layanan; seluruh lima gerbang, audit 360.000 sampel dan workbook lulus. [Chrome/Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52223890755/job/161495923860) NOC 13/13 overlap, 13.761 laporan/41.283 sampel, p95 API daftar/filter 435,1/677,9 ms; restore skala hingga tulis 41,747 detik. Namun verifier smoke menolak resources 3: pembacaan raw Linux VmHWM dan VmRSS berubah dari 9.972 menjadi 9.960 KiB; 4/5 workflow, tidak dinyatakan hijau.

Perbaiki producer `scripts/endurance.py`: raw VmHWM dan VmRSS tetap dicatat per putaran; `server_peak_kib` adalah maksimum kumulatif observasi dari keduanya untuk executable/proses yang diverifikasi. Marker `memory_telemetry=observed-peak-v1` memungkinkan verifier menghitung ulang persis puncak kumulatif; nilai raw positif, tipe dan peak yang naik tanpa bukti atau berkurang wajib ditolak. Laporkan jumlah interval penurunan raw HWM (pengukuran procfs aproksimatif) tanpa mengubah raw, memoles log lama atau mengklaim nilai RAM fisik. Gerbang binary, CPU continuity, timing, storage, sampel dan 24 jam tetap. 18 unit test lokal lulus termasuk regresi 9.972→9.960, RSS di atas HWM, peak palsu, marker salah, dan backward compatibility bukti lama. Smoke aktual baru menunggu CI; v9 24 jam tetap terbuka, satu runner >24 jam diperlukan.

### v20 · Pemulihan autentikasi TOTP aktif · 28 Desember 2026

[CI c2aee6a](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52225669097) lulus lima workflow; [benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52225669097/job/161501588424) exact_search p95 812,598 ms, [Chrome/Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52225669097/job/161501588319) NOC p95 filter 652,6 ms dengan 13 overlap, restore fixture SQL 10.000 host/100.000 layanan/300.000 sampel hingga tulis/audit 44,985 detik. Smoke peak RSS lulus, binary diverifikasi; bukan 24 jam kontinu.

Perluas pemulihan Compose dengan enrollment TOTP riil melalui HTTPS loopback menggunakan CA arsip. Verifikasi default OFF, hidupkan TOTP dengan Google tetap OFF hanya di lab, tolak sesi revisi lama dan token statis, konsumsi dua dari delapan recovery code. Backup harus mencakup kunci penyimpanan, faktor terenkripsi, kebijakan, last_step, digest recovery code dan sesi. Pada salinan fresh-volume, buktikan login password saja ditolak, kode yang dipakai sebelum backup tetap ditolak, kode TOTP baru sah memakai faktor hasil restore dan tidak dapat diputar ulang, recovery code baru juga sekali pakai. Tulis report baru dengan agen sintetis lalu baca lewat sesi MFA, cabut semua sesi aktif salinan; cek enam recovery code tersisa di sumber dan empat di salinan serta hash state autentikasi sumber tetap sama. Kredensial privat tidak dicetak; tidak ada pengiriman eksternal. Sintaks shell/Python, diff dan enam vektor RFC 6238 lulus lokal. Pengujian integrasi masih menunggu Actions; VM/operator, Google nyata, paritas dan endurance v9 tetap terbuka.

### v20 · Injeksi kunci TOTP salah pada salinan restore · 28 Desember 2026

[CI e57270a](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52228969397) lulus lima workflow. [Compose/Chrome](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52228969397/job/161512131065) membuktikan faktor aktif terdekripsi, replay TOTP/recovery ditolak, sesi dicabut, sumber tidak berubah (6 kode tersisa vs 4 pada salinan), pemulihan fixture 10.000 host/100.000 layanan/300.000 sampel sampai tulis/audit 44,965 detik. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52228969397/job/161512130829) seluruh lima target lulus, exact_search p95 946,968 ms pada 200.000 layanan, smoke 12 detik 100 host/3 putaran binary_checked=true dan endurance_24h=false.

Perluas uji dengan env privat bersalin dari arsip dan kunci TOTP acak berbeda tetapi valid secara format; recreate hanya server/gateway salinan pada volume yang sama. TOTP baru harus ditolak 503, password saja 428 dan recovery lama 401. Kode recovery independen tetap merupakan faktor kedua sah ketika kunci TOTP tidak dapat membuka ciphertext, bukan bypass password; konsumsi tepat sekali, logout, tolak replay. Kebijakan, ciphertext, last_step, sesi dan state autentikasi lain tidak boleh berubah selain pengurangan satu recovery code serta rate limiter yang tercatat. Kembalikan env asli, pastikan snapshot autentikasi tetap sama sebelum login, tolak lagi kode yang dikonsumsi saat gangguan, buktikan TOTP benar, lanjutkan verifikasi tulis dan audit sumber. Salinan akhirnya memiliki tiga recovery code tersisa, sumber enam. Catat waktu injeksi terpisah dari recovery dasar dan jangan mencetak kunci. Sintaks dan mock urutan request serta salinan env privat lulus lokal; integrasi menunggu Actions. Belum menggantikan VM, operator, paritas, Google nyata maupun endurance v9.

### v19 · Kegagalan penyimpanan serentak 1.000 host · 28 Desember 2026

[CI 0e4f7a0](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52235113388) lulus lima workflow. [Compose/Chrome](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52235113388/job/161531547512) membuktikan salah kunci TOTP 503, recovery satu kali, replay ditolak, kunci arsip kembali dan sumber tetap utuh, 82,082 detik sampai tulis/audit termasuk interval injeksi 32,783 detik; selisih 49,299 detik bukan pengukuran RTO tanpa fault tersendiri. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52235113388/job/161531547573) lima sasaran lulus, exact_search p95 530,569 ms pada 200.000 layanan, smoke 100 host/3 putaran 12 detik binary_checked=true dan endurance_24h=false.

Pertahankan uji SQLSTATE 53100 satu host dan penolakan pesan privat. Tambah cluster loopback baru dengan 500 host baseline, kemudian delapan client mengirim 1.000 laporan pada trigger AFTER INSERT sampel yang menolak semua tulis dengan 53100. Setengah upaya mengubah host sebelumnya, setengah membuat host baru; semua wajib HTTP 503, snapshot host/check dan jumlah event/notifikasi/antrean serta digest histori identik, tidak ada sampel gelombang ditolak dan dashboard 500 host tetap terbaca. Hapus trigger pada cluster disposable; 1.000 laporan baru diakui, tepat 1.000 host dengan 3.000 layanan aktif sesuai nilai terbaru. Replay dua kali atas 1.000 laporan tertolak wajib menghasilkan tepat satu sampel histori per layanan, 7.500 sampel total termasuk baseline; oracle independen menguji identitas, nilai, timestamp dan duplikasi, digest kedua gelombang committed serta live state/ACK tidak berubah. Catat jumlah status, p95 penolakan/pemulihan dan durasi replay/audit. Sintaks, stub loopback dan mock oracle menolak status, marker bocor, nilai/jumlah salah serta duplikasi; integrasi menunggu Actions. Tidak mengisi disk fisik, bukan bukti spool agen maupun endurance 24 jam, VM/operator/paritas tetap terbuka.

### v19 · Perbaikan kesiapan worker laboratorium · 28 Desember 2026

[CI e825149](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52271068057) 4/5 workflow lulus; [isolated-benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52271068057/job/161647945809) gagal pada test-workers.sh saat INSERT karena relation monitored_hosts belum ada. Ini terjadi sebelum skenario storage fleet baru, sehingga belum ada bukti integrasinya. Ganti port tetap server/pull dengan port loopback sementara; startup harus membuktikan proses sendiri masih hidup, schema sudah ada pada cluster yang dimiliki, healthz dan listener pull siap sebelum INSERT. Tunggu dua worker terdaftar dan tepat satu polling sukses tanpa kegagalan; setelah penghentian worker tunggu tepat enam sampel (bukan tidur tetap), gagal jika duplikasi, proses mati, atau batas waktu terlampaui. Tetap wajib tiga sampel awal serta site tidak ditugaskan tidak tersentuh. Sintaks shell dan mock HTTP registrasi tertunda serta penolakan duplikasi/kegagalan lulus. Tidak mengubah runtime, ambang p95, versi, atau status v9/v19/v20; CI ulang menunggu.

### v20 · Audit definisi schema, owner dan ACL pemulihan · 28 Desember 2026

[CI 8264613](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52273317907) lulus lima workflow; [benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52273317907/job/161655393326) readiness worker, satu poll dan failover lulus, simulasi 53100 menolak 1.000 laporan dari 500 host lama/500 baru, recovery 1.000 dan replay 2.000 HTTP 204, tepat 7.500 sampel unik, histori/live state/ACK terjaga; p95 recovery 6,673 ms, recovery/replay/audit 2,326 detik. Lima gerbang kapasitas lulus, exact_search p95 936,952 ms pada 200.000 layanan, smoke 100 host/3 putaran binary_checked=true tetapi endurance_24h=false. [Compose/Chrome](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52273317907/job/161655393897) restore fixture TOTP salah-kunci dan sumber utuh; hingga tulis/audit 68,618 detik termasuk injeksi 31,23 detik.

Tambahkan checksum schema-only PostgreSQL lengkap (tanpa no-owner/no-privileges) pada arsip lab. Normalisasi hanya pasangan nonce restrict/unrestrict pg_dump yang valid dan berada di batas output; tolak dump terpotong atau tidak berisi DDL/ACL penting. Hash definisi tabel, constraint, index, fungsi, trigger, owner dan ACL melewati restart, restore fresh volume sebelum startup, sesudah startup, tulis salinan dan sumber akhir. Tambahkan indeks lab di salinan sebelum startup; deteksi drift, hapus dan buktikan hash kembali cocok. Catat waktu probe terpisah, jangan mencetak schema atau rahasia. Self-test lokal membuktikan nonce berbeda tetap setara, perubahan DDL/fungsi/owner/ACL dan dump rusak ditolak; integrasi menunggu Actions. Tidak mencakup role/password global, VM/operator, produksi, paritas Ultimate atau endurance 24 jam.

### v19 · Profil kegagalan penyimpanan 10.000 host · 28 Desember 2026

[CI e9044c4](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52276257787) lulus lima workflow. [Compose/Chrome](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52276257787/job/161665176624) schema/owner/ACL fingerprint identik setelah restart/restore/tulis/sumber, indeks tambahan terdeteksi dan dibersihkan (probe 0,706 detik). Restore fixture 10.000 host/100.000 layanan/300.000 sampel hingga tulis/audit 82,681 detik termasuk injeksi TOTP 32,507 detik; bukan RTO normal. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52276257787/job/161665176840) 1.000 HTTP 503, recovery/replay 3.000 HTTP 204, 7.500 sampel unik, lima gerbang kapasitas lulus dan exact_search p95 937,511 ms pada 200.000 layanan; smoke binary_checked=true, endurance_24h=false.

Pertahankan profil 1.000 host dan tambah profil 10.000 pada cluster sintetis independen. Baseline 5.000 host/15.000 sampel, delapan client mengirim 10.000 laporan yang wajib ditolak SQLSTATE 53100/HTTP 503 (5.000 perubahan host lama, 5.000 pendaftaran baru), tidak ada efek parsial. Setelah trigger dilepas, terima 10.000 laporan terkini/30.000 layanan lalu replay dua kali atas 10.000 laporan tertolak; tepat 75.000 sampel unik, nilai dan timestamp seluruh gelombang sesuai oracle, histori committed tidak berubah. Hash seluruh baris host, checks, events, notifications dan kedua antrean dari database (SHA-256/urutan kanonis) sebelum/sesudah fault dan replay, tidak sekadar jumlah. Buktikan SHA executable proses hidup sebelum/sesudah serta ukuran database, catat latensi p95 tiap profil tanpa perubahan ambang kapasitas. Sintaks, stub HTTP batas host 9999 dan mock digest/oracle 5.000/10.000 lulus lokal. Integrasi menunggu Actions. Simulasi kegagalan SQL bukan disk penuh fisik, spool 10.000 agen, endurance v9, VM/operator ataupun paritas.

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


## Kebijakan IPv4 Pull dinamis · 29 Desember 2026

Kandidat 0.3.0: `HWMON_AGENT_PULL_LAB` menerima `dynamic_cidrs` berupa daftar CIDR IPv4 kanonis RFC 1918 serta `dynamic_ports` berupa daftar port yang diizinkan. Jika CIDR kosong, hanya 127.0.0.1/32 dipakai. Jika port kosong, target dinamis tidak aktif. Maksimal 32 subnet dan 32 port. Pemetaan statis tetap memakai pembatasan loopback sebelumnya untuk mTLS. Target dinamis hanya dipilih bagi site yang cocok, host Pull aktif, dan tanpa konflik pemetaan statis. Otorisasi jaringan diperiksa saat penyimpanan, penjadwalan dan sebelum membuka socket. Registry mTLS wajib cocok dengan host, revisi, site, CA dan pin agen aktif; tidak ada fallback plaintext.

Bukti yang ditargetkan pada perubahan ini: unit policy, claim SQL sintetis untuk subnet/port/site yang tepat, dan API penerimaan target privat tanpa mengirim traffic ketika registrasi belum ada. Uji binary agen di loopback tetap dipertahankan. **Belum ada bukti transport mTLS melalui IPv4 non-loopback, belum ada verifikasi OMV, dan tidak mengklaim paritas atau endurance 24 jam.** Jangan deploy kandidat tanpa gerbang rilis.

[CI kebijakan subnet 901fc53](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52560320077): keenam workflow lulus, termasuk [registrasi binary cmkagent](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52560310517), [Rust push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52560310434), [OIDC](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52560320061), [Android](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52560320088) dan [Windows](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52560320380).

## Acceptance target IPv4 privat dengan agen terpin

Tambah acceptance binary cmkagent asli pada alias 192.168.250.10/32 di namespace Docker network-none, non-root, read-only dan tanpa capability. Alamat sumber tetap 127.0.0.1 karena receiver registrasi masih loopback-only. API menyimpan endpoint, aturan subnet menolak alamat di luar kebijakan dan registry mTLS wajib terdaftar; scheduler aktif tanpa PULL_TARGETS, discovery dan Accept All menggunakan alur yang sama dengan fixture loopback. Uji negatif pin, UUID, hostname, policy dan larangan transport statis non-loopback. CI belum diverifikasi untuk perubahan ini; bukan bukti akses jaringan fisik, sumber IPv4 LAN, remote enrollment, pemulihan OMV, atau endurance v9. Tidak ada akses produksi.

## Pull LAN: IPv4 privat dan enrolment sintetis · 30 Desember 2026

[CI 44cf6e7](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52570443216) lulus 6/6 workflow. [Log registrasi binary cmkagent asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52570433885/job/162660791523): 2/2 fixture loopback (23,48 detik), 1/1 fixture target privat (6,30 detik), sumber 127.0.0.1, target 192.168.250.10. Rust push, OIDC/TOTP, Android dan Windows juga lulus. Bukti hanya jaringan sintetis.

Perluas receiver opt-in HWMON_AGENT_RECEIVER_LAB dengan private_cidrs: default tetap loopback, bind privat IPv4 harus eksplisit dan berada dalam CIDR yang diizinkan, port nonzero, identitas TLS cocok dengan IP bind, peer di luar CIDR ditolak sebelum handshake. Tidak membuka wildcard, publik, atau fallback plaintext. Fixture Docker network-none memakai alias lokal 192.168.250.10 (agen), .20 (receiver/poller), .30 (peer ditolak), tanpa rute eksternal. Uji binary terpin meliputi registrasi, renewal, target dari API tanpa PULL_TARGETS, mTLS, discovery, Accept All dan sumber pull privat; push, ping eksternal dan update agen tetap OFF. YAML dan sintaks Bash diperiksa lokal; Rust/acceptance menunggu Actions. Belum membuktikan koneksi antarmesin, konfigurasi VM/OMV, paritas Ultimate, maupun endurance v9. Paket tetap 0.3.0.

[CI 47eaf64, 30 Desember 2026](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52580205487): empat dari enam workflow lulus; dua Rust and Compose gagal hanya pada pemeriksaan rustfmt `src/agent_receiver.rs`. [Registrasi binary asli](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52580198642/job/162694839064) lulus 2/2 fixture loopback (11,16 detik) dan 1/1 fixture IPv4 privat (5,55 detik). Rute namespace membuktikan sumber .20 saat pull ke .10, sumber .10 saat registrasi ke .20; peer .30 di luar allowlist ditolak. Registrasi, renewal, CA/pin, scheduler tanpa PULL_TARGETS, discovery dan Accept All lulus pada fixture tersebut. Seluruh job benchmark, fleet mTLS, scale audit dan native agent scale PR lulus; Android, Windows dan OIDC/TOTP juga lulus. Perbaikan berikut hanya format sesuai diff rustfmt, tanpa perubahan logika. Tunggu CI ulang sebelum fitur berikut. Bukti masih satu namespace sintetis, bukan LAN antarmesin, OMV, Ultimate atau endurance v9.

## Investigasi storage recovery 10.000 host · 30 Desember 2026

[CI 491434e](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52590735424) lulus 5/6 workflow; formatting/unit/API, registrasi binary asli, OIDC, Windows, Android serta seluruh job native scale dan mTLS fleet lulus. [Benchmark](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52590735424/job/162731258268) meluluskan SIGKILL 1.000/10.000 host dan transport recovery 10.000 host (10.032 permintaan, 30.000 sampel unik, 32 koneksi gagal, pemulihan 63,594 detik, SHA-256 server `3c4f2875c31a3ddda85c3aa34188ff742fbf51829c1f4f98d125121adddb1fcf`). Profil injeksi SQLSTATE 53100 gagal di batas 35 detik: `unaffected hosts incomplete`. Belum ada bukti penyebab: log worker temporer terhapus setelah exception.

Tambah diagnostik terbatasi sebelum teardown untuk timeout yang sama: jumlah sampel dan host tanpa last_seen, maksimal 16 host sintetis, histogram permintaan/respons, error fixture, counter worker, agregat status HTTP dan SQLSTATE serta contoh host gagal di luar 32 target. Raw log, token, dan kredensial tidak dicetak. Uji lokal AST Python dan fixture redaksi/diagnostik sintetis lulus. Tidak mengubah deadline 35 detik, lease 60 detik, trigger fault, jumlah host/target, oracle atau ambang penerimaan. CI ulang diperlukan untuk membuktikan pemulihan; diagnostik bukan perbaikan akar masalah. Tidak ada pengujian storage fisik, OMV, Ultimate, atau endurance v9.

## Profil Compose Pull sintetis · 30 Desember 2026

[CI a1873c4](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52602298122/job/162771020871) lulus 5/5 workflow. Uji ulang gangguan penyimpanan mencatat 9.968 host selesai dalam 30,84 detik, pemulihan total 60,148 detik, 10.000 laporan dan 30.000 sampel unik tanpa duplikasi. Penyebab timeout sebelumnya belum terbukti.

Tambahkan compose.pull-lab.yaml sebagai berkas tambahan opsional untuk compose.omv-lab.yaml di lab sementara. Profil dasar tetap terisolasi. Jaringan internal pull_lab memakai 192.168.250.0/24, receiver dan poller memakai 192.168.250.20, target agen sintetis dibatasi ke 192.168.250.0/28 port 6556, site lab. Scheduler embedded membaca target dari database. Tidak ada port baru yang dipublikasikan. Gunakan hanya jaringan lab yang tidak bertumpang tindih, tanpa akses eksternal.

LAB_SERVER_PKI menunjuk direktori khusus identitas server sintetis yang dipasang baca saja. Subdirektori ca, poller dan receiver harus dapat dibaca UID 10001, direktori 0700 dan berkas 0600. Sertifikat receiver harus sesuai IP .20. LAB_CA_PIN, LAB_POLLER_PIN dan LAB_RECEIVER_PIN berisi sidik jari SHA-256 heksadesimal huruf kecil. Jangan sertakan kunci agen. Uji tests/test-pull-lab-compose.py hanya memeriksa hasil docker compose config dengan nilai sintetis, termasuk penolakan variabel kosong. Belum membuktikan koneksi lintas kontainer, penerbitan PKI, akses LAN fisik, OMV atau endurance 24 jam.

## Uji receiver lintas kontainer · 30 Desember 2026

[CI 76624b3](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52612921307) lulus 5/5 workflow termasuk validasi konfigurasi Compose. Tambahkan uji PR dengan PKI sementara yang dibuat oleh Rust dan proyek Compose terpisah. Hanya database dan server yang dijalankan pada jaringan internal. Kontainer klien hanya menerima CA publik. Klien .10 harus memverifikasi TLS receiver .20 dan menerima HTTP 401 tanpa token, .30 harus ditolak sebelum HTTP, lalu .10 diuji kembali. Sintaks shell dan YAML lulus lokal. Eksekusi Docker/Rust menunggu Actions. Belum mencakup enrolment sukses atau Pull terjadwal lintas kontainer, LAN fisik, OMV maupun endurance v9.

## Pull terjadwal lintas kontainer · 30 Desember 2026

[CI 7010bf7](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52621833569) lulus 5/5 workflow termasuk pemeriksaan TLS receiver lintas kontainer. Perluas lab dengan binary Linux cmkagent terpin SHA-256, jaringan internal tanpa port agen yang dipublikasikan, Push dan pembaruan nonaktif. API membuat host Pull dan menerbitkan token sekali pakai. Uji memeriksa pin sebelum konfirmasi, menunggu Agent_Status dari scheduler tanpa poll manual, lalu melakukan rescan dan Accept All berdasarkan revisi, ID dan seen. Sintaks shell, Python dan TOML diperiksa lokal. Hasil Docker menunggu Actions. Belum membuktikan UI browser, jaringan fisik, OMV, paritas Ultimate atau endurance v9.

## Pull LAN — validasi Add Host

Pada 6a63a323d673f372a74e3e8a63573ec379ad6f6fc91d6043269b153230b95a20, lima workflow lulus. [Log agen Linux](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52632514520/job/162874202583) mencatat registrasi, Pull terjadwal, Rescan dan Accept All melalui API di jaringan Docker terisolasi. Pengujian ini belum mencakup LAN fisik, OMV atau endurance v9.

Formulir kini meminta IPv4 saat port diubah agar perubahan port tidak diabaikan. Uji dashboard mencakup alamat tidak valid, penolakan alamat di luar izin server dan koreksi tanpa kehilangan isian. Sintaks JavaScript diperiksa dengan Node. Hasil integrasi menunggu Actions.

## Pull LAN · 30 Desember 2026

Pada 1c77c0a, lima workflow lulus termasuk [Rust and Compose](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52641592075). Formulir kini memeriksa digit port sebelum konversi agar 1e3 tidak menjadi 1000. Delapan kasus lokal dengan input sintetis lulus di Node. Uji dashboard terbaru menunggu CI. LAN fisik dan endurance v9 tetap terbuka.

## Pull LAN v19 · 30 Desember 2026

Pada 226f54d4a736e2177d327a0bf0c3076af01dcba471fbdbe9e713758dac24a7b7, [percobaan awal](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52649458233/job/162930872791) mencatat 29.880 dari 29.904 sampel saat diagnosis walaupun 9.968 agen tanpa gangguan sudah merespons. [Uji ulang](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52649458233) lulus, kelima workflow hijau. Penyebab timeout belum terkonfirmasi.

Skrip lab kini menunda kueri hitung sampel sampai semua agen tanpa gangguan merespons. Batas 35 detik tetap berlaku untuk keseluruhan penantian. Uji lokal memastikan respons yang belum lengkap tidak memicu kueri dan jumlah sampel kurang maupun berlebih ditolak. Pengukuran skala menunggu CI. Endurance v9 tetap terbuka.

## Pemeriksaan target Pull sebelum uji lab · 30 Desember 2026

Pada 050621e, [CI](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52658959991) dan empat workflow lainnya lulus. Untuk proyek sintetis terpisah dengan variabel lab dan PKI yang sudah disiapkan, jalankan dari akar repositori. Alirkan JSON langsung ke skrip karena isinya dapat memuat rahasia.

```sh
docker compose -f compose.omv-lab.yaml -f compose.pull-lab.yaml config --format json | python3 scripts/check-pull-lab.py lab 192.168.250.10 6556
```

Kode keluar 0 berarti target cocok dengan konfigurasi yang diperiksa. Skrip tidak menghubungi agen, memeriksa sertifikat, atau mengubah jaringan. Sembilan kasus lokal memakai model sintetis. Uji hasil penggabungan Docker Compose menunggu Actions. Profil ini tetap khusus lab internal dan tidak membuka akses ke LAN fisik.

## Pull LAN · validasi seluruh daftar izin · 30 Desember 2026

Pada bff7e3e, [push](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52665824565) lulus dan [PR](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52665829062) masih berjalan saat pemeriksaan. Pemeriksa offline kini menolak CIDR di luar subnet privat lab dan port tidak valid sekalipun target yang diuji cocok. Pengujian lokal mencakup 256 alamat dan 13 kasus CLI pada model sintetis, tanpa koneksi ke agen. Validasi Docker Compose menunggu CI. Belum mencakup LAN fisik atau endurance v9.

## Pull LAN · subnet lab alternatif · 30 Desember 2026

Pada 3f76e61, kelima workflow lulus ([Actions](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52666693618)). Jika subnet bawaan bertabrakan dengan jaringan lain, buat satu profil untuk lab terisolasi. Gunakan CIDR privat yang tidak tumpang tindih. Receiver harus di luar rentang agen dan sertifikatnya harus cocok dengan IP baru. Port bawaan agen 6556.

```sh
overlay=$(mktemp --suffix=.yaml) || exit 1
python3 scripts/render-pull-lab.py 10.73.0.0/24 10.73.0.20 10.73.0.0/28 --port 6557 > "$overlay" &&
docker compose -f compose.omv-lab.yaml -f "$overlay" config --format json |
python3 scripts/check-pull-lab.py lab 10.73.0.10 6557
```

Gunakan hasil generator sebagai pengganti compose.pull-lab.yaml. Variabel PKI lab tetap diperlukan. Di Add Host pilih site lab, isi hostname agen sintetis, IPv4 dan port sesuai profil. Jaringan tetap internal tanpa publikasi port baru. Uji offline mencakup 768 alamat sintetis dan 21 kasus konfigurasi ditolak. Penggabungan Compose menunggu CI. Belum membuktikan koneksi LAN fisik, OMV atau endurance v9.

## Pull LAN · profil terbuat dan agen asli · 30 Desember 2026

Pada 1bd20f8, lima workflow lulus ([Actions](https://github.com/Dot-Dodik/HWMonitoring/pull/36/checks)). Skenario lintas kontainer kini memakai profil hasil generator dengan satu alamat 192.168.250.10/32 dan port 6557. Pemeriksa membaca hasil Compose sebelum server dimulai. Receiver harus menolak sumber .11 dan API harus menolak .11:6557 serta .10:6556 dengan HTTP 422 sebelum host yang sama disimpan pada .10:6557. Registrasi, Pull terjadwal, Rescan dan Accept All tetap wajib dengan Push mati.

Pemeriksaan lokal meliputi sintaks shell dan Python, konfigurasi TOML dan 512 kombinasi IP/port pada model sintetis. Eksekusi Docker dengan binary Linux terpin menunggu Actions. Profil dasar tetap memakai 6556. Belum membuktikan LAN fisik, OMV atau endurance v9.

## Pull LAN v20 · penggantian kontainer server · 30 Desember 2026

Pada f767454, lima workflow lulus. [Log pengujian](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52683133103/job/163041825087) mencatat penolakan IP tetangga dan port bawaan, registrasi agen Linux, Pull terjadwal pada port 6557, Rescan dan Accept All.

Uji lanjutan mengganti hanya kontainer server dengan image yang sama di proyek sintetis sementara. Database, PKI dan agen tetap dipertahankan. Uji memeriksa registrasi, mode Pull, alamat tersimpan, ID layanan aktif serta waktu Agent_Status yang lebih baru dari pembacaan pertama setelah server sehat. Tidak ada poll manual setelah penggantian. Pemeriksaan sintaks dan lima simulasi respons API lulus lokal. Eksekusi Docker menunggu Actions. Pengujian ini belum mencakup pemulihan dari cadangan, VM, OMV, LAN fisik atau endurance v9.

## Pull LAN · penyuntingan alamat · 30 Desember 2026

Pada c029ca8, kelima workflow lulus. [Log CI](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52690766580/job/163066750718) membuktikan registrasi dan layanan aktif bertahan serta Pull terjadwal kembali menghasilkan data setelah penggantian kontainer server di jaringan internal.

Edit Host mengisi IPv4 dan port dari target dinamis. Jika alamat tidak berubah, formulir tidak mengirim ulang alamat saat menyunting atribut lain. Pratinjau memperlihatkan alamat lama dan baru atau penghapusan saat pengguna memilih Push. Uji fungsi lokal dengan elemen simulasi lulus. Integrasi dashboard menunggu Actions. LAN fisik, OMV dan endurance v9 tetap terbuka.

## Pull LAN · PKI offline untuk lab terisolasi · 30 Desember 2026

Pada c91fafe, kelima workflow lulus. Perubahan berikut menyediakan perintah
`server provision-pull-lab-pki <direktori> <IPv4 receiver>` pada image server
0.3.0 (Unix). Site ditetapkan ke `lab`. Direktori harus absolut, kosong,
bukan symlink, dan berizin 0700; receiver harus IPv4 privat. Perintah tidak
membuka listener, menghubungi jaringan, atau menggunakan database. Jika
gagal, buang direktori lab yang baru dibuat dan jangan menggunakannya ulang.

Uji integrasi Compose mengganti fixture provisioning dengan perintah pada
image kandidat yang sama, tanpa jaringan dan dengan filesystem root
read-only. Pin CA, poller, dan receiver diperiksa sebelum pendaftaran agen
sintetis. Uji Rust menambahkan penolakan IP nonprivat/tidak valid, izin
direktori yang salah, serta penolakan penerbitan ulang ke direktori berisi
identitas. Sintaks shell lulus lokal; kompilasi, Clippy dan eksekusi
kontainer menunggu Actions. Ini bukan alat provisioning CA produksi dan
belum membuktikan Pull pada LAN fisik/OMV, paritas Ultimate atau endurance v9.

## Pull LAN · perubahan target dengan identitas yang sama · 30 Desember 2026

HEAD 5232c79 lulus 6/6 workflow. [Log CI](https://github.com/Dot-Dodik/HWMonitoring/actions/runs/52708760231/job/163125520996) membuktikan provisioning PKI offline dari image kandidat, penolakan sumber di luar allowlist, enrollment binary Linux terpin, scheduler, Rescan dan Accept All serta data setelah penggantian server.

Sebelumnya penyuntingan alamat/alias selalu menaikkan revisi host tetapi registrasi agent tetap pada revisi lama sehingga menjadi stale. Untuk penyuntingan langsung Admin pada host dinamis Pull yang tetap enabled, simpan konfigurasi dan majukan revisi identitas yang masih berlaku dalam satu transaksi dengan lock host. Site, hostname, UUID, pin leaf/CA dan keputusan discovery tidak berubah. Alamat baru tetap melalui validasi CIDR/port dan konflik revisi; token pending, identitas stale atau revoked tidak boleh memperoleh revisi baru. Transisi status atau mode tidak mendapat pengecualian ini. Push tetap pilihan eksplisit.

Fixture Compose memakai jaringan internal privat dengan range agen yang mengizinkan .10 dan .11 pada port 6557; .12 dan port lain ditolak. Uji penyuntingan alias, konflik 409, alamat terlarang 422, pindah IP aktual kontainer agen terpin tanpa registrasi ulang, Poll terjadwal pada alamat baru, penggantian server dan pemulihan, token lama tidak pending, revocation tetap memblokir Pull dan pilihan Push eksplisit membersihkan endpoint. Pemeriksaan lokal AST Python, sintaks shell, struktur parameter/guard SQL serta oracle timestamp/identitas lulus; eksekusi Rust/PostgreSQL/Docker menunggu CI. Paket tetap 0.3.0; ini bukan bukti LAN fisik, VM/OMV, paritas Ultimate atau endurance v9.
