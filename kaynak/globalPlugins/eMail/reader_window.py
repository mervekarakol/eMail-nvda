# -*- coding: utf-8 -*-
"""E-postayı web sayfası gibi gösteren okuma penceresi."""

import os
import urllib.parse

import addonHandler
import gui
import ui
import wx
import wx.html2
from logHandler import log

from . import compose_window
from .common import BASLIK, arka_plan, kisayollar, pencereyi_izle
from .messages import ekleri_kaydet, ileti_sayfasi

addonHandler.initTranslation()


class OkumaPenceresi(wx.Frame):
    def __init__(self, yonetici, ileti):
        super().__init__(
            gui.mainFrame, title="%s - %s" % (ileti.konu or _("(No subject)"), BASLIK), size=(900, 700))
        self._yonetici = yonetici
        self._ileti = ileti
        self._yuklendi = False

        panel = wx.Panel(self)
        dikey = wx.BoxSizer(wx.VERTICAL)
        self._web = wx.html2.WebView.New(panel)
        self._web.Bind(wx.html2.EVT_WEBVIEW_NAVIGATING, self._gidiliyor)
        self._web.Bind(wx.html2.EVT_WEBVIEW_NEWWINDOW, self._gidiliyor)
        self._web.Bind(wx.html2.EVT_WEBVIEW_LOADED, self._sayfa_yuklendi)
        dikey.Add(self._web, 1, wx.EXPAND)

        dugmeler = wx.BoxSizer(wx.HORIZONTAL)
        liste = [
            (_("&Reply"), self._yanitla),
            (_("Reply &all"), self._tumunu_yanitla),
            (_("&Forward"), self._ilet),
        ]
        if ileti.ekler:
            liste.append((_("&Save attachments..."), self._ekleri_kaydet))
        liste.append((_("&Close"), self.Close))
        for etiket, islev in liste:
            dugme = wx.Button(panel, label=etiket)
            dugme.Bind(wx.EVT_BUTTON, lambda olay, f=islev: f())
            dugmeler.Add(dugme, 0, wx.ALL, 6)
        dikey.Add(dugmeler)
        panel.SetSizer(dikey)

        kisayollar(self, [
            (wx.ACCEL_CTRL, ord("R"), self._yanitla),
            (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("R"), self._tumunu_yanitla),
            (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("F"), self._ilet),
            (wx.ACCEL_NORMAL, wx.WXK_ESCAPE, self.Close),
        ])
        pencereyi_izle(self)
        self._web.SetPage(ileti_sayfasi(ileti), "")

    def _sayfa_yuklendi(self, olay):
        if not self._yuklendi:
            self._yuklendi = True
            self._web.SetFocus()

    def _gidiliyor(self, olay):
        """Bağlantıları pencere içinde değil, varsayılan tarayıcıda açar."""
        adres = olay.GetURL()
        if olay.GetEventType() == wx.html2.wxEVT_WEBVIEW_NAVIGATING and (
            not adres or adres == "about:blank" or not self._yuklendi
        ):
            return
        olay.Veto()
        wx.CallAfter(self._baglanti_ac, adres)

    def _baglanti_ac(self, adres):
        parca = urllib.parse.urlsplit(adres)
        if parca.scheme == "mailto":
            compose_window.yeni(self._yonetici, self._ileti.ozet.hesap, kime=urllib.parse.unquote(parca.path))
        elif parca.scheme in ("http", "https"):
            try:
                os.startfile(adres)
            except OSError:
                log.error("E Mail: bağlantı açılamadı", exc_info=True)
                ui.message(_("The link could not be opened"))

    def _yanitla(self):
        compose_window.yanitla(self._yonetici, self._ileti)

    def _tumunu_yanitla(self):
        compose_window.yanitla(self._yonetici, self._ileti, tumu=True)

    def _ilet(self):
        compose_window.ilet(self._yonetici, self._ileti)

    def _ekleri_kaydet(self):
        ekleri_sor_ve_kaydet(self, self._ileti)


def ekleri_sor_ve_kaydet(pencere, ileti):
    if not ileti.ekler:
        ui.message(_("This email has no attachments"))
        return
    with wx.DirDialog(pencere, _("Select the folder where the attachments will be saved")) as secim:
        if secim.ShowModal() != wx.ID_OK:
            return
        klasor = secim.GetPath()
    ui.message(_("Downloading attachments"))
    arka_plan(
        pencere,
        lambda: ekleri_kaydet(ileti.ekler, klasor),
        lambda _sonuc: ui.message(_("Attachments saved: {sayi}").format(sayi=len(ileti.ekler))),
    )


def ac(yonetici, ileti):
    pencere = OkumaPenceresi(yonetici, ileti)
    pencere.Show()
    pencere.Raise()
