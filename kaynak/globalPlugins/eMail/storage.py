# -*- coding: utf-8 -*-
"""Ayarların ve giriş anahtarlarının saklanması.

Diske yalnızca ayarlar ve Windows DPAPI ile şifrelenmiş anahtarlar yazılır;
e-posta içerikleri hiçbir zaman yazılmaz.
"""

import base64
import ctypes
import json
import os
import threading
from ctypes import wintypes

BILDIRIM_KAPALI = "kapali"
BILDIRIM_SES = "ses"
BILDIRIM_KONUSMA = "konusma"

VARSAYILANLAR = {
    "bildirim": BILDIRIM_KONUSMA,
    "imza": "",
    "eposta_sayisi": 50,
}

CRYPTPROTECT_UI_FORBIDDEN = 0x1


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]


def _dpapi(islev_adi, veri):
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    islev = getattr(crypt32, islev_adi)
    islev.argtypes = [
        ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob),
    ]
    islev.restype = wintypes.BOOL
    tampon = ctypes.create_string_buffer(veri, len(veri))
    giris = _Blob(len(veri), ctypes.cast(tampon, ctypes.c_void_p))
    cikis = _Blob()
    if not islev(ctypes.byref(giris), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(cikis)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(cikis.pbData, cikis.cbData)
    finally:
        kernel32.LocalFree(cikis.pbData)


def sifrele(metin):
    return base64.b64encode(_dpapi("CryptProtectData", metin.encode("utf-8"))).decode("ascii")


def coz(deger):
    return _dpapi("CryptUnprotectData", base64.b64decode(deger)).decode("utf-8")


class Depo:
    """Tek bir JSON dosyasında tutulan, iş parçacığı güvenli ayar deposu."""

    def __init__(self, klasor):
        self._klasor = klasor
        self._yol = os.path.join(klasor, "ayarlar.json")
        self._kilit = threading.RLock()
        self._veri = {"ayarlar": {}, "google_istemci": None, "hesaplar": []}
        self._oku()

    def _oku(self):
        try:
            with open(self._yol, encoding="utf-8") as f:
                veri = json.load(f)
        except FileNotFoundError:
            return
        except ValueError:
            # Bozuk dosyanın üzerine yazmadan önce bir kopyasını sakla.
            os.replace(self._yol, self._yol + ".bozuk")
            return
        if isinstance(veri, dict):
            self._veri.update(veri)

    def _yaz(self):
        os.makedirs(self._klasor, exist_ok=True)
        gecici = self._yol + ".tmp"
        with open(gecici, "w", encoding="utf-8") as f:
            json.dump(self._veri, f, ensure_ascii=False, indent=2)
        os.replace(gecici, self._yol)

    # Ayarlar

    def ayar(self, ad):
        with self._kilit:
            return self._veri["ayarlar"].get(ad, VARSAYILANLAR[ad])

    def ayarlari_kaydet(self, **degerler):
        with self._kilit:
            self._veri["ayarlar"].update(degerler)
            self._yaz()

    # Google uygulama kaydı

    def google_istemcisi(self):
        """(istemci kimliği, istemci sırrı) döndürür; kayıt yoksa None."""
        with self._kilit:
            deger = self._veri.get("google_istemci")
        if not deger:
            return None
        try:
            veri = json.loads(coz(deger))
            return veri["id"], veri["secret"]
        except (OSError, ValueError, KeyError):
            return None

    def google_istemcisini_dosyadan_al(self, yol):
        """Google'dan indirilen istemci dosyasını doğrulayıp şifreli olarak saklar."""
        with open(yol, encoding="utf-8-sig") as f:
            veri = json.load(f)
        bolum = veri["installed"]
        kayit = json.dumps({"id": bolum["client_id"], "secret": bolum["client_secret"]})
        with self._kilit:
            self._veri["google_istemci"] = sifrele(kayit)
            self._yaz()

    # Hesaplar

    def hesaplar(self):
        """(sağlayıcı, e-posta adresi, sunucular) bilgilerini eklenme sırasıyla döndürür."""
        with self._kilit:
            return [(h["saglayici"], h["adres"], h.get("sunucular")) for h in self._veri["hesaplar"]]

    def _hesap(self, adres):
        for h in self._veri["hesaplar"]:
            if h["adres"].lower() == adres.lower():
                return h
        return None

    def anahtar(self, adres):
        with self._kilit:
            h = self._hesap(adres)
            deger = h["anahtar"] if h else None
        if not deger:
            return None
        try:
            return coz(deger)
        except (OSError, ValueError):
            return None

    def hesap_kaydet(self, saglayici, adres, anahtar, sunucular=None):
        sifreli = sifrele(anahtar)
        with self._kilit:
            h = self._hesap(adres)
            if h is None:
                h = {"adres": adres}
                self._veri["hesaplar"].append(h)
            h.update(saglayici=saglayici, anahtar=sifreli, sunucular=sunucular)
            self._yaz()

    def hesap_sil(self, adres):
        with self._kilit:
            self._veri["hesaplar"] = [
                h for h in self._veri["hesaplar"] if h["adres"].lower() != adres.lower()
            ]
            self._yaz()
