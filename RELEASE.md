# HWMonitoring 2.0 release candidate

Versi sumber saat ini adalah `2.0.0-rc.1`. Kandidat ini mempertahankan
format agen JSON v1 dan v2, nama volume Compose, skema migrasi revisi 13,
serta paket Linux, Windows dan Android dari seri 1.x.

## Gerbang rilis

- Semua unit test, Clippy, Compose, dashboard, failover, paket agen, SNMP,
  LDAP, webhook, upgrade sintetis dan benchmark 10.000 host harus lulus.
- `scripts/test-upgrade.py` harus berhasil dua kali untuk basis v1.0.0 dan
  v1.8.0 tanpa kehilangan histori, ACK, aturan atau alias host.
- `scripts/release-check.py 2.0.0-rc.1` harus memastikan seluruh identitas
  versi sama, container tetap berjalan sebagai UID 10001 dan repositori
  tidak melacak materi kunci atau signing.
- Uji ketahanan harus berlangsung tanpa putus selama sedikitnya 86.400 detik,
  menerima 7.200.000 laporan dari 10.000 host, lalu lulus melalui
  `scripts/verify-endurance.py`.
- APK kandidat tetap tanpa tanda tangan. Penandatanganan dan validasi perangkat
  fisik dilakukan di luar repositori dengan kunci yang tidak dibagikan.

## Promosi ke 2.0.0

Setelah semua gerbang lulus, ubah versi `2.0.0-rc.1` menjadi `2.0.0` pada
Cargo, Android, Compose dan dokumentasi. Jalankan seluruh Actions dari commit
final. Jangan mempromosikan hasil smoke 12 detik sebagai bukti 24 jam.

## Batasan yang masih berlaku

Klaster PostgreSQL eksternal tetap membutuhkan pengelola untuk fencing,
promosi primary dan pemulihan replika. APK Android hanya mengantre selama
aktivitas hidup. TLS publik, penyimpanan rahasia, signing paket dan pengujian
perangkat fisik tetap menjadi tanggung jawab lingkungan penerapan.
