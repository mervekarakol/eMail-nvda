# -*- coding: utf-8 -*-
"""E-posta yazma penceresi."""

import addonHandler
import gui
import ui
import wx

from .common import BASLIK, arka_plan, hata_goster, hata_metni, kisayollar, pencereyi_izle, soru
from .messages import (
    Ek, alinti, boyut_yaz, iletilen_metin, ileti_olustur, konu_on_eki, yanit_alicilari,
)
from .net import PostaHatasi

addonHandler.initTranslation()

OTOMATIK_KAYIT_MS = 60000
# Büyük ekler her dakika yeniden yüklenmesin.
OTOMATIK_KAYIT_EK_SINIRI = 5 * 1024 * 1024


class YazmaPenceresi(wx.Frame):
    def __init__(self, hesaplar, hesap, baslik=None, kime="", bilgi="", gizli="", konu="",
                 metin="", ekler=(), yanitlanan=None, taslak=None, konusma=None, bitince=None):
        super().__init__(gui.mainFrame, title="%s - %s" % (baslik or _("New email"), BASLIK), size=(800, 600))
        self._hesaplar = list(hesaplar)
        self._ilk_hesap = hesap
        self._yanitlanan = yanitlanan
        self._konusma = konusma
        self._taslak = taslak
        self._taslak_hesabi = hesap if taslak else None
        self._ekler = list(ekler)
        self._bitince = bitince
        self._mesgul = False
        self._otomatik_suruyor = False
        self._sonra = None  # Otomatik kayıt bitince yapılacak iş
        self._otomatik_taslak = False  # Taslağı yalnızca otomatik kayıt oluşturdu
        self._otomatik_uyarildi = False

        panel = wx.Panel(self)
        dikey = wx.BoxSizer(wx.VERTICAL)
        izgara = wx.FlexGridSizer(cols=2, vgap=6, hgap=8)
        izgara.AddGrowableCol(1)

        def satir(etiket, olustur):
            izgara.Add(wx.StaticText(panel, label=etiket), 0, wx.ALIGN_CENTER_VERTICAL)
            denetim = olustur()
            izgara.Add(denetim, 1, wx.EXPAND)
            return denetim

        self._kimden = None
        if len(self._hesaplar) > 1:
            self._kimden = satir(_("&From:"), lambda: wx.Choice(panel, choices=[h.adres for h in self._hesaplar]))
            self._kimden.SetSelection(self._hesaplar.index(hesap))
        self._kime = satir(_("&To:"), lambda: wx.TextCtrl(panel, value=kime))
        self._bilgi = satir(_("&Cc:"), lambda: wx.TextCtrl(panel, value=bilgi))
        self._gizli = satir(_("&Bcc:"), lambda: wx.TextCtrl(panel, value=gizli))
        self._konu = satir(_("&Subject:"), lambda: wx.TextCtrl(panel, value=konu))
        dikey.Add(izgara, 0, wx.EXPAND | wx.ALL, 8)

        dikey.Add(wx.StaticText(panel, label=_("&Message:")), 0, wx.LEFT, 8)
        self._metin = wx.TextCtrl(panel, value=metin, style=wx.TE_MULTILINE | wx.TE_RICH2)
        dikey.Add(self._metin, 1, wx.EXPAND | wx.ALL, 8)

        dikey.Add(wx.StaticText(panel, label=_("Attac&hments:")), 0, wx.LEFT, 8)
        self._ek_listesi = wx.ListBox(panel, size=(-1, 60))
        self._ek_listesi.Bind(wx.EVT_KEY_DOWN, self._ek_tusu)
        dikey.Add(self._ek_listesi, 0, wx.EXPAND | wx.ALL, 8)

        dugmeler = wx.BoxSizer(wx.HORIZONTAL)
        self._dugmeler = []
        for etiket, islev in (
            (_("A&dd attachment..."), self._ek_ekle),
            (_("&Remove attachment"), self._ek_kaldir),
            (_("Send (Ctrl+Enter)"), self._gonder),
            (_("Sa&ve as draft"), self._taslak_kaydet),
            (_("C&ancel"), self.Close),
        ):
            dugme = wx.Button(panel, label=etiket)
            dugme.Bind(wx.EVT_BUTTON, lambda olay, f=islev: f())
            dugmeler.Add(dugme, 0, wx.RIGHT, 6)
            self._dugmeler.append(dugme)
        dikey.Add(dugmeler, 0, wx.ALL, 8)
        panel.SetSizer(dikey)

        self._ekleri_goster()
        kisayollar(self, [
            (wx.ACCEL_CTRL, wx.WXK_RETURN, self._gonder),
            (wx.ACCEL_CTRL, wx.WXK_NUMPAD_ENTER, self._gonder),
            (wx.ACCEL_CTRL, ord("S"), self._taslak_kaydet),
            (wx.ACCEL_NORMAL, wx.WXK_ESCAPE, self.Close),
        ])
        self.Bind(wx.EVT_CLOSE, self._kapaniyor)
        pencereyi_izle(self)
        self._kayitli = self._elle_kayitli = self._durum()
        self._zamanlayici = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda olay: self._otomatik_kaydet(), self._zamanlayici)
        self._zamanlayici.Start(OTOMATIK_KAYIT_MS)
        (self._metin if kime else self._kime).SetFocus()
        self._metin.SetInsertionPoint(0)

    # Durum

    def _hesap(self):
        return self._hesaplar[self._kimden.GetSelection()] if self._kimden else self._hesaplar[0]

    def _durum(self):
        return (
            self._kime.GetValue(), self._bilgi.GetValue(), self._gizli.GetValue(),
            self._konu.GetValue(), self._metin.GetValue(), [id(e) for e in self._ekler],
        )

    def _mesgul_yap(self, mesgul):
        self._mesgul = mesgul
        for dugme in self._dugmeler:
            dugme.Enable(not mesgul)

    # Ekler

    def _ekleri_goster(self):
        self._ek_listesi.Set(["%s, %s" % (e.ad, boyut_yaz(e.boyut)) for e in self._ekler])
        if self._ekler:
            self._ek_listesi.SetSelection(0)

    def _ek_ekle(self):
        with wx.FileDialog(self, _("Select files to attach"),
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_MULTIPLE) as pencere:
            if pencere.ShowModal() != wx.ID_OK:
                return
            yollar = pencere.GetPaths()
        try:
            yeni = [Ek.dosyadan(yol) for yol in yollar]
        except OSError:
            hata_goster(_("The selected file could not be read."), self)
            return
        self._ekler += yeni
        self._ekleri_goster()
        ui.message(_("Files added: {sayi}").format(sayi=len(yeni)))

    def _ek_kaldir(self):
        sira = self._ek_listesi.GetSelection()
        if sira == wx.NOT_FOUND:
            ui.message(_("No attachment to remove"))
            return
        ek = self._ekler.pop(sira)
        self._ekleri_goster()
        ui.message(_("{ad} removed").format(ad=ek.ad))

    def _ek_tusu(self, olay):
        if olay.GetKeyCode() == wx.WXK_DELETE:
            self._ek_kaldir()
        else:
            olay.Skip()

    # Gönderme ve kaydetme

    def _hazirla(self, taslak):
        """Alanları ana iş parçacığında okur; iletiyi arka planda üretecek işlevi döndürür."""
        alanlar = self._durum()[:5]
        ekler = list(self._ekler)
        return lambda: ileti_olustur(*alanlar, ekler=ekler, yanitlanan=self._yanitlanan, taslak=taslak)

    def _konusma_kimligi(self, hesap):
        # Konuşma kimliği yalnızca ait olduğu hesapta geçerlidir.
        return self._konusma if hesap is self._ilk_hesap else None

    def _ertele(self, is_):
        """Otomatik kayıt sürüyorsa işi bitimine bırakır; taslak iki kez oluşmasın."""
        if self._otomatik_suruyor:
            self._sonra = is_
        return self._otomatik_suruyor

    def _gonder(self):
        if self._mesgul or self._ertele(self._gonder):
            return
        if not self._konu.GetValue().strip():
            if soru(_("The subject is empty. Send anyway?"), self) != wx.YES:
                self._konu.SetFocus()
                return
        hesap = self._hesap()
        hazirla = self._hazirla(False)
        konusma = self._konusma_kimligi(hesap)
        taslak, taslak_hesabi = self._taslak, self._taslak_hesabi

        def calis():
            uyari = hesap.gonder(hazirla(), konusma)
            if taslak:
                try:
                    taslak_hesabi.taslak_sil(taslak)
                except PostaHatasi:
                    pass  # E-posta gitti; kalan taslak hata gibi gösterilmemeli.
            return uyari

        def tamam(uyari):
            if uyari:
                hata_goster(_("The email was sent, but there was a problem. {uyari}").format(uyari=uyari), self)
            else:
                ui.message(_("Email sent"))
            self._bitir()

        self._mesgul_yap(True)
        ui.message(_("Sending"))
        arka_plan(self, calis, tamam, self._hata)

    def _taslak_kaydet(self, kapat=False):
        if self._mesgul or self._ertele(lambda: self._taslak_kaydet(kapat)):
            return
        calis, uygula = self._taslak_isi()

        def tamam(kimlik):
            uygula(kimlik)
            self._elle_kayitli = self._kayitli
            self._otomatik_taslak = False
            self._mesgul_yap(False)
            ui.message(_("Draft saved"))
            if kapat:
                self._bitir()

        self._mesgul_yap(True)
        arka_plan(self, calis, tamam, self._hata)

    def _otomatik_kaydet(self):
        """Değişiklikleri sessizce taslaklara yazar; odağı ve düğmeleri etkilemez."""
        if self._mesgul or self._otomatik_suruyor or self._durum() == self._kayitli:
            return
        if sum(e.boyut for e in self._ekler) > OTOMATIK_KAYIT_EK_SINIRI:
            return
        calis, uygula = self._taslak_isi()
        ilk = self._taslak is None

        def bitti():
            self._otomatik_suruyor = False
            sonra, self._sonra = self._sonra, None
            if sonra:
                sonra()

        def tamam(kimlik):
            uygula(kimlik)
            self._otomatik_taslak = self._otomatik_taslak or ilk
            self._otomatik_uyarildi = False
            bitti()

        def hata(e):
            if not self._otomatik_uyarildi:
                self._otomatik_uyarildi = True
                ui.message(_("The draft could not be saved automatically"))
            bitti()

        self._otomatik_suruyor = True
        arka_plan(self, calis, tamam, hata)

    def _taslak_isi(self):
        """(arka plan işi, sonucu uygulayan işlev) döndürür."""
        hesap = self._hesap()
        hazirla = self._hazirla(True)
        konusma = self._konusma_kimligi(hesap)
        durum = self._durum()
        eski, eski_hesap = self._taslak, self._taslak_hesabi

        def calis():
            ham = hazirla()
            yeni = hesap.taslak_kaydet(ham, konusma, eski if eski_hesap is hesap else None)
            if eski and eski_hesap is not hesap:
                eski_hesap.taslak_sil(eski)
            return yeni

        def uygula(kimlik):
            self._taslak, self._taslak_hesabi = kimlik, hesap
            self._kayitli = durum

        return calis, uygula

    def _hata(self, e):
        self._mesgul_yap(False)
        hata_goster(hata_metni(e), self)

    # Kapanış

    def _bitir(self):
        self._zamanlayici.Stop()
        if self._bitince:
            self._bitince()
        self.Destroy()

    def _kapaniyor(self, olay):
        if self._mesgul:
            ui.message(_("Operation in progress, please wait"))
            if olay.CanVeto():
                olay.Veto()
                return
        if olay.CanVeto() and self._ertele(self.Close):
            olay.Veto()
            return
        if olay.CanVeto() and self._durum() != self._elle_kayitli:
            yanit = soru(_("Save what you have written as a draft?"), self,
                         wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION)
            if yanit != wx.NO:
                olay.Veto()
                if yanit == wx.YES:
                    self._taslak_kaydet(kapat=True)
                return
            if self._otomatik_taslak:
                taslak, hesap = self._taslak, self._taslak_hesabi
                arka_plan(gui.mainFrame, lambda: hesap.taslak_sil(taslak), None, lambda e: None)
        self._bitir()


def _goster(pencere):
    pencere.Show()
    pencere.Raise()


def _imzali(depo, devam=""):
    imza = depo.ayar("imza").strip()
    metin = "\n\n" + imza if imza else ""
    return metin + ("\n\n" + devam if devam else "")


def yeni(yonetici, hesap, kime="", bitince=None):
    _goster(YazmaPenceresi(yonetici.liste, hesap, kime=kime, metin=_imzali(yonetici.depo), bitince=bitince))


def yanitla(yonetici, ileti, tumu=False, bitince=None):
    hesap = ileti.ozet.hesap
    kime, bilgi = yanit_alicilari(ileti, hesap.adres, tumu)
    _goster(YazmaPenceresi(
        yonetici.liste, hesap, baslik=_("Reply"), kime=kime, bilgi=bilgi,
        konu=konu_on_eki(ileti.konu, "Re", ("re", "ynt", "yan", "cvp")),
        metin=_imzali(yonetici.depo, alinti(ileti)),
        yanitlanan=ileti, konusma=ileti.ozet.konusma, bitince=bitince,
    ))


def ilet(yonetici, ileti, bitince=None):
    _goster(YazmaPenceresi(
        yonetici.liste, ileti.ozet.hesap, baslik=_("Forward"),
        konu=konu_on_eki(ileti.konu, "Fwd", ("fwd", "fw", "ilt", "i̇lt")),
        metin=_imzali(yonetici.depo, iletilen_metin(ileti)),
        ekler=ileti.ekler, bitince=bitince,
    ))


def taslak_ac(yonetici, ileti, taslak, bitince=None):
    # Taslak bir yanıtsa konuşma bağlantısı kaydedip gönderirken korunur.
    yanitlanan = None
    if ileti.basvurular:
        from dataclasses import replace
        kimlikler = ileti.basvurular.split()
        yanitlanan = replace(ileti, ileti_kimligi=kimlikler[-1], basvurular=" ".join(kimlikler[:-1]))
    _goster(YazmaPenceresi(
        yonetici.liste, ileti.ozet.hesap, baslik=_("Draft"), kime=ileti.kime, bilgi=ileti.bilgi,
        gizli=ileti.gizli, konu=ileti.konu,
        # Düz metin varsa boş satırlar korunduğu için düzenlemede o kullanılır.
        metin=ileti.duz.replace("\r\n", "\n").rstrip() or ileti.metin,
        ekler=ileti.ekler, yanitlanan=yanitlanan, taslak=taslak, konusma=ileti.ozet.konusma,
        bitince=bitince,
    ))
