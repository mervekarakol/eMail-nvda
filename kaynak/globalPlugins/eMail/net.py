# -*- coding: utf-8 -*-
"""Ortak hata sınıfları ve HTTPS istekleri."""

import http.client
import ssl
import urllib.error
import urllib.request
import zlib

import addonHandler

addonHandler.initTranslation()

ZAMAN_ASIMI = 30


class PostaHatasi(Exception):
    """Kullanıcıya olduğu gibi gösterilebilecek hata."""


class GirisHatasi(PostaHatasi):
    """Hesabın yeniden giriş yapması gerekiyor."""


class HttpHatasi(Exception):
    def __init__(self, kod, govde):
        super().__init__("HTTP %d" % kod)
        self.kod = kod
        self.govde = govde


_baglam = None


def ssl_baglami():
    global _baglam
    if _baglam is None:
        baglam = ssl.create_default_context()
        try:
            # Windows deposunda eksik kök sertifika varsa certifi tamamlar.
            import certifi
            baglam.load_verify_locations(certifi.where())
        except (ImportError, OSError):
            pass
        _baglam = baglam
    return _baglam


def istek(yontem, adres, govde=None, basliklar=None, zaman_asimi=ZAMAN_ASIMI):
    """İsteği gönderir, (yanıt başlıkları, gövde baytları) döndürür."""
    tum = {"User-Agent": "eMail-NVDA (gzip)", "Accept-Encoding": "gzip"}
    tum.update(basliklar or {})
    nesne = urllib.request.Request(adres, data=govde, headers=tum, method=yontem)
    try:
        with urllib.request.urlopen(nesne, timeout=zaman_asimi, context=ssl_baglami()) as yanit:
            return yanit.headers, _ac(yanit.headers, yanit.read())
    except urllib.error.HTTPError as e:
        with e:
            try:
                veri = _ac(e.headers, e.read())
            except (OSError, http.client.HTTPException, zlib.error):
                veri = b""
        raise HttpHatasi(e.code, veri) from None
    except (OSError, http.client.HTTPException) as e:
        # URLError, zaman aşımı ve kopan bağlantılar OSError altındadır.
        raise PostaHatasi(_("Could not connect to the internet. Check your connection and try again.")) from e


def _ac(basliklar, veri):
    if (basliklar.get("Content-Encoding") or "").lower() == "gzip":
        return zlib.decompress(veri, 31)
    return veri
