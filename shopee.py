"""Shopee Affiliate Open API (resmi) — cari produk laris + buat link affiliate otomatis.

Butuh di Railway → Variables:
  SHOPEE_APP_ID      = App ID dari affiliate.shopee.co.id → Open API
  SHOPEE_APP_SECRET  = App Secret dari halaman yang sama
"""
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request

ENDPOINT = os.environ.get("SHOPEE_ENDPOINT", "https://open-api.affiliate.shopee.co.id/graphql")
SORT_SALES, SORT_KOMISI = 2, 5


class ShopeeError(Exception):
    pass


def _cred():
    return os.environ.get("SHOPEE_APP_ID", "").strip(), os.environ.get("SHOPEE_APP_SECRET", "").strip()


def available():
    app_id, secret = _cred()
    return bool(app_id and secret)


def _post(payload, mode):
    app_id, secret = _cred()
    ts = str(int(time.time()))
    base = app_id + ts + payload + secret
    if mode == "sha256":
        sig = hashlib.sha256(base.encode()).hexdigest()
    else:  # cadangan kalau Shopee meminta HMAC
        sig = hmac.new(secret.encode(), (app_id + ts + payload).encode(), hashlib.sha256).hexdigest()
    req = urllib.request.Request(ENDPOINT, data=payload.encode(), method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": f"SHA256 Credential={app_id}, Timestamp={ts}, Signature={sig}",
    })
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise ShopeeError(f"HTTP {e.code}: {e.read().decode(errors='ignore')[:200]}") from None
    except urllib.error.URLError as e:
        raise ShopeeError(f"Koneksi gagal: {e.reason}") from None


def _gql(query, variables=None):
    if not available():
        raise ShopeeError("SHOPEE_APP_ID / SHOPEE_APP_SECRET belum diisi di Railway → Variables.")
    payload = json.dumps({"query": query, "variables": variables or {}}, separators=(",", ":"))
    d = _post(payload, "sha256")
    errs = d.get("errors") or []
    if errs and "signature" in json.dumps(errs).lower():
        d = _post(payload, "hmac")
        errs = d.get("errors") or []
    if errs:
        raise ShopeeError("; ".join(str(e.get("message", e)) for e in errs)[:300])
    return d.get("data") or {}


FIELDS_LENGKAP = "itemId productName commissionRate sales priceMin priceMax productLink offerLink shopName ratingStar imageUrl"
FIELDS_MINIMAL = "itemId productName commissionRate sales productLink offerLink"


def cari_produk(keyword="", sort=SORT_SALES, limit=20, page=1):
    """Cari produk affiliate Shopee. Return list dict (nama, item_id, sales, komisi %, harga, link)."""
    for fields in (FIELDS_LENGKAP, FIELDS_MINIMAL):
        q = (f"query($keyword:String,$sortType:Int,$page:Int,$limit:Int){{productOfferV2(keyword:$keyword,"
             f"sortType:$sortType,page:$page,limit:$limit){{nodes{{{fields}}}}}}}")
        try:
            data = _gql(q, {"keyword": keyword or None, "sortType": sort, "page": page, "limit": limit})
            break
        except ShopeeError as e:
            if "cannot query field" in str(e).lower() and fields == FIELDS_LENGKAP:
                continue  # versi API berbeda -> pakai kolom minimal
            raise
    hasil = []
    for n in (data.get("productOfferV2") or {}).get("nodes") or []:
        try:
            rate = float(n.get("commissionRate") or 0)
        except (TypeError, ValueError):
            rate = 0.0
        hasil.append({
            "item_id": str(n.get("itemId", "")),
            "nama": (n.get("productName") or "Produk Shopee").strip(),
            "sales": int(n.get("sales") or 0),
            "komisi": round(rate * 100 if rate <= 1 else rate, 1),  # dalam persen
            "harga": n.get("priceMin") or "",
            "toko": n.get("shopName") or "",
            "rating": n.get("ratingStar") or "",
            "product_link": n.get("productLink") or "",
            "offer_link": n.get("offerLink") or n.get("productLink") or "",
        })
    return hasil


def short_link(url, sub_id="autopost"):
    """Buat link pendek affiliate (s.shopee.co.id/...). Kalau gagal, pakai link panjangnya."""
    try:
        q = "mutation($u:String!,$s:[String]){generateShortLink(input:{originUrl:$u,subIds:$s}){shortLink}}"
        d = _gql(q, {"u": url, "s": [sub_id]})
        return (d.get("generateShortLink") or {}).get("shortLink") or url
    except ShopeeError:
        return url


def tes():
    """Dipakai pemeriksa: pastikan API key Shopee bisa dipakai."""
    return len(cari_produk("", SORT_SALES, limit=1))


def harga_teks(h):
    try:
        return "Rp" + f"{int(float(h)):,}".replace(",", ".")
    except (TypeError, ValueError):
        return ""
