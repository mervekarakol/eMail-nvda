# -*- coding: utf-8 -*-
# Telif hakkı (C) 2026 Merve Karakol
# GNU Genel Kamu Lisansı (GPL) sürüm 2 ile lisanslanmıştır. Ayrıntılar: LICENSE.txt
"""E Mail: NVDA için sade ve erişilebilir e-posta eklentisi."""

import os

import addonHandler
import globalPluginHandler
import globalVars
import gui
import ui
import wx
from logHandler import log
from NVDAState import WritePaths
from scriptHandler import script

addonHandler.initTranslation()


class _EMail(globalPluginHandler.GlobalPlugin):
    scriptCategory = _("E Mail")

    def __init__(self):
        super().__init__()
        from .accounts import Hesaplar
        from .notifier import Bildirimci
        from .storage import Depo
        self._pencere = None
        self._yonetici = Hesaplar(Depo(os.path.join(WritePaths.configDir, "ePosta")))
        self._bildirimci = Bildirimci(self._yonetici)
        self._bildirimci.baslat()
        self._menu = gui.mainFrame.sysTrayIcon.toolsMenu
        self._madde = self._menu.Append(wx.ID_ANY, _("&E Mail"))
        gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, lambda olay: self._ac(), self._madde)

    def terminate(self):
        from .common import pencereleri_kapat
        self._bildirimci.durdur()
        pencereleri_kapat()
        try:
            self._menu.Remove(self._madde)
        except RuntimeError:
            pass  # NVDA kapanırken menü önce yok edilmiş olabilir.
        super().terminate()

    @script(
        description=_("Opens the E Mail window"),
        gesture="kb:NVDA+shift+.",
    )
    def script_ac(self, gesture):
        wx.CallAfter(self._ac)

    def _ac(self):
        if self._pencere:
            if self._pencere.IsIconized():
                self._pencere.Iconize(False)
            self._pencere.Raise()
            return
        try:
            from .main_window import AnaPencere
            gui.mainFrame.prePopup()
            try:
                self._pencere = AnaPencere(self._yonetici)
                self._pencere.Show()
                self._pencere.Raise()
            finally:
                gui.mainFrame.postPopup()
        except Exception:
            log.error("E Mail: pencere açılamadı", exc_info=True)
            ui.message(_("E Mail could not be opened. See the NVDA log for details."))
            return
        wx.CallAfter(self._pencere.baslat)


# Kilit ekranı gibi güvenli ekranlarda e-postalara erişim olmamalıdır.
GlobalPlugin = globalPluginHandler.GlobalPlugin if globalVars.appArgs.secure else _EMail
