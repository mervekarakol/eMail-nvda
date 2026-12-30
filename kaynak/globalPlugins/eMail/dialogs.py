# -*- coding: utf-8 -*-
"""Ayarlar ve hesap ekleme pencereleri."""

import os
import re
import threading

import addonHandler
import ui
import wx

from .common import arka_plan, hata_goster, hata_metni, soru
from .google_login import GirisIptal
from .storage import BILDIRIM_KAPALI, BILDIRIM_KONUSMA, BILDIRIM_SES

addonHandler.initTranslation()


class AyarlarPenceresi(wx.Dialog):
    _BILDIRIMLER = (
        (BILDIRIM_KAPALI, _("Off")),
        (BILDIRIM_SES, _("Sound")),
        (BILDIRIM_KONUSMA, _("Speech")),
    )

    def __init__(self, ebeveyn, depo):
        super().__init__(ebeveyn, title=_("Settings"))
        self._depo = depo
        dikey = wx.BoxSizer(wx.VERTICAL)

        dikey.Add(wx.StaticText(self, label=_("&New email notification:")), 0, wx.ALL, 6)
        self._bildirim = wx.Choice(self, choices=[ad for _kod, ad in self._BILDIRIMLER])
        kodlar = [kod for kod, _ad in self._BILDIRIMLER]
        secili = depo.ayar("bildirim")
        self._bildirim.SetSelection(kodlar.index(secili) if secili in kodlar else 0)
        dikey.Add(self._bildirim, 0, wx.EXPAND | wx.ALL, 6)

        dikey.Add(wx.StaticText(self, label=_("Number &of emails to list:")), 0, wx.ALL, 6)
        self._sayi = wx.SpinCtrl(self, min=10, max=100, initial=depo.ayar("eposta_sayisi"))
        dikey.Add(self._sayi, 0, wx.ALL, 6)

        dikey.Add(wx.StaticText(self, label=_("&Signature:")), 0, wx.ALL, 6)
        self._imza = wx.TextCtrl(self, value=depo.ayar("imza"), style=wx.TE_MULTILINE, size=(400, 100))
        dikey.Add(self._imza, 1, wx.EXPAND | wx.ALL, 6)

        dikey.Add(self.CreateButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.ALIGN_RIGHT, 6)
        self.SetSizerAndFit(dikey)
        self.Bind(wx.EVT_BUTTON, self._kaydet, id=wx.ID_OK)
        self._bildirim.SetFocus()

    def _kaydet(self, olay):
        self._depo.ayarlari_kaydet(
            bildirim=self._BILDIRIMLER[self._bildirim.GetSelection()][0],
            eposta_sayisi=self._sayi.GetValue(),
            imza=self._imza.GetValue(),
        )
        self.EndModal(wx.ID_OK)


class GirisPenceresi(wx.Dialog):
    """Kullanıcı tarayıcıda giriş yaparken açık kalan bekleme penceresi."""

    def __init__(self, ebeveyn, yonetici):
        super().__init__(ebeveyn, title=_("Add Gmail account"))
        self.adres = None
        self._iptal = threading.Event()
        dikey = wx.BoxSizer(wx.VERTICAL)
        metin = wx.StaticText(self, label=_(
            "The Google sign-in page is opening in your browser. Sign in to your account there and grant permission. This window will close by itself when finished."))
        metin.Wrap(400)
        dikey.Add(metin, 0, wx.ALL, 10)
        dikey.Add(wx.Button(self, wx.ID_CANCEL, _("Cancel")), 0, wx.ALL | wx.ALIGN_RIGHT, 10)
        self.SetSizerAndFit(dikey)
        self.Bind(wx.EVT_BUTTON, self._vazgec, id=wx.ID_CANCEL)
        self.Bind(wx.EVT_CLOSE, self._vazgec)
        # Tarayıcı, NVDA bu pencereyi okumaya başladıktan sonra açılsın.
        wx.CallLater(1500, self._basla, yonetici)

    def _basla(self, yonetici):
        if self and not self._iptal.is_set():
            arka_plan(self, lambda: yonetici.gmail_ekle(self._iptal), self._tamam, self._hata)

    def _tamam(self, adres):
        self.adres = adres
        self.EndModal(wx.ID_OK)

    def _hata(self, e):
        if isinstance(e, GirisIptal) or self._iptal.is_set():
            return
        hata_goster(hata_metni(e), self)
        self.EndModal(wx.ID_CANCEL)

    def _vazgec(self, olay):
        self._iptal.set()
        self.EndModal(wx.ID_CANCEL)


SAGLAYICILAR = (
    ("gmail_sifre", _("Gmail (with app password)"), "https://myaccount.google.com/apppasswords"),
    ("gmail", _("Gmail (browser sign-in)"), None),
    ("yandex", "Yandex", "https://id.yandex.com/security/app-passwords"),
    ("yahoo", "Yahoo", "https://login.yahoo.com/account/security"),
    ("icloud", "iCloud", "https://account.apple.com/account/manage"),
    ("diger", _("Other"), None),
)


class SifreliHesapPenceresi(wx.Dialog):
    """Adres ve (uygulama) şifresiyle hesap ekler."""

    def __init__(self, ebeveyn, yonetici, saglayici, ad, sifre_sayfasi):
        super().__init__(ebeveyn, title=_("Add account: {ad}").format(ad=ad))
        self.adres = None
        self._uygulama_sifresi = bool(sifre_sayfasi)
        self._yonetici = yonetici
        self._saglayici = saglayici
        self._mesgul = False
        dikey = wx.BoxSizer(wx.VERTICAL)

        def alan(etiket, stil=0):
            dikey.Add(wx.StaticText(self, label=etiket), 0, wx.ALL, 6)
            denetim = wx.TextCtrl(self, style=stil, size=(350, -1))
            dikey.Add(denetim, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 6)
            return denetim

        self._adres = alan(_("&Email address:"))
        self._sifre = alan(_("&App password:") if sifre_sayfasi else _("&Password:"), wx.TE_PASSWORD)
        self._imap = self._smtp = None
        if sifre_sayfasi:
            dugme = wx.Button(self, label=_("Ope&n app password page"))
            dugme.Bind(wx.EVT_BUTTON, lambda olay: os.startfile(sifre_sayfasi))
            dikey.Add(dugme, 0, wx.ALL, 6)
        else:
            self._imap = alan(_("&Incoming server (detected if left blank):"))
            self._smtp = alan(_("&Outgoing server (detected if left blank):"))
        dikey.Add(self.CreateButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.ALIGN_RIGHT, 6)
        self.SetSizerAndFit(dikey)
        self.Bind(wx.EVT_BUTTON, self._ekle, id=wx.ID_OK)
        self._adres.SetFocus()

    def _ekle(self, olay):
        if self._mesgul:
            return
        adres, sifre = self._adres.GetValue().strip(), self._sifre.GetValue()
        if self._uygulama_sifresi:
            sifre = "".join(sifre.split())  # Google şifreyi dörderli gruplar halinde gösterir.
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", adres) or not adres.isascii():
            hata_goster(_("Enter a valid email address."), self)
            self._adres.SetFocus()
            return
        if not sifre:
            hata_goster(_("Enter the password."), self)
            self._sifre.SetFocus()
            return
        imap = self._imap.GetValue().strip() if self._imap else ""
        smtp = self._smtp.GetValue().strip() if self._smtp else ""
        self._mesgul = True
        ui.message(_("Checking account"))
        arka_plan(
            self, lambda: self._yonetici.imap_ekle(self._saglayici, adres, sifre, imap, smtp),
            self._tamam, self._hata)

    def _tamam(self, adres):
        self.adres = adres
        self.EndModal(wx.ID_OK)

    def _hata(self, e):
        self._mesgul = False
        hata_goster(hata_metni(e), self)
        self._sifre.SetFocus()


def kilavuzu_ac(pencere):
    yol = addonHandler.getCodeAddon().getDocFilePath()
    if yol and os.path.isfile(yol):
        os.startfile(yol)
    else:
        hata_goster(_("The user guide could not be found."), pencere)


def google_kaydi_sec(ebeveyn, depo):
    """Google'dan indirilen istemci dosyasını seçtirir; başarılıysa True döndürür."""
    with wx.FileDialog(ebeveyn, _("Select the Google registration file"),
                       wildcard=_("Google registration file") + " (*.json)|*.json",
                       style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as pencere:
        if pencere.ShowModal() != wx.ID_OK:
            return False
        yol = pencere.GetPath()
    try:
        depo.google_istemcisini_dosyadan_al(yol)
    except (OSError, ValueError, KeyError, TypeError):
        hata_goster(_(
            "This is not a valid Google registration file. Make sure you selected \"Desktop app\" as the client type on Google."), ebeveyn)
        return False
    return True


def hesap_ekle(ebeveyn, yonetici):
    """Eklenen hesabın adresini döndürür; vazgeçilirse None."""
    with wx.SingleChoiceDialog(
        ebeveyn, _("Select your email provider:"), _("Add account"), [ad for _k, ad, _s in SAGLAYICILAR],
    ) as pencere:
        if pencere.ShowModal() != wx.ID_OK:
            return None
        secilen = SAGLAYICILAR[pencere.GetSelection()]
    if secilen[0] == "gmail":
        return _gmail_ekle(ebeveyn, yonetici)
    with SifreliHesapPenceresi(ebeveyn, yonetici, *secilen) as pencere:
        pencere.ShowModal()
        adres = pencere.adres
    if adres:
        ui.message(_("{adres} added").format(adres=adres))
    return adres


def _gmail_ekle(ebeveyn, yonetici):
    if yonetici.depo.google_istemcisi() is None:
        yanit = soru(_(
            "Adding a Gmail account requires a Google registration file once.\nIf you have the file, press Yes to select it. To read how to get it, press No."),
            ebeveyn, wx.YES_NO | wx.CANCEL | wx.ICON_INFORMATION)
        if yanit == wx.NO:
            kilavuzu_ac(ebeveyn)
        if yanit != wx.YES or not google_kaydi_sec(ebeveyn, yonetici.depo):
            return None
    with GirisPenceresi(ebeveyn, yonetici) as pencere:
        pencere.ShowModal()
        adres = pencere.adres
    if adres:
        ui.message(_("{adres} added").format(adres=adres))
    return adres
