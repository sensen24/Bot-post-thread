# Threads AutoPost — Panduan Pemula

Sistem ini berisi 3 bagian dalam 1 program:
1. **10 pekerja otomatis** — 4 pekerja AI (Gemini & Groq: penyaring berita, penulis caption, pencocok produk, penulis komentar),
   📋 Laporan untuk Claude (manual, tempel ke aplikasi Claude), dan 5 pekerja sistem (pemosting, pencari berita,
   penjaga akun, satpam error, pengurus harian).
2. **Bot Telegram** — kontrol & notifikasi dari HP.
3. **Dashboard web / aplikasi HP** — tambah akun, atur jadwal, kelola link affiliate.

Tidak butuh library tambahan (cukup Python 3). Tanpa API key AI pun bot tetap jalan (mode biasa).

---

## Langkah 1 — Buat App Threads di Meta Developer
1. Buka https://developers.facebook.com → **My Apps** → **Create App**.
2. Pilih use case **"Access the Threads API"**.
3. Di menu **Use cases → Customize**, aktifkan izin:
   `threads_basic`, `threads_content_publish`, `threads_manage_replies`, `threads_keyword_search` (untuk 🔥 ikut tren).
4. Menu **App roles → Roles → Add People → Threads Tester**: masukkan username Threads tiap akun kamu (maks. 10 akun ini).
5. Login ke tiap akun Threads → **Pengaturan → Akun → Situs web & izin → Undangan** → terima undangan tester.
6. Kembali ke dashboard app → **Use cases → Settings → User Token Generator** → klik **Generate Access Token** untuk tiap akun. Salin token-nya (diawali `THAA...`).

> Token berlaku 60 hari. Bot akan memperpanjang otomatis tiap 7 hari.

## Langkah 2 — Buat bot Telegram
1. Chat **@BotFather** → `/newbot` → salin token-nya.

## Langkah 3 — Upload ke Railway
1. Upload folder ini ke GitHub (repo private), lalu di Railway: **New Project → Deploy from GitHub**.
2. Tab **Variables**, isi:
   | Nama | Isi |
   |---|---|
   | `ADMIN_PASSWORD` | password dashboard (buat yang kuat) |
   | `SECRET_KEY` | teks acak panjang |
   | `TELEGRAM_TOKEN` | token dari BotFather |
   | `TELEGRAM_ADMIN_ID` | ID Telegram kamu (lihat langkah 4) |
   | `GEMINI_API_KEY` | API key gratis dari aistudio.google.com (pekerja AI) |
   | `GROQ_API_KEY` | API key gratis dari console.groq.com (pekerja AI) |
   | `PORT` | `8080` |
3. Klik kanan service → **Attach Volume** → mount path: `/data` (supaya data tidak hilang saat restart).
4. Tab **Settings → Networking → Generate Domain** → itu alamat dashboard kamu.

## Langkah 4 — Dapatkan ID Telegram
Kirim `/start` ke bot kamu. Bot membalas "ID Telegram kamu: 123456". Masukkan angka itu ke `TELEGRAM_ADMIN_ID`, lalu Railway restart otomatis.

## Langkah 5 — Pakai
1. Buka domain Railway → login → **+ Tambah akun Threads** → tempel token → isi topik (misal `gadget terbaru`) → Simpan.
2. Tab **Affiliate** → tambahkan link produk (bisa untuk semua akun atau 1 akun).
3. Tekan **🚀 Posting sekarang** untuk tes.

### Pasang sebagai aplikasi di HP
- **Android (Chrome):** buka dashboard → menu ⋮ → **Install app / Tambahkan ke layar utama**.
- **iPhone (Safari):** tombol Share → **Add to Home Screen**.

## Perintah Telegram
`/status` `/post ID` `/on ID` `/off ID` `/pause` `/resume` `/berita ID` `/link ID|all Nama | https://...` `/links` `/hapuslink ID` `/log`

## Tips supaya akun aman
- Bedakan topik tiap akun & jangan terlalu sering (mulai tiap 120–180 menit).
- Bot otomatis tidak memposting berita yang sama di 2 akun.
- Komentar affiliate diberi tag `#affiliate` — jangan dihapus (wajib keterbukaan).
- Batas default 24 posting/akun/hari (ubah lewat variabel `MAX_POST_PER_HARI`).

## Coba di komputer sendiri
```
python main.py
```
Lalu buka http://localhost:8080 (password default: `ganti-password-ini`).

## 🔥 Ikut Tren Viral
Pekerja **Pemburu Tren** (tiap 15 menit) mencari posting Threads paling populer (TOP) sesuai topik akun yang umurnya
di bawah 6 jam, lalu **mengutip (quote)** posting itu dengan komentar buatan AI + link affiliate di komentar.
Isi posting orang lain tidak disalin.

- Butuh izin `threads_keyword_search`. Sebelum disetujui lewat **App Review** Meta, pencarian hanya menemukan posting akunmu sendiri.
- Batas default: 4 tren/akun/hari, jeda 90 menit. Ubah lewat variabel `TREN_PER_HARI`, `TREN_JEDA_MENIT`, `TREN_UMUR_JAM`.
- Nyalakan/matikan per akun di dashboard (tombol 🔥 Ikut tren viral).
