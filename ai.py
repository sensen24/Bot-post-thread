"""Pekerja AI.

Otomatis (dipanggil setiap posting) — Gemini & Groq saling jadi cadangan:
  🛡️ Penyaring Berita  -> Groq    (cadangan: Gemini)
  ✍️ Penulis Caption   -> Gemini  (cadangan: Groq)
  🎯 Pencocok Produk   -> Gemini  (cadangan: Groq)
  💬 Penulis Komentar  -> Groq    (cadangan: Gemini)

Manual (tombol, tanpa API, gratis):
  📋 Laporan untuk Claude -> menyusun laporan kondisi bot untuk kamu tempel sendiri ke aplikasi Claude
Status AI dipantau oleh pekerja 🤖 Pemeriksa AI (workers.py).

Kalau semua AI otomatis tidak tersedia, bot tetap jalan dengan cara biasa (tanpa AI).
API key diisi di Railway -> Variables. Nama model bisa diganti lewat variabel MODEL_...
"""
import json
import os
import random
import re
import time
import urllib.error
import urllib.request

import db
import settings

PROVIDERS = {
    "gemini": {"nama": "Gemini", "key": "GEMINI_API_KEY", "model": os.environ.get("MODEL_GEMINI", "gemini-3.5-flash-lite")},
    "groq":   {"nama": "Groq",   "key": "GROQ_API_KEY",   "model": os.environ.get("MODEL_GROQ", "openai/gpt-oss-120b")},
}

# tugas -> urutan AI (pertama = utama, sisanya cadangan)
TUGAS = {
    "penyaring": ["groq", "gemini"],
    "caption":   ["gemini", "groq"],
    "pencocok":  ["gemini", "groq"],
    "komentar":  ["groq", "gemini"],
    "tren":      ["gemini", "groq"],
    "cerita":    ["gemini", "groq"],
}


class AIError(Exception):
    pass


def _key(p):
    return os.environ.get(PROVIDERS[p]["key"], "").strip()


def available(p):
    return bool(_key(p))


def chain(task):
    return [p for p in TUGAS[task] if available(p)]


def chain_text(task):
    """Teks untuk tampilan: AI utama + cadangan yang aktif."""
    names = [PROVIDERS[p]["nama"] for p in TUGAS[task]]
    act = chain(task)
    if not act:
        return f"AI: {names[0]} · ⚠️ belum ada API key (mode biasa)"
    main = PROVIDERS[act[0]]["nama"]
    note = "" if act[0] == TUGAS[task][0] else f" (pengganti {names[0]})"
    return f"AI: {main}{note}"


# ---------- panggilan ke tiap AI ----------
def _post(url, headers, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "Mozilla/5.0 (AutoPostBot)", **headers})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise AIError(f"HTTP {e.code}: {e.read().decode(errors='ignore')[:200]}") from None
    except urllib.error.URLError as e:
        raise AIError(f"koneksi gagal: {e.reason}") from None


def _call(p, system, user, max_tokens):
    key, model = _key(p), PROVIDERS[p]["model"]
    if p == "gemini":
        d = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                  {"x-goog-api-key": key},
                  {"system_instruction": {"parts": [{"text": system}]},
                   "contents": [{"role": "user", "parts": [{"text": user}]}],
                   "generationConfig": {"maxOutputTokens": max(1024, max_tokens * 4)}})
        parts = (d.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
        return "".join(x.get("text", "") for x in parts if not x.get("thought"))
    if p == "claude":
        d = _post("https://api.anthropic.com/v1/messages",
                  {"x-api-key": key, "anthropic-version": "2023-06-01"},
                  {"model": model, "max_tokens": max_tokens, "system": system,
                   "messages": [{"role": "user", "content": user}]})
        return "".join(x.get("text", "") for x in d.get("content", []) if x.get("type") == "text")
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if p == "groq":
        d = _post("https://api.groq.com/openai/v1/chat/completions", {"Authorization": f"Bearer {key}"},
                  {"model": model, "messages": msgs, "max_tokens": max(1024, max_tokens * 4), "reasoning_effort": "low"})
    else:  # openai
        body = {"model": model, "messages": msgs, "max_completion_tokens": max_tokens * 8, "reasoning_effort": "low"}
        try:
            d = _post("https://api.openai.com/v1/chat/completions", {"Authorization": f"Bearer {key}"}, body)
        except AIError as e:
            if "reasoning" not in str(e):
                raise
            body.pop("reasoning_effort")
            d = _post("https://api.openai.com/v1/chat/completions", {"Authorization": f"Bearer {key}"}, body)
    return ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""


def _record(task, ok, msg):
    db.set_setting("w_ai_" + task, json.dumps({"last": int(time.time()), "ok": ok, "msg": msg[:300]}))


SAKLAR = {"penyaring": "ai_penyaring", "caption": "ai_caption", "tren": "ai_caption",
          "pencocok": "ai_pencocok", "komentar": "ai_komentar"}


def ask(task, system, user, max_tokens=300):
    """Tanya AI untuk tugas ini. Return (jawaban, nama_ai) atau (None, None) kalau semua gagal / dimatikan."""
    if task in SAKLAR and not settings.get(SAKLAR[task]):
        return None, None  # dimatikan dari web panel -> mode biasa
    errors = []
    for p in chain(task):
        try:
            text = _call(p, system, user, max_tokens).strip()
            if text:
                _record(task, True, f"{PROVIDERS[p]['nama']}: {text[:120]}")
                return text, PROVIDERS[p]["nama"]
            errors.append(f"{PROVIDERS[p]['nama']}: jawaban kosong")
        except Exception as e:
            errors.append(f"{PROVIDERS[p]['nama']}: {e}")
    if errors:
        _record(task, False, " | ".join(errors))
    return None, None


# =====================================================================
#   TUGAS AI
# =====================================================================
SEDIH = re.compile(r"\b(tewas|meninggal|wafat|duka|korban|kecelakaan|bencana|gempa|banjir|longsor|kebakaran|"
                   r"pembunuhan|bunuh|tragedi|jenazah|teror|perang|pemerkosaan|kekerasan)\b", re.I)


def aman(item):
    """🛡️ Penyaring: True kalau berita aman dipakai untuk promosi affiliate."""
    if SEDIH.search(item["title"]):  # saring cepat tanpa AI
        return False
    ans, _ = ask("penyaring",
                 "Kamu penyaring konten untuk akun Threads yang memasang link produk affiliate di komentar. "
                 "Jawab HANYA satu kata: AMAN atau LEWATI. LEWATI jika berita tentang kematian, bencana, kecelakaan, "
                 "kriminal, kekerasan, isu SARA, politik yang memecah belah, atau hal sedih yang tidak pantas dipakai jualan.",
                 f"Judul berita: {item['title']}", max_tokens=10)
    return not (ans and "LEWAT" in ans.upper())


def caption(item, topik=""):
    """✍️ Penulis caption. Return teks caption atau None."""
    ans, _ = ask("caption",
                 "Kamu penulis konten Threads berbahasa Indonesia yang santai dan menarik. Tulis caption singkat "
                 "(maksimal 280 karakter) dari judul berita yang diberikan: 1-2 kalimat yang merangkum inti berita, "
                 "lalu satu pertanyaan pendek untuk mengajak diskusi. Boleh 1-2 emoji. Jangan menambah fakta yang "
                 "tidak ada di judul, jangan pakai hashtag, jangan tulis link. Balas hanya dengan captionnya.",
                 f"Topik akun: {topik or 'berita umum'}\nJudul berita: {item['title']}\nSumber: {item['source']}",
                 max_tokens=200)
    if not ans:
        return None
    ans = ans.strip().strip('"').strip()
    return ans[:300] if len(ans) > 20 else None


def pilih_link(item, links):
    """🎯 Pencocok produk. Return satu link dari daftar (atau None = pakai cara biasa)."""
    if len(links) <= 1:
        return links[0] if links else None
    daftar = "\n".join(f"{i + 1}. {l['nama']}" for i, l in enumerate(links[:30]))
    ans, _ = ask("pencocok",
                 "Kamu membantu memilih produk affiliate yang paling nyambung dengan sebuah berita, supaya "
                 "promosinya terasa relevan. Balas HANYA dengan nomor produk.",
                 f"Judul berita: {item['title']}\n\nDaftar produk:\n{daftar}", max_tokens=10)
    m = re.search(r"\d+", ans or "")
    if m and 1 <= int(m.group()) <= len(links[:30]):
        return links[int(m.group()) - 1]
    return None


TEMPLATE_KOMENTAR = [
    "🛒 Rekomendasi hari ini: {nama}",
    "💡 Lagi cari {nama}? Cek di sini",
    "🔥 Yang lagi banyak dicari: {nama}",
    "✨ Produk pilihan: {nama}",
]


def komentar(item, link):
    """💬 Penulis komentar affiliate. Selalu return teks lengkap (AI atau template)."""
    ans, _ = ask("komentar",
                 "Kamu menulis komentar promosi singkat berbahasa Indonesia untuk dipasang di bawah posting berita "
                 "di Threads. Maksimal 150 karakter, ramah, tidak lebay, boleh 1 emoji, kaitkan sedikit dengan "
                 "berita jika masuk akal. Jangan tulis link dan jangan pakai hashtag. Balas hanya dengan komentarnya.",
                 f"Judul berita: {item['title']}\nNama produk: {link['nama']}", max_tokens=120)
    teks = ans.strip().strip('"')[:200] if ans and len(ans.strip()) > 10 else random.choice(TEMPLATE_KOMENTAR).format(nama=link["nama"])
    return f"{teks}\n👉 {link['url']}\n\n#affiliate"


def komentar_tren(teks_viral, topik=""):
    """🔥 Tulis komentar sendiri untuk mengutip posting yang sedang viral (bukan menyalin)."""
    ans, _ = ask("tren",
                 "Kamu pengelola akun Threads berbahasa Indonesia. Ada posting orang lain yang sedang ramai. Tulis "
                 "komentar/opini SINGKAT milikmu sendiri (maksimal 220 karakter) untuk mengutip posting itu: tanggapi, "
                 "tambahkan sudut pandang, atau ajak diskusi. JANGAN menyalin kalimat dari posting aslinya, jangan menyerang "
                 "penulisnya, jangan pakai hashtag, jangan tulis link. Boleh 1 emoji. Balas hanya dengan komentarnya.",
                 f"Topik akun: {topik or 'umum'}\nPosting yang sedang ramai:\n{teks_viral[:600]}", max_tokens=160)
    if ans and len(ans.strip()) > 15:
        return ans.strip().strip('"')[:300]
    return None


TEMA_CERITA = {
    "romansa": ["chat dari mantan yang tiba-tiba muncul jam 1 malam", "gebetan di kantor yang selalu nitip kopi",
                "ketemu teman SMA di KRL dan ternyata dulu dia naksir", "pacar lupa matiin share location",
                "salah kirim voice note ke orang yang ditaksir", "tetangga kos yang selalu nyalain lagu galau",
                "kenalan dari aplikasi, pas ketemu ternyata satu kantor", "dijodohin tante di acara nikahan sepupu"],
    "hobi": ["mancing seharian cuma dapat sendal", "pertama kali touring motor dan ban bocor di tengah hutan",
             "beli tanaman mahal ternyata plastik", "main game sampai subuh terus lupa ada interview",
             "belajar masak rendang buat mertua", "nyobain lari 5K pertama kali", "koleksi kartu dan nemu kartu langka di warung",
             "ngopi manual brew dan diomelin barista"],
    "horor": ["kos lantai 3 yang selalu ada bunyi ketukan jam 2", "lembur sendirian di kantor dan lift jalan sendiri",
              "pulang kampung lewat jalan alas", "nginep di villa murah di Puncak", "ojol dapat orderan ke alamat kuburan",
              "nenek di desa melarang keluar magrib", "KKN di desa yang warganya nggak pernah keluar malam"],
    "lucu": ["emak salah paham baca chat", "ojol nyasar sampai ikut kondangan", "salah masuk grup WA keluarga orang",
             "bos ikut video call pas lagi rebahan", "beli online ukuran salah total", "tetangga minjem barang nggak balik-balik",
             "bapak baru pertama kali pakai stiker WA"],
    "inspirasi": ["jualan gorengan sampai bisa buka warung", "dipecat lalu mulai usaha kecil", "kuliah sambil kerja shift malam",
                  "bapak ojol yang nyekolahin anak sampai sarjana", "nabung receh bertahun-tahun", "gagal tes kerja 20 kali"],
    "misteri": ["paket datang tanpa nama pengirim", "nomor asing yang tahu semua kegiatanku", "foto lama yang ada orang asing di belakang",
                "barang di rumah pindah posisi sendiri", "tetangga yang tiba-tiba pindah tengah malam"],
}

PENCERITA = ["cewek 23 tahun, karyawan swasta di Jakarta, ngekos", "cowok 27 tahun, kerja di Bekasi, naik motor tiap hari",
             "ibu muda 31 tahun di Surabaya", "mahasiswa semester akhir di Jogja", "cowok 35 tahun, driver ojol di Depok",
             "cewek 26 tahun, kerja shift di Bandung", "bapak 40 tahun, pegawai di Semarang", "cewek 20 tahun, kuliah sambil jualan online di Medan"]

GAYA = ["pakai 'aku', santai", "pakai 'gue', bahasa Jakarta", "huruf kecil semua seperti ngetik di HP", "pakai 'aku', sedikit bahasa daerah"]

PENUTUP = ["tutup dengan pertanyaan singkat yang wajar ke pembaca", "tutup tanpa pertanyaan, cukup menggantung",
           "tutup dengan bilang nanti update lagi kalau ada lanjutannya", "tutup dengan minta saran ke pembaca"]


def cerita(tema="", hindari=()):
    """📖 Penulis cerita: 1 posting curhatan yang terasa seperti kisah nyata. Return (teks, tema) atau (None, tema)."""
    pilihan = [t.strip().lower() for t in (tema or "").split(",") if t.strip().lower() in TEMA_CERITA] or list(TEMA_CERITA)
    t = random.choice(pilihan)
    jangan = "\n".join("- " + h for h in hindari if h)[:1200]
    ans, _ = ask("cerita",
                 "Kamu menulis postingan Threads yang terdengar seperti CURHATAN ASLI orang Indonesia biasa, bukan cerita karangan. "
                 "Pembaca harus percaya ini kejadian nyata yang baru dialami penulisnya.\n"
                 "Cara supaya terasa nyata:\n"
                 "- Tulis seperti orang ngetik di HP: kalimat pendek, kadang tidak baku, boleh singkatan (yg, gak, udh, wkwk, anjir, sumpah).\n"
                 "- Pakai detail kecil yang spesifik dan biasa: jam berapa, nama tempat umum (indomaret, warteg, KRL, kos, parkiran), "
                 "harga, cuaca, apa yang dipakai/dimakan.\n"
                 "- Jangan dramatis dan jangan puitis. Jangan ada pesan moral. Jangan rapi seperti cerpen.\n"
                 "- DILARANG frasa klise AI: 'tak disangka', 'tiba-tiba saja', 'hatiku berdebar', 'dan ternyata...', 'siapa sangka', "
                 "'momen itu', 'aku terdiam', 'plot twist'.\n"
                 "- Langsung masuk ke kejadian di kalimat pertama, tanpa pembukaan seperti 'jadi gini ceritanya'.\n"
                 "- Maksimal 450 karakter. 2-4 paragraf pendek. Emoji paling banyak 1, boleh tanpa emoji.\n"
                 "- Tanpa hashtag, tanpa link, tanpa nama orang asli, tanpa merek.\n"
                 "- Aman sesuai aturan Threads: tidak ada konten seksual eksplisit/vulgar, SARA, kekerasan sadis, atau anak di bawah umur. "
                 "Romansa cukup bikin baper/deg-degan secara halus.\n"
                 "Balas hanya dengan teks postingannya.",
                 f"Penulis: {random.choice(PENCERITA)}\nGaya: {random.choice(GAYA)}\nKejadian (tema {t}): "
                 f"{random.choice(TEMA_CERITA[t])}\nPenutup: {random.choice(PENUTUP)}\n"
                 + (f"Jangan mirip dengan postingan sebelumnya yang diawali:\n{jangan}" if jangan else ""),
                 max_tokens=500)
    if not ans or len(ans.strip()) < 60:
        return None, t
    teks = ans.strip().strip('"').strip().replace("#", "")
    return (teks if len(teks) <= 470 else teks[:467].rstrip() + "..."), t


CONTOH = {"title": "Smartphone lipat terbaru resmi meluncur di Indonesia", "source": "Contoh", "link": ""}


def tes(task):
    """Dipakai tombol ▶️ di daftar pekerja untuk mengetes AI."""
    if not chain(task):
        raise AIError("Belum ada API key AI. Isi di Railway → Variables.")
    if task == "penyaring":
        return f"Berita contoh dinilai {'AMAN ✅' if aman(CONTOH) else 'LEWATI ⛔'}"
    if task == "caption":
        c = caption(CONTOH, "gadget")
        if not c:
            raise AIError(json.loads(db.get_setting("w_ai_caption", "{}")).get("msg", "gagal"))
        return f"Contoh caption: {c}"
    if task == "pencocok":
        demo = [{"nama": "Kaos polos oversize"}, {"nama": "Earbuds TWS bass"}, {"nama": "Panci anti lengket"}]
        l = pilih_link(CONTOH, demo)
        if not l:
            raise AIError(json.loads(db.get_setting("w_ai_pencocok", "{}")).get("msg", "gagal"))
        return f"Untuk berita HP lipat, memilih: {l['nama']}"
    if task == "cerita":
        c, t = cerita()
        if not c:
            raise AIError(json.loads(db.get_setting("w_ai_cerita", "{}")).get("msg", "gagal"))
        return f"Contoh cerita ({t}): {c[:200]}"
    return "Contoh komentar: " + komentar(CONTOH, {"nama": "Earbuds TWS bass", "url": "https://contoh"}).split("\n")[0]



PROMPT_LAPORAN = """Halo Claude, tolong periksa bot posting otomatis Threads saya (AutoPost Bot). Saya pemula, bukan programmer.
Baca data kondisi bot di bawah, lalu tulis laporan dalam bahasa Indonesia yang mudah dipahami:

🩺 KESEHATAN: Sehat / Perlu perhatian / Bermasalah
📌 TEMUAN: masalah atau hal janggal, urut dari yang paling penting. Untuk tiap temuan: apa masalahnya, kemungkinan penyebab, dan LANGKAH PERBAIKAN konkret (tombol/menu mana di dashboard, Telegram, Railway, atau Meta Developer).
💡 SARAN: maksimal 3 saran supaya hasil posting lebih bagus.

Periksa semua bagian: akun & token, jadwal, link affiliate, API key AI (Gemini & Groq), mesin otomatis, temuan 10 pekerja pemantau bug, riwayat posting, bot Telegram, keamanan, penyimpanan, website jualan, sumber berita, dan catatan error. Kalau perlu perubahan kode, sebutkan file mana yang perlu diubah.

===== DATA KONDISI BOT ====="""
