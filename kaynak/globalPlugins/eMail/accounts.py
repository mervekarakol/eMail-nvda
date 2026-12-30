# -*- coding: utf-8 -*-
"""Ekli hesapların yönetimi ve hesaplar arası ortak işlemler."""

from concurrent.futures import ThreadPoolExecutor

from . import google_login
from .gmail import GELEN, GmailHesabi
from .imap_account import HAZIR_SUNUCULAR, ImapHesabi, sunucu_bul


class Hesaplar:
    def __init__(self, depo):
        self.depo = depo
        self.liste = []
        self._yukle()

    def _yukle(self):
        istemci = self.depo.google_istemcisi()
        self.liste = [
            GmailHesabi(adres, istemci, self.depo.anahtar(adres)) if saglayici == GmailHesabi.saglayici
            else ImapHesabi(saglayici, adres, self.depo.anahtar(adres), sunucular)
            for saglayici, adres, sunucular in self.depo.hesaplar()
        ]

    def gmail_ekle(self, iptal):
        """Arka planda çalışır: tarayıcıda giriş yaptırır, hesabı kaydeder."""
        istemci = self.depo.google_istemcisi()
        yenileme = google_login.giris_yap(istemci, iptal)
        adres = GmailHesabi("", istemci, yenileme).adresi_ogren()
        if iptal.is_set():
            raise google_login.GirisIptal()
        self.depo.hesap_kaydet(GmailHesabi.saglayici, adres, yenileme)
        self._yukle()
        return adres

    def imap_ekle(self, saglayici, adres, sifre, imap="", smtp=""):
        """Arka planda çalışır: girişi dener, başarılıysa hesabı kaydeder."""
        sunucular = HAZIR_SUNUCULAR.get(saglayici) or sunucu_bul(adres)
        if imap:
            sunucular = (imap, *sunucular[1:])
        if smtp:
            ad, _ayrac, kapi = smtp.partition(":")
            sunucular = (sunucular[0], ad, int(kapi) if kapi.isdigit() else 465)
        hesap = ImapHesabi(saglayici, adres, sifre, sunucular)
        try:
            hesap.denetle()
        finally:
            hesap.izni_iptal_et()  # Deneme bağlantısını kapatır.
        self.depo.hesap_kaydet(saglayici, adres, sifre, list(sunucular))
        self._yukle()
        return adres

    def kaldir(self, hesap):
        self.depo.hesap_sil(hesap.adres)
        self.liste = [h for h in self.liste if h is not hesap]


def listele(hesaplar, klasor, sayi, sayfalar=None, arama=None):
    """Bir veya daha çok hesabı birlikte listeler.

    sayfalar: önceki çağrının döndürdüğü {adres: sayfa}; None ilk sayfadır.
    (özetler, sonraki sayfalar, hatalar) döndürür. Bir hesabın hatası diğerlerini engellemez.
    """
    if sayfalar is not None:
        hesaplar = [h for h in hesaplar if h.adres in sayfalar]
    ozetler, sonraki, hatalar = [], {}, []
    if not hesaplar:
        return ozetler, sonraki, hatalar
    with ThreadPoolExecutor(max_workers=min(8, len(hesaplar))) as havuz:
        isler = [
            (h, havuz.submit(h.listele, klasor, sayi, (sayfalar or {}).get(h.adres), arama))
            for h in hesaplar
        ]
        for hesap, gorev in isler:
            try:
                parca, sayfa = gorev.result()
            except Exception as e:
                hatalar.append((hesap, e))
                continue
            ozetler += parca
            if sayfa:
                sonraki[hesap.adres] = sayfa
    ozetler.sort(key=lambda o: o.zaman, reverse=True)
    return ozetler, sonraki, hatalar


__all__ = ["GELEN", "Hesaplar", "listele"]
