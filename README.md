# 🎓 PENS Auto Presensi (versi aman)

Bot otomatis/manual untuk presensi di portal **ETHOL PENS** dengan kontrol melalui Telegram. Versi ini ditulis ulang dari repo `nfalaja/auto-presensi-pens` dengan kredensial di luar repositori, state yang tahan banting, dan percobaan ulang yang bisa diprediksi.

> Tool pribadi untuk akun ETHOL Anda. Penggunaan tetap tunduk pada ketentuan PENS/ETHOL dan aturan akademik Anda — lihat [Keterbatasan](#keterbatasan--risiko).

## ✨ Yang berubah dari versi lama

| Masalah di versi lama | Perbaikan di sini |
|---|---|
| Password akun PENS dan token bot tersimpan di `config.py` (dan di git history) | Tidak ada nilai default sensitif. Kredensial wajib dari env/.env/secret; kalau kosong, aplikasi berhenti (exit 2) |
| Sesi "sudah diproses" ditulis sebelum eksekusi dan tidak pernah dihapus → satu gagal = tidak ada retry | Mekanisme *claim* + `release` untuk error sementara, maksimal percobaan, dan status final (`done`, `gave_up`, `ignored`) |
| State disimpan dari `set` dengan `list(...)[-200:]`, bisa membuang entri acak dan rusak kalau ditulis di tengah | Penulisan atomik (temp + `os.replace`), kunci tetap, retensi harian, file rusak di-archive dan dimulai bersih dengan peringatan |
| `is_active_hours` docstring 07:45–17:15 tapi code 07:00–17:59 | Batas waktu dengan detik (`07:45:00`–`17:15:00`), mendukung window melewati midnight, pilihan weekend |
| `/status` selalu bilang "Online & Aktif 24/7 🟢" tanpa cek apa pun | Status dari data nyata: terakhir diperiksa, pencapaian terakhir, error terakhir, jumlah gagal auth |
| Offset `getUpdates` tidak disimpan → restart bisa memproses callback lama | Offset tersimpan di state |
| `int(url)` di luar `try` → ValueError saat format URL berubah | Daftar mata kuliah divalidasi saat start (ID unik, format URL, JSON valid) dengan pesan jelas |
| `if "sudah" in pesan` dianggap sukses | Hanya pola "sudah melakukan presensi"/`already` yang dianggap sudah; respons lain dianggap gagal dan ditampilkan |
| `selenium`, `webdriver-manager`, path Opera GX tidak dipakai | Dihapus; dependency hanya `requests` |
| HTML judul kuliah disuntikkan tanpa escape, callback tidak dicek chat-nya | HTML di-escape, callback dibatasi ke chat yang dikonfigurasi, sesi divalidasi ulang saat tombol ditekan |
| No test | 47 test unit (logika, state, klien API, orkestrasi) |

## 🚀 Cara kerja

1. **Login** CAS PENS lewat HTTP (`login.pens.ac.id`), ambil `lt`/`execution`/`_eventId`, lalu verifikasi cookie `token` dan nomor mahasiswa. Sesi dipakai sampai ±10 menit, lalu login ulang.
2. **Setiap 30 detik** (bisa diubah), untuk setiap kuliah di `courses.json`, cek `/api/presensi/aktif-kuliah`.
3. Kalau ada sesi terbuka:
   - **Auto**: kirim presensi ke `/api/presensi/mahasiswa` dan kirim hasil ke Telegram.
   - **Manual**: kirim pesan dengan tombol ✅/❌. Tombol membuka ulang sesi, memverifikasi itu masih aktif, lalu mengirim presensi dan mengedit pesan aslinya.
4. **Mode** disimpan di `mode.json` (auto/manual) dan di-commit balik oleh workflow GitHub Actions supaya berlaku di run berikutnya.
5. **State** (`data/state.json`) memakai kunci `kuliah_id:session_key`, jumlah percobaan, waktu terakhir, dan status. Entry dibersihkan setelah 7 hari.

## 📋 Persyaratan

- Python 3.10+ (diuji dengan 3.14)
- `requests` (lihat `requirements.txt`)
- Bot Telegram dan chat ID milik Anda

## 💻 Instalasi lokal

```bash
cd pens-auto-presensi
python -m venv .venv

# Windows:
.venv\Scripts\activate
# Linux/macOS:
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env      # Windows: copy .env.example .env
```

Isi `.env`:

```dotenv
PENS_USERNAME=you@student.pens.ac.id
PENS_PASSWORD=...
TELEGRAM_TOKEN=123456789:...
TELEGRAM_CHAT_ID=123456789
```

`.env` sudah di-ignore Git. Jangan pernah menaruh kredensial langsung di kode.

Cek chat ID: kirim pesan ke bot, lalu buka
`https://api.telegram.org/bot<TOKEN>/getUpdates` dan lihat `message.chat.id`
(atau forward pesan ke @userinfobot).

Uji daftar mata kuliah dan jalankan test:

```bash
python -m unittest discover -s tests -v
```

Coba tanpa aksi nyata (masih login untuk mengecek sesi, tapi tidak mengirim presensi dan tidak mengirim Telegram):

```bash
python main.py --once --dry-run
```

Jalankan:

```bash
python main.py
```

Opsi: `--once` (satu siklus lalu keluar), `--dry-run`, `--duration MENIT`.

## 🤖 Setup Telegram

1. Di Telegram, kirim `/start` ke BotFather, buat bot dengan `/newbot`, salin token.
2. Kirim pesan apa pun ke bot baru Anda (bot tidak bisa mengirim ke chat yang pernah diublikasi).
3. Ambil chat ID seperti di atas.
4. Simpan keduanya di `.env` (lokal) atau secret GitHub (Actions).

## 🚂 GitHub Actions (opsional, 24/7-cuma-cuma)

1. Push repo ini ke GitHub (disarankan **private**).
2. Settings → Secrets and variables → Actions → New repository secret:
   `PENS_USERNAME`, `PENS_PASSWORD`, `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`.
   Dengan CLI: `gh secret set PENS_USERNAME` ( akan meminta nilai tanpa menampilkannya), lalu ulangi untuk yang lain.
3. Actions → presensi-pens → **Run workflow**. Aktifkan schedule bila diminta.
4. Workflow menjalankan engine ±340 menit tiap 6 jam dan meng-commit `mode.json` bila berubah.

Catatan jujur tentang GitHub Actions:

- Cron **best-effort**: bisa telat 10–30+ menit, apalagi di awal jam. Untuk jendela presensi yang ketat, ini risiko nyata.
- Scheduled workflow bisa dinonaktifkan otomatis setelah ±60 hari tanpa aktivitas repo; commit otomatis pakai `GITHUB_TOKEN` tidak selalu dihitung sebagai aktivitas. Cek tab Actions secara berkala.
- Job maksimal 6 jam; dipakai 340 menit + waktu commit.
- Kalau repo punya branch protection, push commit `mode.json` bisa gagal; atur mode di mesin lokal atau cabut protection untuk branch tersebut.
- Untuk 24/7 yang benar-benar andal: pakai VM kecil (VPS) dengan `systemd`/supervisor atau container restart policy. Kode yang sama jalan di Linux; `.env` bisa dijadikan environment service.

## ⚙️ Konfigurasi (opsional)

Semua bisa diisi di `.env`/env/secret:

| Variabel | Default |
|---|---|
| `ETHOL_BASE_URL` | `https://ethol.pens.ac.id` |
| `PENS_COURSES_FILE` | `courses.json` |
| `PENS_DATA_DIR` | `data` |
| `PENS_WINDOW_START` / `PENS_WINDOW_END` | `07:45:00` / `17:15:00` |
| `PENS_WEEKDAYS_ONLY` | `1` (0 = setiap hari) |
| `PENS_POLL_INTERVAL` | `30` |
| `PENS_MAX_ATTEMPTS` | `3` |
| `PENS_RETRY_DELAY` | `90` detik |
| `PENS_RETENTION_DAYS` | `7` |

`data/` berisi `state.json`, `status.json`, `presensi.log`, `main.lock` — semuanya di-ignore Git. Jangan di-commit.

## 🧪 Test

```bash
python -m unittest discover -s tests -v
```

Test mencakup batas waktu/akhir minggu/window midnight, validasi daftar mata kuliah, klaim/retry/attempt maksimal, roundtrip state dan file rusak, login CAS, parsing respons sukses/sudah/ditolak, relogin sekali pada 401, alur auto/manual, tombol callback, dan dry-run.

## 🔐 Keamanan

- Tidak ada token/password di kode, README, atau Git. `.env` dan `data/` di-ignore.
- Log tidak memuat password, token, atau payload presensi; pesan error dibatasi dan di-escape.
- Telegram hanya menerima chat ID yang dikonfigurasi; tombol `absen_<id>`/ `ignore_<id>` divalidasi terhadap daftar kuliah dan sesi yang masih aktif.
- Kalau Anda pernah memakai repo lama yang punya kredensial tertanam: anggap kredensial itu bocor. Revoke token bot (BotFather `/revoke`), ganti password akun PENS, dan periksa aktivitas akun. Menghapus file di repo lama tidak cukup karena masih di git history/fork; hapus atau privatkan repo tersebut bila milik Anda.
- Repo baru dibuat private. Kalau ingin publik, pastikan `.env`, `data/`, dan file state tidak pernah ter-commit.

## 🧩 Keterbatasan & risiko

- Klien memakai **endpoint internal ETHOL** (`/api/presensi/aktif-kuliah`, `/api/presensi/mahasiswa`, `/api/kuliah/by-kuliah-js`). Endpoint tidak resmi dan bisa berubah/berlaku sulit tanpa kabar; bot akan gagal dengan jelas, tapi tidak akan memakai cara lain.
- Login CAS bisa berubah (captcha, 2FA, perbedaan halaman login). Kode akan melaporkan `AuthError`, bukan mengulang tanpa batas.
- GitHub Actions tidak menjamin waktu jalannya (lihat di atas). Untuk presensi yang tidak boleh terlewat, VM lokal/remote lebih baik.
- Presensi adalah pernyataan kehadiran. Mengotomatiskan presensi bisa melanggar ketentuan PENS/ETHOL, aturan akademik, dan/atau ToS, dan pola akses otomatis berulang bisa dideteksi. Risiko ini bukan bug yang bisa "di-fix"; tanggung jawabnya di pengguna.
- Bot hanya memakai akun yang dikonfigurasi; tidak ada akses ke akun lain.

## 🛠️ Troubleshooting

- **`Konfigurasi salah: ...`** — variabel env/secret belum diisi. Isi `.env` atau secret GitHub.
- **`login CAS tidak menghasilkan cookie token`** — password salah/berubah, akun terkunci, atau format halaman CAS berubah. Cek `data/presensi.log`.
- **`respons tanpa field 'sukses'`** — format respons ETHOL berubah. Kirim baris log (tanpa data sensitif) untuk diperiksa.
- **`telegram` 409 Conflict** — ada poller lain pada token yang sama (misalnya dua mesin). Hapus proses/lock yang tidak perlu.
- **Mode kembali auto setelah run Actions** — langkah "Save mode" gagal (branch protection/izin push). Cek log workflow.
- **Tidak ada yang terjadi di jendela jam** — cek zona waktu mesin (bot memakai WIB +07:00 tetap), `PENS_WINDOW_START/END`, dan `/status` (terakhir diperiksa/sesi terbuka).
- **Presensi tetap gagal** — periksa apakah dosen sudah membuka sesi, apakah mata kuliah ID benar, dan apakah akun sudah punya kehadiran. Pesan penolakan dari ETHOL ditampilkan di Telegram.

## 📁 Struktur

```
main.py                         CLI, logging, lock proses tunggal
auto_presensi/
  app.py                        loop siklus, Telegram callback, status
  config.py                     validasi env/.env, tanpa default sensitif
  ethol.py                      login CAS, cek sesi, kirim presensi
  logic.py                      jadwal WIB, validasi daftar mata kuliah
  store.py                      state atomik, claim/release, retensi
  telegram.py                   wrapper API Telegram dengan retry
courses.json                    daftar mata kuliah (edit sesuai jadwal Anda)
mode.json                       mode aktif (auto/manual), di-commit workflow
tests/                          47 unit test
.github/workflows/presensi.yml  engine 6 jam + simpan mode
```