"""Pengaturan diambil dari Environment Variables (di Railway: tab Variables)."""
import os

# Password untuk masuk ke dashboard web
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "ganti-password-ini")

# Kunci rahasia untuk cookie login (isi bebas, panjang & acak)
SECRET_KEY = os.environ.get("SECRET_KEY", ADMIN_PASSWORD + "-secret")

# Token bot Telegram dari @BotFather
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")

# ID Telegram kamu (boleh lebih dari satu, pisahkan koma). Cek lewat /start di bot.
TELEGRAM_ADMIN_IDS = [
    x.strip() for x in os.environ.get("TELEGRAM_ADMIN_ID", "").split(",") if x.strip()
]

# Lokasi database. Di Railway pasang Volume ke /data supaya data tidak hilang.
DB_PATH = os.environ.get("DB_PATH", "/data/bot.db" if os.path.isdir("/data") else "bot.db")

# Port web (Railway mengisi otomatis)
PORT = int(os.environ.get("PORT", "8080"))

# Zona waktu WIB (UTC+7) untuk jam aktif posting
TZ_OFFSET_HOURS = 7

# Batas aman: maksimal posting per akun per hari
MAX_POST_PER_HARI = int(os.environ.get("MAX_POST_PER_HARI", "24"))

# Website jualan (dicek oleh laporan Claude)
WEBSITE_URL = os.environ.get("WEBSITE_URL", "https://sheanbot.com/autopost-bot/")

# Pemburu Tren: maksimal quote-post tren per akun per hari, dan jeda minimal antar tren (menit)
TREN_PER_HARI = int(os.environ.get("TREN_PER_HARI", "4"))
TREN_JEDA_MENIT = int(os.environ.get("TREN_JEDA_MENIT", "90"))
TREN_UMUR_JAM = int(os.environ.get("TREN_UMUR_JAM", "6"))  # hanya posting viral yang umurnya < 6 jam

# Alamat dashboard (dipakai tombol "📱 Buka Dashboard" di Telegram). Railway mengisi RAILWAY_PUBLIC_DOMAIN otomatis.
_dom = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "")
DASHBOARD_URL = os.environ.get("DASHBOARD_URL", f"https://{_dom}" if _dom else "")

# Tombol "🔗 Hubungkan Threads" (dari Meta Developer → Kasus penggunaan → Sesuaikan → Pengaturan)
THREADS_APP_ID = os.environ.get("THREADS_APP_ID", "").strip()
THREADS_APP_SECRET = os.environ.get("THREADS_APP_SECRET", "").strip()
