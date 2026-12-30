# -*- coding: utf-8 -*-
"""Ana pencere: klasör ağacı, e-posta listesi ve e-posta metni."""

import addonHandler
import gui
import ui
import wx

from . import compose_window, dialogs, reader_window
from .accounts import listele
from .common import BASLIK, arka_plan, hata_goster, hata_metni, pencereyi_izle, soru
from .gmail import COP, GELEN, GONDERILEN, TASLAK, Klasor
from .messages import kisa_ad, tarih_yaz

addonHandler.initTranslation()

TUM_GELENLER = _("All inboxes")
ONBELLEK_SINIRI = 50


class _Liste(wx.ListCtrl):
    """Satırları doğrudan e-posta özetlerinden okuyan sanal liste."""

    def __init__(self, ebeveyn):
        super().__init__(ebeveyn, style=wx.LC_REPORT | wx.LC_VIRTUAL)
        self.ozetler = []
        self.alici_goster = False
        for sira, (ad, genislik) in enumerate((
            (_("Status"), 90), (_("Person"), 200), (_("Subject"), 350),
            (_("Date"), 130), (_("Attachment"), 60), (_("Account"), 200),
        )):
            self.InsertColumn(sira, ad, width=genislik)

    def OnGetItemText(self, satir, sutun):
        if not 0 <= satir < len(self.ozetler):
            return ""
        o = self.ozetler[satir]
        if sutun == 0:
            return _("Unread") if o.okunmadi else ""
        if sutun == 1:
            return kisa_ad(o.kime if self.alici_goster else o.kimden)
        if sutun == 2:
            return o.konu or _("(No subject)")
        if sutun == 3:
            return tarih_yaz(o.zaman)
        if sutun == 4:
            return _("Has attachment") if o.ek_var else ""
        return o.hesap.adres if self.coklu else ""

    coklu = False

    def satir_metni(self, satir):
        hucreler = (self.OnGetItemText(satir, i) for i in range(self.GetColumnCount()))
        return ", ".join(h for h in hucreler if h)

    def secilenler(self):
        sonuc, sira = [], self.GetFirstSelected()
        while sira != -1:
            sonuc.append(self.ozetler[sira])
            sira = self.GetNextSelected(sira)
        return sonuc

    def odaklan(self, sira):
        """Yalnızca verilen satırı seçer ve odaklar."""
        for i in list(self._secili_siralar()):
            self.Select(i, False)
        if 0 <= sira < len(self.ozetler):
            self.Select(sira)
            self.Focus(sira)

    def _secili_siralar(self):
        sira = self.GetFirstSelected()
        while sira != -1:
            yield sira
            sira = self.GetNextSelected(sira)


class AnaPencere(wx.Frame):
    def __init__(self, yonetici):
        super().__init__(gui.mainFrame, title=BASLIK, size=(1100, 700))
        self._yonetici = yonetici
        self._klasor = Klasor(GELEN, TUM_GELENLER)
        self._klasor_hesabi = None  # None: bütün hesaplar
        self._arama = None
        self._sayfalar = {}
        self._nesil = 0
        self._onbellek = {}
        self._gosterilen = None
        self._metin_bekleniyor = False
        self._agac_kuruluyor = False
        self._son_silme = None  # {"bekleyen": sayı, "geri": [(hesap, bilgi)]}

        self._menuyu_kur()
        self._denetimleri_kur()
        self._klasor_zamanlayici = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda olay: self._listeyi_yukle(duyur=True), self._klasor_zamanlayici)
        self._metin_zamanlayici = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda olay: self._metni_yukle(), self._metin_zamanlayici)
        self.Bind(wx.EVT_CLOSE, self._kapaniyor)
        pencereyi_izle(self)
        self._agaci_kur()

    # Kurulum

    def _menuyu_kur(self):
        cubuk = wx.MenuBar()

        def menu(baslik, ogeler):
            m = wx.Menu()
            for oge in ogeler:
                if oge is None:
                    m.AppendSeparator()
                    continue
                etiket, islev = oge
                madde = m.Append(wx.ID_ANY, etiket)
                self.Bind(wx.EVT_MENU, lambda olay, f=islev: f(), madde)
            cubuk.Append(m, baslik)

        menu(_("&Email"), [
            (_("&New email") + "\tCtrl+N", self._yeni),
            (_("&Reply") + "\tCtrl+R", self._yanitla),
            (_("Reply &all") + "\tCtrl+Shift+R", lambda: self._yanitla(True)),
            (_("&Forward") + "\tCtrl+Shift+F", self._ilet),
            None,
            (_("Mark as read &or unread") + "\tCtrl+U", self._okundu_degistir),
            (_("&Save attachments...") + "\tCtrl+S", self._ekleri_kaydet),
            (_("&Move to trash (Delete)"), self._sil),
            (_("&Undo delete") + "\tCtrl+Z", self._geri_al),
            None,
            (_("&Close") + "\tAlt+F4", self.Close),
        ])
        menu(_("&List"), [
            (_("&Search...") + "\tCtrl+F", self._ara),
            (_("&Refresh") + "\tF5", self._yenile),
            (_("&Load older emails") + "\tShift+F5", self._daha_eski),
        ])
        menu(_("&Accounts"), [
            (_("&Add account..."), self.hesap_ekle),
            (_("&Remove account..."), self._hesap_kaldir),
            (_("&Change Google registration file..."), self._google_kaydi),
        ])
        menu(_("&More"), [
            (_("&Settings..."), self._ayarlar),
            (_("&User guide") + "\tF1", lambda: dialogs.kilavuzu_ac(self)),
        ])
        self.SetMenuBar(cubuk)

    def _denetimleri_kur(self):
        panel = wx.Panel(self)
        yatay = wx.BoxSizer(wx.HORIZONTAL)

        sol = wx.BoxSizer(wx.VERTICAL)
        sol.Add(wx.StaticText(panel, label=_("Folders")))
        self._agac = wx.TreeCtrl(
            panel, size=(260, -1),
            style=wx.TR_HAS_BUTTONS | wx.TR_LINES_AT_ROOT | wx.TR_HIDE_ROOT | wx.TR_SINGLE)
        sol.Add(self._agac, 1, wx.EXPAND)
        yatay.Add(sol, 0, wx.EXPAND | wx.ALL, 4)

        sag = wx.BoxSizer(wx.VERTICAL)
        sag.Add(wx.StaticText(panel, label=_("Emails")))
        self._liste = _Liste(panel)
        sag.Add(self._liste, 1, wx.EXPAND)
        sag.Add(wx.StaticText(panel, label=_("Email text")))
        self._metin = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2)
        sag.Add(self._metin, 1, wx.EXPAND)
        yatay.Add(sag, 1, wx.EXPAND | wx.ALL, 4)
        panel.SetSizer(yatay)

        self._agac.Bind(wx.EVT_TREE_SEL_CHANGED, self._klasor_secildi)
        self._agac.Bind(wx.EVT_TREE_ITEM_ACTIVATED, lambda olay: self._liste.SetFocus())
        self._liste.Bind(wx.EVT_LIST_ITEM_FOCUSED, self._satir_odaklandi)
        self._liste.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda olay: self._ac())
        self._liste.Bind(wx.EVT_KEY_DOWN, self._liste_tusu)
        self._metin.Bind(wx.EVT_SET_FOCUS, self._metne_girildi)
        self.Bind(wx.EVT_CHAR_HOOK, self._tus)

    def baslat(self):
        """Pencere gösterildikten sonra bir kez çağrılır."""
        if self._yonetici.liste:
            self._liste.SetFocus()
            self._klasorleri_yukle()
            self._listeyi_yukle(ilk=True)
        elif soru(_("You have not added an account yet. Would you like to add one now?"), self) == wx.YES:
            self.hesap_ekle()

    # Klasör ağacı

    def _agaci_kur(self):
        self._agac_kuruluyor = True
        try:
            self._agac.DeleteAllItems()
            kok = self._agac.AddRoot("")
            tumu = self._agac.AppendItem(kok, TUM_GELENLER, data=(None, Klasor(GELEN, TUM_GELENLER)))
            self._hesap_dugumleri = {}
            for hesap in self._yonetici.liste:
                self._hesap_dugumleri[hesap.adres] = self._agac.AppendItem(
                    kok, hesap.adres, data=(hesap, Klasor(GELEN, _("Inbox"))))
            self._agac.SelectItem(tumu)
        finally:
            self._agac_kuruluyor = False
        self._klasor_hesabi, self._klasor = None, Klasor(GELEN, TUM_GELENLER)

    def _klasorleri_yukle(self):
        for hesap in self._yonetici.liste:
            # Hata iletisini liste yüklemesi verir; ikinci kez gösterme.
            arka_plan(self, hesap.klasorler, lambda k, h=hesap: self._klasorleri_goster(h, k), lambda e: None)

    def _klasorleri_goster(self, hesap, klasorler):
        dugum = self._hesap_dugumleri.get(hesap.adres)
        if dugum is None or hesap not in self._yonetici.liste:
            return
        eskiler = []
        cocuk, cerez = self._agac.GetFirstChild(dugum)
        while cocuk.IsOk():
            eskiler.append(cocuk)
            cocuk, cerez = self._agac.GetNextChild(dugum, cerez)

        def ad(k):
            if k.okunmamis:
                return _("{ad}, unread: {sayi}").format(ad=k.ad, sayi=k.okunmamis)
            return k.ad

        if [self._agac.GetItemData(c)[1].kimlik for c in eskiler] == [k.kimlik for k in klasorler]:
            for cocuk, k in zip(eskiler, klasorler):
                if self._agac.GetItemText(cocuk) != ad(k):
                    self._agac.SetItemText(cocuk, ad(k))
                self._agac.SetItemData(cocuk, (hesap, k))
            return
        self._agac_kuruluyor = True
        try:
            secili = self._agac.GetSelection()
            icerideydi = secili.IsOk() and self._agac.GetItemParent(secili) == dugum
            if icerideydi:
                self._agac.SelectItem(dugum)
            self._agac.DeleteChildren(dugum)
            for k in klasorler:
                yeni = self._agac.AppendItem(dugum, ad(k), data=(hesap, k))
                if icerideydi and k.kimlik == self._klasor.kimlik:
                    self._agac.SelectItem(yeni)
        finally:
            self._agac_kuruluyor = False

    def _klasor_secildi(self, olay):
        oge = olay.GetItem()
        # Pencere yok edilirken de seçim olayı gelir.
        if not self._agac or self._agac_kuruluyor or not oge.IsOk() or self._agac.GetItemData(oge) is None:
            return
        self._klasor_hesabi, self._klasor = self._agac.GetItemData(oge)
        self._arama = None
        # Ok tuşuyla hızlı geçişte her klasör için ağa çıkma.
        self._nesil += 1
        self._klasor_zamanlayici.StartOnce(400)

    # E-posta listesi

    def _aktif_hesaplar(self):
        return [self._klasor_hesabi] if self._klasor_hesabi else list(self._yonetici.liste)

    def _listeyi_yukle(self, ilk=False, duyur=False, koru=False):
        self._klasor_zamanlayici.Stop()
        hesaplar = self._aktif_hesaplar()
        if not hesaplar:
            return
        self._nesil += 1
        nesil = self._nesil
        # Aramada klasör değil, hesabın tamamı taranır.
        klasor = "" if self._arama else self._klasor.kimlik
        sayi, arama = self._yonetici.depo.ayar("eposta_sayisi"), self._arama
        if ilk:
            ui.message(_("Loading"))

        def tamam(sonuc):
            if nesil != self._nesil:
                return
            ozetler, self._sayfalar, hatalar = sonuc
            sira = self._liste.GetFocusedItem()
            odak = self._liste.ozetler[sira].kimlik if koru and 0 <= sira < len(self._liste.ozetler) else None
            self._listeyi_goster(ozetler, odak)
            self._basligi_yaz()
            if duyur or not ozetler:
                ui.message(self._ozet_metni())
            self._hatalari_goster(hatalar)

        arka_plan(self, lambda: listele(hesaplar, klasor, sayi, arama=arama), tamam)

    def _listeyi_goster(self, ozetler, odak=None):
        liste = self._liste
        liste.odaklan(-1)
        liste.ozetler = ozetler
        liste.coklu = self._klasor_hesabi is None and len(self._yonetici.liste) > 1
        liste.alici_goster = not self._arama and self._klasor.kimlik in (GONDERILEN, TASLAK)
        liste.SetItemCount(len(ozetler))
        if ozetler:
            liste.RefreshItems(0, len(ozetler) - 1)
            sira = next((i for i, o in enumerate(ozetler) if o.kimlik == odak), 0)
            liste.odaklan(sira)
            self._satir_degisti()
        else:
            self._metni_bosalt()

    def _ozet_metni(self):
        ad = _("Search results") if self._arama else self._klasor.ad
        if not self._liste.ozetler:
            return _("{ad}, no emails").format(ad=ad)
        return _("{ad}, emails: {sayi}").format(ad=ad, sayi=len(self._liste.ozetler))

    def _basligi_yaz(self):
        ad = _("Search: {metin}").format(metin=self._arama) if self._arama else self._klasor.ad
        if self._klasor_hesabi:
            ad += " - " + self._klasor_hesabi.adres
        self.SetTitle("%s - %s" % (ad, BASLIK))

    def _hatalari_goster(self, hatalar):
        if hatalar:
            hata_goster("\n".join("%s: %s" % (h.adres, hata_metni(e)) for h, e in hatalar), self)

    def _yenile(self):
        if not self._yonetici.liste:
            ui.message(_("No accounts added"))
            return
        ui.message(_("Refreshing"))
        self._klasorleri_yukle()
        self._listeyi_yukle(duyur=True, koru=True)

    def _daha_eski(self):
        if not self._sayfalar:
            ui.message(_("No older emails"))
            return
        nesil, hesaplar, sayfalar = self._nesil, self._aktif_hesaplar(), self._sayfalar
        klasor = "" if self._arama else self._klasor.kimlik
        sayi, arama = self._yonetici.depo.ayar("eposta_sayisi"), self._arama
        self._sayfalar = {}  # Aynı sayfa iki kez istenmesin.

        def tamam(sonuc):
            if nesil != self._nesil:
                return
            yeni, sonraki, hatalar = sonuc
            for hesap, _e in hatalar:
                sonraki[hesap.adres] = sayfalar[hesap.adres]
            self._sayfalar = sonraki
            liste = self._liste
            sira = liste.GetFocusedItem()
            odak = liste.ozetler[sira].kimlik if 0 <= sira < len(liste.ozetler) else None
            var_olan = {(o.hesap.adres, o.kimlik) for o in liste.ozetler}
            yeni = [o for o in yeni if (o.hesap.adres, o.kimlik) not in var_olan]
            self._listeyi_goster(sorted(liste.ozetler + yeni, key=lambda o: o.zaman, reverse=True), odak)
            ui.message(_("Older emails added: {sayi}").format(sayi=len(yeni)))
            self._hatalari_goster(hatalar)

        ui.message(_("Loading"))
        arka_plan(self, lambda: listele(hesaplar, klasor, sayi, sayfalar, arama), tamam)

    def _ara(self):
        if not self._yonetici.liste:
            ui.message(_("No accounts added"))
            return
        nerede = self._klasor_hesabi.adres if self._klasor_hesabi else _("all accounts")
        with wx.TextEntryDialog(
            self, _("Person, subject or word to search for ({nerede}):").format(nerede=nerede),
            _("Search"), self._arama or "",
        ) as pencere:
            if pencere.ShowModal() != wx.ID_OK or not pencere.GetValue().strip():
                return
            self._arama = pencere.GetValue().strip()
        self._liste.SetFocus()
        ui.message(_("Searching"))
        self._listeyi_yukle(duyur=True)

    # E-posta metni

    def _odaktaki(self):
        sira = self._liste.GetFocusedItem()
        return self._liste.ozetler[sira] if 0 <= sira < len(self._liste.ozetler) else None

    def _satir_odaklandi(self, olay):
        self._satir_degisti()
        olay.Skip()

    def _satir_degisti(self):
        ozet = self._odaktaki()
        if ozet is self._gosterilen:
            return
        self._metni_bosalt()
        if ozet:
            self._metin_zamanlayici.StartOnce(700)

    def _metni_bosalt(self):
        self._metin_zamanlayici.Stop()
        self._gosterilen = None
        self._metin_bekleniyor = False
        self._metin.ChangeValue("")

    def _metni_yukle(self):
        self._metin_zamanlayici.Stop()
        ozet = self._odaktaki()
        if ozet is None or ozet is self._gosterilen or self._metin_bekleniyor:
            return
        self._metin_bekleniyor = True

        def goster(ileti):
            if ozet is not self._odaktaki():
                return
            self._metin_bekleniyor = False
            self._gosterilen = ozet
            ust = _("From: {kimden}\nTo: {kime}\nSubject: {konu}\n").format(
                kimden=ileti.kimden, kime=ileti.kime, konu=ileti.konu)
            if ileti.ekler:
                ust += _("Attachments: {ekler}\n").format(ekler=", ".join(e.ad for e in ileti.ekler))
            self._metin.ChangeValue(ust + "\n" + (ileti.metin or _("(No text)")))
            # İmleç, üst bilgiler yukarıda kalacak biçimde metnin başında dursun.
            # Windows konumları UTF-16 birimiyle sayar (emoji iki birimdir).
            self._metin.SetInsertionPoint(len((ust + "\n").encode("utf-16-le")) // 2)
            if self.FindFocus() is self._metin:
                ui.message(_("Email loaded"))
                self._okundu_isaretle(ozet)

        def hata(e):
            if ozet is not self._odaktaki():
                return
            self._metin_bekleniyor = False
            self._metin.ChangeValue(hata_metni(e))
            if self.FindFocus() is self._metin:
                ui.message(hata_metni(e))

        self._ileti_ile(ozet, goster, hata)

    def _metne_girildi(self, olay):
        olay.Skip()
        ozet = self._odaktaki()
        if ozet is None:
            return
        if ozet is self._gosterilen:
            self._okundu_isaretle(ozet)
        else:
            ui.message(_("Loading"))
            self._metni_yukle()

    def _ileti_ile(self, ozet, islev, hata=None):
        """E-postanın tamamını (gerekirse indirip) islev'e verir."""
        anahtar = (ozet.hesap.adres, ozet.kimlik)
        if anahtar in self._onbellek:
            islev(self._onbellek[anahtar])
            return

        def tamam(ileti):
            while len(self._onbellek) >= ONBELLEK_SINIRI:
                del self._onbellek[next(iter(self._onbellek))]
            self._onbellek[anahtar] = ileti
            islev(ileti)

        arka_plan(self, lambda: ozet.hesap.ac(ozet), tamam, hata)

    # E-posta işlemleri

    def _secili(self):
        ozet = self._odaktaki()
        if ozet is None:
            ui.message(_("No email selected"))
        return ozet

    def _yeni(self):
        if not self._yonetici.liste:
            ui.message(_("Add an account first"))
            return
        ozet = self._odaktaki()
        hesap = self._klasor_hesabi or (ozet.hesap if ozet else self._yonetici.liste[0])
        compose_window.yeni(self._yonetici, hesap)

    def _yanitla(self, tumu=False):
        ozet = self._secili()
        if ozet:
            self._ileti_ile(ozet, lambda ileti: compose_window.yanitla(self._yonetici, ileti, tumu))

    def _ilet(self):
        ozet = self._secili()
        if ozet:
            self._ileti_ile(ozet, lambda ileti: compose_window.ilet(self._yonetici, ileti))

    def _ekleri_kaydet(self):
        ozet = self._secili()
        if ozet:
            self._ileti_ile(ozet, lambda ileti: reader_window.ekleri_sor_ve_kaydet(self, ileti))

    def _ac(self):
        ozet = self._secili()
        if ozet is None:
            return
        if self._klasor.kimlik == TASLAK and not self._arama:
            ui.message(_("Opening draft"))
            arka_plan(
                self,
                lambda: (ozet.hesap.ac(ozet), ozet.hesap.taslak_kimligi(ozet)),
                lambda sonuc: compose_window.taslak_ac(self._yonetici, *sonuc, bitince=self._taslak_bitti),
            )
            return

        def goster(ileti):
            reader_window.ac(self._yonetici, ileti)
            self._okundu_isaretle(ozet)

        if (ozet.hesap.adres, ozet.kimlik) not in self._onbellek:
            ui.message(_("Opening"))
        self._ileti_ile(ozet, goster)

    def _taslak_bitti(self):
        if self and self._klasor.kimlik == TASLAK and not self._arama:
            self._listeyi_yukle(koru=True)

    def _satiri_tazele(self, ozet):
        for i, o in enumerate(self._liste.ozetler):
            if o is ozet:
                self._liste.RefreshItem(i)

    def _okundu_uygula(self, ozetler, okundu):
        """Durumu hemen gösterir, sunucuya arka planda yazar; olmazsa geri alır."""
        for o in ozetler:
            o.okunmadi = not okundu
            self._satiri_tazele(o)

        def hata(e, hesap_ozetleri):
            for o in hesap_ozetleri:
                o.okunmadi = okundu
                self._satiri_tazele(o)
            ui.message(hata_metni(e))

        for hesap, grup in _hesaba_gore(ozetler):
            arka_plan(self, lambda h=hesap, g=grup: h.okundu_yap(g, okundu), None, lambda e, g=grup: hata(e, g))

    def _okundu_isaretle(self, ozet):
        if ozet.okunmadi:
            self._okundu_uygula([ozet], True)

    def _okundu_degistir(self):
        secilenler = self._liste.secilenler()
        if not secilenler:
            ui.message(_("No email selected"))
            return
        okundu = any(o.okunmadi for o in secilenler)
        self._okundu_uygula(secilenler, okundu)
        ui.message(_("Marked as read") if okundu else _("Marked as unread"))

    def _sil(self):
        secilenler = self._liste.secilenler()
        if not secilenler:
            ui.message(_("No email selected"))
            return
        if self._klasor.kimlik == COP and not self._arama:
            ui.message(_("This email is already in the trash"))
            return
        silinen = {id(o) for o in secilenler}
        liste = self._liste
        ilk = next(i for i, o in enumerate(liste.ozetler) if id(o) in silinen)
        onceki_odak = liste.GetFocusedItem()
        liste.odaklan(-1)
        liste.ozetler = [o for o in liste.ozetler if id(o) not in silinen]
        liste.SetItemCount(len(liste.ozetler))
        ui.message(_("Deleted") if len(secilenler) == 1 else _("Emails deleted: {sayi}").format(sayi=len(secilenler)))
        if liste.ozetler:
            liste.RefreshItems(0, len(liste.ozetler) - 1)
            yeni_odak = min(ilk, len(liste.ozetler) - 1)
            liste.odaklan(yeni_odak)
            self._satir_degisti()
            if yeni_odak == onceki_odak:
                # Odak aynı satır numarasında kaldığı için NVDA yeni satırı kendisi okumaz.
                ui.message(liste.satir_metni(yeni_odak))
        else:
            self._metni_bosalt()
            ui.message(_("No emails left in the list"))

        # Geri alma en son silme işlemi içindir.
        gruplar = _hesaba_gore(secilenler)
        silme = self._son_silme = {"bekleyen": len(gruplar), "geri": []}

        def tamam(hesap, bilgi):
            silme["bekleyen"] -= 1
            silme["geri"].append((hesap, bilgi))

        def hata(e):
            silme["bekleyen"] -= 1
            hata_goster(_("The email could not be deleted. {neden}").format(neden=hata_metni(e)), self)
            self._listeyi_yukle(koru=True)

        for hesap, grup in gruplar:
            arka_plan(self, lambda h=hesap, g=grup: h.cope_tasi(g), lambda b, h=hesap: tamam(h, b), hata)

    def _geri_al(self):
        silme = self._son_silme
        if not silme or not (silme["bekleyen"] or silme["geri"]):
            ui.message(_("No deletion to undo"))
            return
        if silme["bekleyen"]:
            ui.message(_("Deletion in progress, try again shortly"))
            return
        self._son_silme = None

        def calis():
            for hesap, bilgi in silme["geri"]:
                hesap.copten_al(bilgi)

        def tamam(_sonuc):
            ui.message(_("Deletion undone"))
            self._listeyi_yukle(koru=True)

        arka_plan(self, calis, tamam)

    # Hesaplar ve ayarlar

    def _hesaplar_degisti(self):
        self._arama = None
        self._onbellek.clear()
        self._nesil += 1
        self._sayfalar = {}
        self._agaci_kur()
        self._listeyi_goster([])
        self._basligi_yaz()
        if self._yonetici.liste:
            self._klasorleri_yukle()
            self._listeyi_yukle(ilk=True)
        self._liste.SetFocus()

    def hesap_ekle(self):
        if dialogs.hesap_ekle(self, self._yonetici):
            self._hesaplar_degisti()

    def _hesap_kaldir(self):
        hesaplar = self._yonetici.liste
        if not hesaplar:
            ui.message(_("No accounts added"))
            return
        with wx.SingleChoiceDialog(
            self, _("Select the account to remove:"), _("Remove account"), [h.adres for h in hesaplar],
        ) as pencere:
            if pencere.ShowModal() != wx.ID_OK:
                return
            hesap = hesaplar[pencere.GetSelection()]
        if soru(_("Remove {adres} from the add-on? Your emails on the server will not be deleted.").format(
                adres=hesap.adres), self) != wx.YES:
            return
        self._yonetici.kaldir(hesap)
        arka_plan(self, hesap.izni_iptal_et, None, lambda e: None)
        ui.message(_("Account removed"))
        self._hesaplar_degisti()

    def _google_kaydi(self):
        if dialogs.google_kaydi_sec(self, self._yonetici.depo):
            soru(_("The Google registration file was changed. You need to add your accounts again."), self,
                 wx.OK | wx.ICON_INFORMATION)

    def _ayarlar(self):
        eski = self._yonetici.depo.ayar("eposta_sayisi")
        with dialogs.AyarlarPenceresi(self, self._yonetici.depo) as pencere:
            tamam = pencere.ShowModal() == wx.ID_OK
        if tamam and eski != self._yonetici.depo.ayar("eposta_sayisi"):
            self._listeyi_yukle(koru=True)

    # Tuşlar ve kapanış

    def _liste_tusu(self, olay):
        if olay.GetKeyCode() in (wx.WXK_DELETE, wx.WXK_NUMPAD_DELETE) and not olay.HasAnyModifiers():
            self._sil()
        elif olay.GetKeyCode() == ord("A") and olay.GetModifiers() == wx.MOD_CONTROL:
            for i in range(len(self._liste.ozetler)):
                self._liste.Select(i)
            ui.message(_("Emails selected: {sayi}").format(sayi=len(self._liste.ozetler)))
        else:
            olay.Skip()

    def _tus(self, olay):
        if olay.GetKeyCode() != wx.WXK_ESCAPE:
            olay.Skip()
        elif self._arama:
            self._arama = None
            self._listeyi_yukle(duyur=True)
            self._liste.SetFocus()
        elif self.FindFocus() is self._metin:
            self._liste.SetFocus()
        else:
            self.Close()

    def _kapaniyor(self, olay):
        self._klasor_zamanlayici.Stop()
        self._metin_zamanlayici.Stop()
        self.Destroy()


def _hesaba_gore(ozetler):
    gruplar = {}
    for o in ozetler:
        gruplar.setdefault(o.hesap.adres, (o.hesap, []))[1].append(o)
    return list(gruplar.values())
