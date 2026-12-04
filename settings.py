"""Pengaturan yang bisa diubah dari web panel (disimpan di database, langsung berlaku tanpa deploy ulang).
Nilai awal diambil dari Railway Variables (config.py)."""
import config
import db

# nama: (nilai_awal, tipe, min, max, keterangan)
SPEC = {
    "max_post_per_hari": (config.MAX_POST_PER_HARI, int, 1, 50, "Maksimal posting per akun per hari"),
    "tren_per_hari":     (config.TREN_PER_HARI, int, 0, 20, "Maksimal ikut tren per akun per hari"),
    "tren_jeda_menit":   (config.TREN_JEDA_MENIT, int, 15, 1440, "Jeda minimal antar tren (menit)"),
    "tren_umur_jam":     (config.TREN_UMUR_JAM, int, 1, 48, "Umur maksimal posting viral (jam)"),
    "jam_laporan":       (21, int, 0, 23, "Jam laporan harian (WIB)"),
    "ai_caption":        (1, bool, 0, 1, "✍️ Penulis caption AI"),
    "ai_penyaring":      (1, bool, 0, 1, "🛡️ Penyaring berita AI"),
    "ai_pencocok":       (1, bool, 0, 1, "🎯 Pencocok produk AI"),
    "ai_komentar":       (1, bool, 0, 1, "💬 Penulis komentar AI"),
    "shopee_aktif":      (1, bool, 0, 1, "🛍️ Cari produk laris Shopee otomatis"),
    "shopee_urut_komisi": (0, bool, 0, 1, "Urutkan berdasarkan komisi tertinggi (bukan terlaris)"),
    "shopee_per_akun":   (5, int, 1, 20, "Produk baru per akun setiap pencarian"),
    "shopee_min_komisi": (3, int, 0, 50, "Komisi minimal (%)"),
    "shopee_max_link":   (15, int, 5, 50, "Maksimal link Shopee aktif per akun"),
    "notif_sukses":      (1, bool, 0, 1, "✅ Posting berhasil"),
    "notif_gagal":       (1, bool, 0, 1, "❌ Posting gagal"),
    "notif_tren":        (1, bool, 0, 1, "🔥 Ikut tren"),
    "notif_bug":         (1, bool, 0, 1, "🐞 Temuan pekerja bug"),
    "notif_harian":      (1, bool, 0, 1, "📊 Laporan harian"),
}


def get(name):
    default, typ, lo, hi, _ = SPEC[name]
    raw = db.get_setting("cfg_" + name)
    try:
        v = int(raw) if raw is not None else int(default)
    except ValueError:
        v = int(default)
    v = max(lo, min(hi, v))
    return bool(v) if typ is bool else v


def set_many(values):
    """Simpan beberapa pengaturan sekaligus. Return daftar yang diubah."""
    ubah = []
    for name, val in values.items():
        if name not in SPEC:
            continue
        _, typ, lo, hi, _ = SPEC[name]
        try:
            v = int(bool(val)) if typ is bool else max(lo, min(hi, int(val)))
        except (TypeError, ValueError):
            continue
        db.set_setting("cfg_" + name, v)
        ubah.append(name)
    return ubah


def all_settings():
    return {n: {"value": get(n), "type": "bool" if s[1] is bool else "int", "min": s[2], "max": s[3], "label": s[4]}
            for n, s in SPEC.items()}
