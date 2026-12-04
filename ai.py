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
    "romansa": "kisah cinta / PDKT / gebetan / mantan yang manis, menggoda, bikin baper dan deg-degan — sensual secara halus "
               "(tatapan, chat tengah malam, momen canggung) TANPA adegan seks, tanpa kata vulgar, tanpa ketelanjangan",
    "hobi": "pengalaman seru seputar hobi (memancing, motor, gaming, masak, kopi, tanaman, koleksi, olahraga) dengan detail yang terasa nyata",
    "horor": "kisah seram / mistis ala thread horor Indonesia (kos, kantor, desa, KKN) yang bikin merinding, tanpa sadis",
    "lucu": "kejadian kocak sehari-hari yang relate (keluarga, kerja, ojol, tetangga) dengan punchline di akhir",
    "inspirasi": "kisah perjuangan dari nol, bisnis kecil, atau titik balik hidup yang menyentuh tanpa menggurui",
    "misteri": "kisah penuh teka-teki atau plot twist yang membuat pembaca penasaran sampai akhir",
}


def cerita(tema="", hindari=()):
    """📖 Penulis cerita: buat 1 posting cerita pendek yang menarik. Return (teks, tema) atau (None, tema)."""
    pilihan = [t.strip().lower() for t in (tema or "").split(",") if t.strip().lower() in TEMA_CERITA] or list(TEMA_CERITA)
    t = random.choice(pilihan)
    jangan = "\n".join("- " + h for h in hindari if h)[:1200]
    ans, _ = ask("cerita",
                 "Kamu penulis konten Threads berbahasa Indonesia yang ceritanya selalu ramai dibaca. Tulis SATU cerita pendek "
                 "orang pertama (\"aku\"), gaya santai seperti curhat di Threads. Aturan:\n"
                 "- Maksimal 460 karakter total.\n"
                 "- Baris pertama = kalimat pembuka yang bikin penasaran (hook), maksimal 70 karakter.\n"
                 "- Ada detail kecil yang terasa nyata dan akhir yang mengejutkan / menggantung.\n"
                 "- Tutup dengan 1 pertanyaan pendek untuk mengajak komentar.\n"
                 "- Boleh 1-2 emoji. Tanpa hashtag, tanpa link, tanpa menyebut nama orang asli atau merek.\n"
                 "- Konten harus aman untuk semua umur sesuai aturan Threads: TIDAK boleh konten seksual eksplisit, vulgar, "
                 "SARA, kekerasan sadis, atau menyinggung anak di bawah umur.\n"
                 "Balas hanya dengan teks ceritanya.",
                 f"Tema: {TEMA_CERITA[t]}\n" + (f"Jangan mengulang ide dari pembuka cerita sebelumnya ini:\n{jangan}" if jangan else ""),
                 max_tokens=500)
    if not ans or len(ans.strip()) < 60:
        return None, t
    teks = ans.strip().strip('"').strip()
    return (teks if len(teks) <= 490 else teks[:487].rstrip() + "..."), t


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
