# -*- coding: utf-8 -*-
"""Yeni e-posta bildirimleri."""

import os
import threading
import time

import addonHandler
import nvwave
import tones
import ui
import wx
from logHandler import log

from .messages import kisa_ad
from .net import GirisHatasi, PostaHatasi
from .storage import BILDIRIM_KAPALI, BILDIRIM_SES

addonHandler.initTranslation()

SES_DOSYASI = os.path.join(os.path.dirname(__file__), "sounds", "new_email.wav")
ILK_BEKLEME = 20
ARALIK = 60


class Bildirimci:
    """Her dakika gelen kutularındaki okunmamış e-postalara bakar."""

    def __init__(self, yonetici):
        self._yonetici = yonetici
        self._dur = threading.Event()
        self._durumlar = {}  # adres: (görülen kimlikler, başlangıç zamanı)
        self._giris_uyarisi = set()

    def baslat(self):
        threading.Thread(target=self._dongu, name="eMail bildirim", daemon=True).start()

    def durdur(self):
        self._dur.set()

    def _dongu(self):
        bekleme = ILK_BEKLEME
        while not self._dur.wait(bekleme):
            bekleme = ARALIK
            if self._yonetici.depo.ayar("bildirim") == BILDIRIM_KAPALI:
                self._durumlar.clear()
                continue
            yeniler = []
            for hesap in list(self._yonetici.liste):
                try:
                    yeniler += self.denetle(hesap)
                    self._giris_uyarisi.discard(hesap.adres)
                except GirisHatasi as e:
                    if hesap.adres not in self._giris_uyarisi:
                        self._giris_uyarisi.add(hesap.adres)
                        self._soyle("%s: %s" % (hesap.adres, e))
                except PostaHatasi:
                    pass  # Bağlantı yoksa kullanıcıyı rahatsız etme, sonra yeniden dene.
                except Exception:
                    log.error("E Mail: bildirim denetimi başarısız", exc_info=True)
            if yeniler and not self._dur.is_set():
                self._bildir(yeniler)

    def denetle(self, hesap):
        """Son denetimden beri gelen e-postaların özetlerini döndürür."""
        kimlikler = hesap.yeni_okunmamislar()
        if hesap.adres not in self._durumlar:
            self._durumlar[hesap.adres] = (set(kimlikler), time.time())
            return []
        gorulen, baslangic = self._durumlar[hesap.adres]
        yeni = [k for k in kimlikler if k not in gorulen]
        if not yeni:
            return []
        ozetler = hesap.ozetler(yeni)
        gorulen.update(yeni)
        # Eski bir e-postanın okunmadı yapılması yeni e-posta sayılmaz.
        return [o for o in ozetler if o.zaman > baslangic - ARALIK]

    def _bildir(self, yeniler):
        if self._yonetici.depo.ayar("bildirim") == BILDIRIM_SES:
            try:
                nvwave.playWaveFile(SES_DOSYASI)
            except Exception:
                log.error("E Mail: bildirim sesi çalınamadı", exc_info=True)
                tones.beep(880, 80)
            return
        if len(yeniler) == 1:
            o = yeniler[0]
            metin = _("New email: {kisi}, {konu}").format(kisi=kisa_ad(o.kimden), konu=o.konu or _("(No subject)"))
            if len(self._yonetici.liste) > 1:
                metin += ", " + o.hesap.adres
        else:
            metin = _("New emails: {sayi}").format(sayi=len(yeniler))
        self._soyle(metin)

    def _soyle(self, metin):
        wx.CallAfter(ui.message, metin)
