# -*- coding: utf-8 -*-
"""Pencerelerin ortak yardımcıları."""

import threading

import addonHandler
import gui.message
import wx
from logHandler import log

from .net import PostaHatasi

addonHandler.initTranslation()

BASLIK = _("E Mail")

# Eklenti kapatılırken yok edilecek açık pencereler.
_acik_pencereler = set()


def pencereyi_izle(pencere):
    _acik_pencereler.add(pencere)

    def kapandi(olay):
        if olay.GetEventObject() is pencere:
            _acik_pencereler.discard(pencere)
        olay.Skip()

    pencere.Bind(wx.EVT_WINDOW_DESTROY, kapandi)


def pencereleri_kapat():
    for pencere in list(_acik_pencereler):
        if pencere:
            pencere.Destroy()
    _acik_pencereler.clear()


def hata_metni(e):
    if isinstance(e, PostaHatasi):
        return str(e)
    log.error("E Mail: beklenmeyen hata", exc_info=(type(e), e, e.__traceback__))
    return _("An unexpected error occurred. See the NVDA log for details.")


def soru(metin, pencere, stil=wx.YES_NO | wx.ICON_QUESTION):
    return gui.message.messageBox(metin, BASLIK, stil, pencere)


def hata_goster(metin, pencere):
    gui.message.messageBox(metin, BASLIK, wx.OK | wx.ICON_ERROR, pencere)


def arka_plan(pencere, is_, tamam=None, hata=None):
    """is_'i ayrı iş parçacığında çalıştırır, sonucu ana iş parçacığında bildirir.

    Pencere bu arada kapandıysa sonuç yok sayılır.
    """
    def bitir(islev, deger):
        if pencere:
            islev(deger)

    def varsayilan_hata(e):
        hata_goster(hata_metni(e), pencere)

    def calis():
        try:
            sonuc = is_()
        except Exception as e:
            wx.CallAfter(bitir, hata or varsayilan_hata, e)
        else:
            if tamam:
                wx.CallAfter(bitir, tamam, sonuc)

    threading.Thread(target=calis, name="eMail", daemon=True).start()


def kisayollar(pencere, liste):
    """(değiştirici, tuş, işlev) listesini pencere kısayolu yapar."""
    girdiler = []
    for degistirici, tus, islev in liste:
        kimlik = wx.NewIdRef()
        pencere.Bind(wx.EVT_MENU, lambda olay, f=islev: f(), id=kimlik)
        girdiler.append((degistirici, tus, kimlik))
    pencere.SetAcceleratorTable(wx.AcceleratorTable(girdiler))
