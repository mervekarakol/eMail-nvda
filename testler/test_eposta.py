# -*- coding: utf-8 -*-
"""NVDA dışında çalışan testler. Google'a bağlanmaz, pencereleri göstermez."""

import ast
import base64
import email
import email.policy
import gettext
import json
import os
import re
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

import wx

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
UYGULAMA = wx.App()
KONUSMALAR = []


def modul(ad, **icerik):
    m = types.ModuleType(ad)
    m.__dict__.update(icerik)
    sys.modules[ad] = m
    return m


YERELLER = os.path.join(KOK, "kaynak", "locale")
TURKCE = gettext.translation("nvda", YERELLER, ["tr"])


def ceviri():
    sys._getframe(1).f_globals["_"] = TURKCE.gettext


modul("addonHandler", initTranslation=ceviri)
modul("ui", message=lambda metin, *a: KONUSMALAR.append(metin))
modul("tones", beep=lambda *a: None)
modul("nvwave", playWaveFile=mock.Mock())
modul("logHandler", log=mock.Mock())
mesaj = modul("gui.message", messageBox=mock.Mock(return_value=wx.YES))
modul("gui", message=mesaj, mainFrame=None)
paket = modul("eMail")
paket.__path__ = [os.path.join(KOK, "kaynak", "globalPlugins", "eMail")]

from eMail import accounts, compose_window, gmail, google_login, main_window, messages, net, notifier, reader_window, storage  # noqa: E402
from eMail import dialogs, imap_account  # noqa: E402


def b64(metin):
    return base64.urlsafe_b64encode(metin if isinstance(metin, bytes) else metin.encode()).decode().rstrip("=")


def baslik(**b):
    return [{"name": ad.replace("_", "-"), "value": deger} for ad, deger in b.items()]


class SahteGmail:
    """gmail.istek yerine geçer."""

    def __init__(self):
        self.iletiler = {}
        self.cagrilar = []
        self.toplu_hata = {}

    def ekle(self, kimlik, zaman, konu, etiketler=("INBOX",), parcalar=None, **b):
        self.iletiler[kimlik] = {
            "id": kimlik, "threadId": "k" + kimlik, "labelIds": list(etiketler),
            "internalDate": str(int(zaman * 1000)),
            "payload": parcalar or {
                "mimeType": "text/plain", "body": {"data": b64("Merhaba ğüşiöç")},
            },
        }
        b.setdefault("From", "Ayşe Yılmaz <ayse@ornek.com>")
        b.setdefault("To", "ben@gmail.com")
        self.iletiler[kimlik]["payload"]["headers"] = baslik(Subject=konu, **b) + self.iletiler[kimlik]["payload"].get("headers", [])

    def __call__(self, yontem, adres, govde=None, basliklar=None, zaman_asimi=30):
        p = urllib.parse.urlsplit(adres)
        q = urllib.parse.parse_qs(p.query)
        self.cagrilar.append((yontem, p.path, q, govde))
        yol = p.path
        if yol == "/batch/gmail/v1":
            return self.toplu(govde)
        yol = yol.replace("/upload", "").replace("/gmail/v1/users/me", "")
        if yol == "/profile":
            return {}, b'{"emailAddress": "ben@gmail.com"}'
        if yol == "/labels":
            return {}, json.dumps({"labels": [{"id": "L1", "name": "İş", "type": "user"}]}).encode()
        if yol == "/labels/INBOX":
            return {}, b'{"messagesUnread": 3}'
        if yol == "/messages":
            etiketler = set(q.get("labelIds", []))
            uygun = [i for i in self.iletiler.values() if etiketler <= set(i["labelIds"])]
            if "has:attachment" in q.get("q", [""])[0]:
                uygun = [i for i in uygun if "e1" in json.dumps(i)]
            uygun.sort(key=lambda i: -int(i["internalDate"]))
            bas = int(q.get("pageToken", ["0"])[0])
            n = int(q["maxResults"][0])
            y = {"messages": [{"id": i["id"]} for i in uygun[bas:bas + n]]}
            if len(uygun) > bas + n:
                y["nextPageToken"] = str(bas + n)
            return {}, json.dumps(y).encode()
        if yontem == "GET" and yol.startswith("/messages/") and "/attachments/" in yol:
            return {}, json.dumps({"data": b64(b"EK VERISI")}).encode()
        if yontem == "GET" and yol.startswith("/messages/"):
            return {}, json.dumps(self.iletiler[yol.split("/")[2]]).encode()
        if yol == "/drafts" and yontem == "GET":
            return {}, b'{"drafts": [{"id": "t1", "message": {"id": "a"}}]}'
        if yol.startswith("/drafts") and yontem != "DELETE":
            return {}, b'{"id": "t2"}'
        if yol == "/messages/send":
            return {}, b'{"id": "yeni"}'
        return {}, b""

    def toplu(self, govde):
        parcalar = []
        for i, satir in enumerate(s for s in govde.decode().split("\r\n") if s.startswith("GET ")):
            kimlik = satir.split("/messages/")[1].split("?")[0]
            kod = self.toplu_hata.pop(kimlik, 200)
            veri = json.dumps(self.iletiler[kimlik], ensure_ascii=False) if kod == 200 else '{"error":{}}'
            parcalar.append(
                "--s1\r\nContent-Type: application/http\r\nContent-ID: <response-%d>\r\n\r\n"
                "HTTP/1.1 %d X\r\nContent-Type: application/json\r\n\r\n%s\r\n" % (i, kod, veri))
        return {"Content-Type": "multipart/mixed; boundary=s1"}, ("".join(parcalar) + "--s1--").encode()


def hesap(adres="ben@gmail.com"):
    h = gmail.GmailHesabi(adres, ("id", "sir"), "yenileme")
    h._erisim, h._bitis = "anahtar", time.monotonic() + 9999
    return h


def bekle(kosul, sure=5):
    bitis = time.monotonic() + sure
    # Üst pencere gösterilmediği için olay döngüsü elle işletilir.
    dongu = wx.GUIEventLoop()
    etkin = wx.EventLoopActivator(dongu)
    while not kosul():
        if time.monotonic() > bitis:
            raise AssertionError("zaman aşımı")
        UYGULAMA.ProcessPendingEvents()
        while dongu.Pending():
            dongu.Dispatch()
        dongu.ProcessIdle()
        time.sleep(0.01)
    del etkin


class Temel(unittest.TestCase):
    def setUp(self):
        KONUSMALAR.clear()
        mesaj.messageBox.reset_mock()
        self.sunucu = SahteGmail()
        for yama in (mock.patch.object(gmail, "istek", self.sunucu), mock.patch.object(
            gmail, "time", types.SimpleNamespace(sleep=lambda s: None, monotonic=time.monotonic))):
            yama.start()
            self.addCleanup(yama.stop)
        klasor = tempfile.TemporaryDirectory()
        self.addCleanup(klasor.cleanup)
        self.klasor = klasor.name


class Depolama(Temel):
    def test_sifreli_kalir_ve_geri_okunur(self):
        d = storage.Depo(self.klasor)
        d.hesap_kaydet("gmail", "ben@gmail.com", "çok-gizli")
        yol = os.path.join(self.klasor, "g.json")
        with open(yol, "w") as f:
            json.dump({"installed": {"client_id": "kimlik", "client_secret": "sirsir"}}, f)
        d.google_istemcisini_dosyadan_al(yol)
        with open(os.path.join(self.klasor, "ayarlar.json"), encoding="utf-8") as f:
            ham = f.read()
        self.assertNotIn("gizli", ham)
        self.assertNotIn("sirsir", ham)
        d2 = storage.Depo(self.klasor)
        self.assertEqual(d2.anahtar("BEN@gmail.com"), "çok-gizli")
        self.assertEqual(d2.google_istemcisi(), ("kimlik", "sirsir"))
        d2.hesap_sil("ben@gmail.com")
        self.assertEqual(storage.Depo(self.klasor).hesaplar(), [])

    def test_web_turu_kayit_reddedilir(self):
        yol = os.path.join(self.klasor, "g.json")
        with open(yol, "w") as f:
            f.write('{"web": {}}')
        with self.assertRaises(KeyError):
            storage.Depo(self.klasor).google_istemcisini_dosyadan_al(yol)

    def test_bozuk_dosya(self):
        with open(os.path.join(self.klasor, "ayarlar.json"), "w") as f:
            f.write("{bozuk")
        self.assertEqual(storage.Depo(self.klasor).ayar("eposta_sayisi"), 50)
        self.assertTrue(os.path.exists(os.path.join(self.klasor, "ayarlar.json.bozuk")))


class Giris(Temel):
    def giris(self, cevap, yanit=None):
        acilan = {}

        def tarayici(adres):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(adres).query))
            acilan.update(q)

            def git():
                with self.assertRaises(urllib.error.HTTPError) as e:  # Yanlış state reddedilir.
                    urllib.request.urlopen(q["redirect_uri"] + "?code=sahte&state=yanlis")
                e.exception.close()
                with urllib.request.urlopen(q["redirect_uri"] + "?" + urllib.parse.urlencode(dict(cevap, state=q["state"]))) as y:
                    acilan["sayfa"] = y.read().decode()
            threading.Thread(target=git, daemon=True).start()

        yanit = yanit or {"refresh_token": "yt", "access_token": "e", "scope": google_login.IZIN}
        with mock.patch.object(google_login, "istek", return_value=({}, json.dumps(yanit).encode())) as istek:
            try:
                return google_login.giris_yap(("id", "sir"), threading.Event(), tarayici), acilan, istek
            finally:
                time.sleep(0.1)

    def test_basarili(self):
        anahtar, acilan, istek = self.giris({"code": "kod1"})
        self.assertEqual(anahtar, "yt")
        self.assertIn("Giriş tamamlandı", acilan["sayfa"])
        gonderilen = dict(urllib.parse.parse_qsl(istek.call_args[0][2].decode()))
        self.assertEqual(gonderilen["code"], "kod1")
        import hashlib
        self.assertEqual(b64(hashlib.sha256(gonderilen["code_verifier"].encode()).digest()), acilan["code_challenge"])

    def test_reddedildi(self):
        with self.assertRaises(net.PostaHatasi):
            self.giris({"error": "access_denied"})

    def test_izin_isaretlenmemis(self):
        with self.assertRaises(net.PostaHatasi):
            self.giris({"code": "k"}, {"refresh_token": "yt", "access_token": "e", "scope": "openid"})

    def test_iptal(self):
        iptal = threading.Event()
        iptal.set()
        with self.assertRaises(google_login.GirisIptal):
            google_login.giris_yap(("id", "s"), iptal, lambda a: None)

    def test_suresi_dolmus(self):
        with mock.patch.object(google_login, "istek", side_effect=net.HttpHatasi(400, b'{"error":"invalid_grant"}')):
            with self.assertRaises(net.GirisHatasi):
                google_login.erisim_anahtari_al(("i", "s"), "y")


class Gmail(Temel):
    def test_birlesik_liste_sirali_ve_sayfali(self):
        for i in range(5):
            self.sunucu.ekle("m%d" % i, 1000 + i, "Konu %d ğ" % i)
        a, b = hesap("a@gmail.com"), hesap("b@gmail.com")
        ozetler, sonraki, hatalar = accounts.listele([a, b], "INBOX", 3)
        self.assertEqual(hatalar, [])
        self.assertEqual([o.zaman for o in ozetler], [1004, 1004, 1003, 1003, 1002, 1002])
        self.assertEqual(ozetler[0].konu, "Konu 4 ğ")
        self.assertEqual(set(sonraki), {"a@gmail.com", "b@gmail.com"})
        ozetler, sonraki, _h = accounts.listele([a, b], "INBOX", 3, sonraki)
        self.assertEqual(len(ozetler), 4)
        self.assertEqual(sonraki, {})

    def test_bir_hesabin_hatasi_digerini_engellemez(self):
        self.sunucu.ekle("m", 1, "x")
        bozuk = hesap("b@gmail.com")
        bozuk.listele = mock.Mock(side_effect=net.PostaHatasi("yok"))
        ozetler, _s, hatalar = accounts.listele([bozuk, hesap()], "INBOX", 5)
        self.assertEqual((len(ozetler), len(hatalar)), (1, 1))

    def test_toplu_istekte_kota_yeniden_denenir(self):
        self.sunucu.ekle("a", 1, "a")
        self.sunucu.ekle("b", 2, "b")
        self.sunucu.ekle("c", 3, "c")
        self.sunucu.toplu_hata = {"a": 429, "c": 404}
        self.assertEqual([o.kimlik for o in hesap().ozetler(["a", "b", "c"])], ["a", "b"])

    def test_ikinci_listeleme_bellekten_gelir_ve_durum_guncellenir(self):
        for i in range(30):
            self.sunucu.ekle("m%d" % i, i, "k", ("INBOX", "UNREAD"))
        h = hesap()
        h.listele("INBOX", 50)
        self.assertEqual(sum(c[1] == "/batch/gmail/v1" for c in self.sunucu.cagrilar), 2)
        self.assertIn(b"format=metadata", self.sunucu.cagrilar[1][3])
        self.sunucu.iletiler["m29"]["labelIds"].remove("UNREAD")
        ozetler, _s = h.listele("INBOX", 50)
        self.assertEqual(sum(c[1] == "/batch/gmail/v1" for c in self.sunucu.cagrilar), 2)
        self.assertEqual([o.okunmadi for o in ozetler[:2]], [False, True])

    def test_yarim_kalan_yukleme_kaldigi_yerden_surer(self):
        self.sunucu.ekle("a", 1, "a")
        self.sunucu.ekle("b", 2, "b")
        h = hesap()
        with mock.patch.object(h, "_toplu_al", side_effect=lambda k, b: b.update(b=1) or ["a"]), \
                self.assertRaises(net.PostaHatasi):
            h.ozetler(["a", "b"])
        h.ozetler(["a", "b"])
        self.assertNotIn(b"/messages/b?", self.sunucu.cagrilar[-1][3])

    def test_gonderme_sunucu_hatasinda_yinelenmez(self):
        istek = mock.Mock(side_effect=net.HttpHatasi(503, b""))
        with mock.patch.object(gmail, "istek", istek), self.assertRaises(net.PostaHatasi):
            hesap().gonder(b"x")
        self.assertEqual(istek.call_count, 1)

    def test_401_anahtari_bir_kez_yeniler(self):
        istek = mock.Mock(side_effect=[net.HttpHatasi(401, b""), ({}, b'{"emailAddress":"x@y.z"}')])
        with mock.patch.object(gmail, "istek", istek), \
                mock.patch.object(google_login, "erisim_anahtari_al", return_value=("yeni", 3600)):
            self.assertEqual(hesap().adresi_ogren(), "x@y.z")
        self.assertEqual(istek.call_args[0][3]["Authorization"], "Bearer yeni")

    def test_ileti_acma(self):
        self.sunucu.ekle("a", 1, "Rapor", parcalar={"mimeType": "multipart/mixed", "parts": [
            {"mimeType": "multipart/related", "parts": [
                {"mimeType": "multipart/alternative", "parts": [
                    {"mimeType": "text/plain", "body": {"data": b64("düz")}},
                    {"mimeType": "text/html", "headers": baslik(Content_Type="text/html; charset=iso-8859-9"),
                     "body": {"data": b64("<p>Şık</p>".encode("iso-8859-9"))}},
                ]},
                {"mimeType": "image/png", "filename": "logo.png", "headers": baslik(Content_ID="<l>"),
                 "body": {"attachmentId": "r", "size": 5}},
            ]},
            {"mimeType": "application/pdf", "filename": "rapor.pdf", "body": {"attachmentId": "e1", "size": 9}},
        ]})
        h = hesap()
        ozet = h.listele("INBOX", 5)[0][0]
        self.assertTrue(ozet.ek_var)
        ileti = h.ac(ozet)
        self.assertEqual((ileti.duz, ileti.html, ileti.metin), ("düz", "<p>Şık</p>", "Şık"))
        self.assertEqual([e.ad for e in ileti.ekler], ["rapor.pdf"])
        messages.ekleri_kaydet(ileti.ekler, self.klasor)
        messages.ekleri_kaydet(ileti.ekler, self.klasor)
        self.assertEqual(sorted(os.listdir(self.klasor)), ["rapor (2).pdf", "rapor.pdf"])
        with open(os.path.join(self.klasor, "rapor.pdf"), "rb") as f:
            self.assertEqual(f.read(), b"EK VERISI")

    def test_bildirim_sesi(self):
        yonetici = mock.Mock()
        yonetici.depo.ayar.return_value = storage.BILDIRIM_SES
        notifier.nvwave.playWaveFile.reset_mock()
        notifier.Bildirimci(yonetici)._bildir([mock.Mock()])
        notifier.nvwave.playWaveFile.assert_called_once_with(notifier.SES_DOSYASI)
        self.assertTrue(os.path.isfile(notifier.SES_DOSYASI))

    def test_bildirim_yalnizca_yeni_geleni_bildirir(self):
        simdi = time.time()
        self.sunucu.ekle("eski", simdi - 9999, "eski", ("INBOX", "UNREAD"))
        b = notifier.Bildirimci(mock.Mock())
        h = hesap()
        self.assertEqual(b.denetle(h), [])
        self.sunucu.ekle("yeni", simdi + 5, "yeni", ("INBOX", "UNREAD"))
        self.sunucu.ekle("okunmadi", simdi - 5000, "okunmadı yapılan", ("INBOX", "UNREAD"))
        self.assertEqual([o.kimlik for o in b.denetle(h)], ["yeni"])
        self.assertEqual(b.denetle(h), [])


class Iletiler(Temel):
    def ileti(self, **k):
        ozet = messages.Ozet(hesap(), "a", "k", "", "", "", 1000, False, False)
        d = dict(kimden="Ali <ali@x.com>", kime="ben@gmail.com, Can <can@x.com>", bilgi="ece@x.com",
                 konu="Selam", ileti_kimligi="<" + "u" * 120 + "@x.com>", basvurular="<1@x> <2@x>", duz="Merhaba")
        d.update(k)
        return messages.Ileti(ozet, **d)

    def coz(self, veri):
        return email.message_from_bytes(veri, policy=email.policy.default)

    def test_olusturma(self):
        ek = os.path.join(self.klasor, "öğrenci listesi.txt")
        with open(ek, "wb") as f:
            f.write(b"veri")
        m = self.coz(messages.ileti_olustur(
            "Şule Öz <sule@x.com>; b@x.com,", "", "gizli@x.com", "Çok uzun ğüş konu " * 8, "Satır 1\nşş",
            [messages.Ek.dosyadan(ek)], self.ileti()))
        self.assertEqual([a.addr_spec for a in m["To"].addresses], ["sule@x.com", "b@x.com"])
        self.assertEqual(m["To"].addresses[0].display_name, "Şule Öz")
        self.assertEqual(m["Bcc"], "gizli@x.com")
        self.assertEqual(m["Subject"], ("Çok uzun ğüş konu " * 8).strip())
        self.assertEqual(m.get_body().get_content().replace("\r\n", "\n"), "Satır 1\nşş\n")
        self.assertEqual([a.get_filename() for a in m.iter_attachments()], ["öğrenci listesi.txt"])
        self.assertIn("<" + "u" * 120 + "@x.com>", m["In-Reply-To"])
        self.assertEqual(m["References"].split()[:2], ["<1@x>", "<2@x>"])

    def test_gecersiz_alicilar(self):
        for kime in ("", "ali", "ali@", "a@b.com, bozuk", "a b@c.com", "<>"):
            with self.subTest(kime), self.assertRaises(net.PostaHatasi):
                messages.ileti_olustur(kime, "", "", "k", "m")
        messages.ileti_olustur("yarım", "", "", "k", "m", taslak=True)

    def test_yanit_alicilari(self):
        self.assertEqual(messages.yanit_alicilari(self.ileti(), "Ben@gmail.com", False), ("Ali <ali@x.com>", ""))
        self.assertEqual(messages.yanit_alicilari(self.ileti(), "ben@gmail.com", True),
                         ("Ali <ali@x.com>", "Can <can@x.com>, ece@x.com"))
        self.assertEqual(messages.yanit_alicilari(self.ileti(kimden="ben@gmail.com", kime="z@x.com"), "ben@gmail.com", False)[0], "z@x.com")
        kime = messages.yanit_alicilari(self.ileti(kimden='"Öz, Ali" <ali@x.com>'), "b@x.com", False)[0]
        self.assertEqual(messages.adresleri_coz(kime)[0].display_name, "Öz, Ali")

    def test_html_metne(self):
        kaynak = (
            "<html><head><title>T</title><style>p{}</style></head><body>"
            "<div style='display:none'>gizli<div>iç</div><br></div><h1>Başlık</h1><p>Bir&nbsp;<b>iki</b></p>"
            "<ul><li>x</li></ul><img alt='Logo' src=a><table><tr><td>1</td><td>2</td></tr></table></body></html>")
        self.assertEqual(messages.htmlden_metne(kaynak), "Başlık\nBir iki\n• x\nLogo\n1 2")

    def test_sayfa_guvenli(self):
        s = messages.ileti_sayfasi(self.ileti(
            konu="<script>1</script>",
            html="<h2 onclick=x>A</h2><script>kotu()</script><img src='http://iz.com/a.png' alt='Resim'>"
                 "<a href='javascript:x'>j</a><a href='https://x.com'>b</a><iframe src='http://y'></iframe>"
                 "<p style='background:url(http://iz.com)'>s</p>"))
        for yasak in ("<script", "iz.com", "javascript", "iframe", "onclick", "kotu"):
            self.assertNotIn(yasak, s.split("<hr>")[1] if yasak != "<script" else s)
        for gerekli in ("<h2>A</h2>", 'alt="Resim"', 'href="https://x.com"'):
            self.assertIn(gerekli, s)
        self.assertIn('<a href="https://a.com/x?a=1&amp;b=2">', messages.duz_metni_htmle("bak https://a.com/x?a=1&b=2."))

    def test_dosya_adlari(self):
        self.assertEqual(messages.guvenli_dosya_adi("..\\..\\a:b.txt"), "_.._a_b.txt")
        self.assertEqual(messages.guvenli_dosya_adi("CON.txt"), "ek_CON.txt")
        self.assertTrue(messages.guvenli_dosya_adi("..."))


class Pencereler(Temel):
    def setUp(self):
        super().setUp()
        for i in range(4):
            self.sunucu.ekle("m%d" % i, 1000 + i, "Konu %d" % i, ("INBOX", "UNREAD") if i == 3 else ("INBOX",))
        self.yonetici = types.SimpleNamespace(depo=storage.Depo(self.klasor), liste=[hesap()])
        self.pencere = main_window.AnaPencere(self.yonetici)
        self.addCleanup(lambda: self.pencere and self.pencere.Destroy())
        self.pencere._klasorleri_yukle()
        self.pencere._listeyi_yukle()
        self.liste = self.pencere._liste
        bekle(lambda: self.liste.ozetler and self.pencere._agac.GetChildrenCount(self.pencere._hesap_dugumleri["ben@gmail.com"]))

    def test_liste_ve_agac(self):
        self.assertEqual(self.liste.GetItemCount(), 4)
        self.assertEqual(self.liste.GetFocusedItem(), 0)
        self.assertTrue(self.liste.satir_metni(0).startswith("Okunmadı, Ayşe Yılmaz, Konu 3, "))
        agac = self.pencere._agac
        ilk = agac.GetFirstChild(self.pencere._hesap_dugumleri["ben@gmail.com"])[0]
        self.assertEqual(agac.GetItemText(ilk), "Gelen Kutusu, 3 okunmamış")
        agac.SelectItem(ilk)
        self.assertIsNotNone(self.pencere._klasor_hesabi)

    def test_silme_odagi_sonrakine_tasir(self):
        self.liste.odaklan(1)
        self.pencere._sil()
        self.assertEqual([o.kimlik for o in self.liste.ozetler], ["m3", "m1", "m0"])
        self.assertEqual(self.liste.GetFocusedItem(), 1)
        self.assertEqual(KONUSMALAR[-2], "Silindi")
        self.assertIn("Konu 1", KONUSMALAR[-1])
        bekle(lambda: any(c[1].endswith("/m2/trash") for c in self.sunucu.cagrilar))
        self.liste.odaklan(2)
        self.pencere._sil()
        self.assertEqual(self.liste.GetFocusedItem(), 1)

    def test_yenilemede_odak_korunur_ve_okundu(self):
        self.liste.odaklan(2)
        self.sunucu.ekle("m9", 2000, "En yeni")
        self.pencere._listeyi_yukle(koru=True)
        bekle(lambda: len(self.liste.ozetler) == 5)
        self.assertEqual(self.liste.ozetler[self.liste.GetFocusedItem()].kimlik, "m1")
        self.liste.odaklan(1)
        self.pencere._okundu_degistir()
        self.assertFalse(self.liste.ozetler[1].okunmadi)
        bekle(lambda: any(c[1].endswith("batchModify") for c in self.sunucu.cagrilar))

    def test_metin(self):
        self.pencere._metni_yukle()
        bekle(lambda: self.pencere._metin.GetValue())
        self.assertIn("Merhaba ğüşiöç", self.pencere._metin.GetValue())
        konum = self.pencere._metin.GetInsertionPoint()
        self.assertTrue(self.pencere._metin.GetRange(konum, konum + 7) == "Merhaba")

    def yazma(self, ac):
        pencereler = []
        with mock.patch.object(compose_window, "_goster", pencereler.append):
            ac()
            bekle(lambda: pencereler)
        self.addCleanup(lambda: pencereler[0] and pencereler[0].Destroy())
        return pencereler[0]

    def test_yanitla_ve_gonder(self):
        self.yonetici.depo.ayarlari_kaydet(imza="Merve")
        p = self.yazma(self.pencere._yanitla)
        self.assertEqual(p._kime.GetValue(), "Ayşe Yılmaz <ayse@ornek.com>")
        self.assertEqual(p._konu.GetValue(), "Re: Konu 3")
        self.assertTrue(p._metin.GetValue().startswith("\n\nMerve\n\n"))
        self.assertIn("> Merhaba", p._metin.GetValue())
        p._gonder()
        bekle(lambda: "E-posta gönderildi" in KONUSMALAR)
        govde = next(c[3] for c in self.sunucu.cagrilar if c[1].endswith("/messages/send"))
        self.assertIn(b'"threadId": "km3"', govde)

    def test_taslak_kaydet_sonra_guncelle(self):
        p = self.yazma(self.pencere._yeni)
        p._metin.SetValue("bir")
        p._taslak_kaydet()
        bekle(lambda: "Taslak kaydedildi" in KONUSMALAR)
        self.assertEqual(p._durum(), p._kayitli)
        p._metin.SetValue("iki")
        p._taslak_kaydet(kapat=True)
        bekle(lambda: not p)
        yollar = [(c[0], c[1]) for c in self.sunucu.cagrilar if "/drafts" in c[1]]
        self.assertEqual(yollar, [("POST", "/upload/gmail/v1/users/me/drafts"), ("PUT", "/upload/gmail/v1/users/me/drafts/t2")])

    def test_gonderme_hatasi_pencereyi_acik_tutar(self):
        p = self.yazma(self.pencere._yeni)
        p._konu.SetValue("x")
        p._gonder()  # Alıcı yok.
        bekle(lambda: mesaj.messageBox.called)
        self.assertIn("alıcı", mesaj.messageBox.call_args[0][0])
        self.assertFalse(p._mesgul)

    def test_okuma_ve_ayar_pencereleri_kurulur(self):
        ileti = self.yonetici.liste[0].ac(self.liste.ozetler[0])
        reader_window.OkumaPenceresi(self.yonetici, ileti).Destroy()
        a = dialogs.AyarlarPenceresi(self.pencere, self.yonetici.depo)
        a._sayi.SetValue(20)
        with mock.patch.object(a, "EndModal"):
            a._kaydet(None)
        self.assertEqual(self.yonetici.depo.ayar("eposta_sayisi"), 20)
        a.Destroy()


    def test_silme_geri_alinir(self):
        self.liste.odaklan(1)
        self.pencere._sil()
        bekle(lambda: self.pencere._son_silme["geri"])
        self.pencere._geri_al()
        bekle(lambda: "Silme geri alındı" in KONUSMALAR)
        yollar = [c[1].split("/users/me")[1] for c in self.sunucu.cagrilar if c[0] == "POST" and "/users/me/" in c[1]]
        self.assertEqual(yollar, ["/messages/m2/trash", "/messages/m2/untrash", "/messages/batchModify"])
        self.pencere._geri_al()
        self.assertEqual(KONUSMALAR[-1], "Geri alınacak silme yok")

    def test_otomatik_taslak_ve_vazgecme(self):
        p = self.yazma(self.pencere._yeni)
        p._otomatik_kaydet()
        self.assertFalse(p._otomatik_suruyor)  # Değişiklik yok.
        p._metin.SetValue("bir")
        p._otomatik_kaydet()
        self.assertTrue(p._otomatik_suruyor)
        bekle(lambda: not p._otomatik_suruyor)
        self.assertEqual(p._taslak, "t2")
        self.assertNotIn("Taslak kaydedildi", KONUSMALAR)
        mesaj.messageBox.return_value = wx.NO
        self.addCleanup(setattr, mesaj.messageBox, "return_value", wx.YES)
        with mock.patch.object(compose_window.gui, "mainFrame", self.pencere):
            p.Close()
            bekle(lambda: any(c[0] == "DELETE" and c[1].endswith("/drafts/t2") for c in self.sunucu.cagrilar))

    def test_otomatik_kayit_surerken_gonderme_bekler(self):
        p = self.yazma(self.pencere._yeni)
        p._kime.SetValue("a@b.com")
        p._konu.SetValue("k")
        p._otomatik_kaydet()
        p._gonder()
        bekle(lambda: "E-posta gönderildi" in KONUSMALAR)
        yollar = [c[0] + c[1].split("/users/me")[1] for c in self.sunucu.cagrilar if "/drafts" in c[1] or "/send" in c[1]]
        self.assertEqual(yollar, ["POST/drafts", "POST/messages/send", "DELETE/drafts/t2"])


class SahteImap(threading.Thread):
    """Gereken komutları konuşan, bellekte çalışan IMAP sunucusu."""

    def __init__(self):
        super().__init__(daemon=True)
        import socket
        self.dinleyici = socket.create_server(("127.0.0.1", 0))
        self.kapi = self.dinleyici.getsockname()[1]
        self.yetenek = "IMAP4rev1 UIDPLUS MOVE"
        self.kutular = {"INBOX": {}, "Gelen &AdY-ler": {}, "Sent": {}, "Drafts": {}, "Trash": {}}
        self.sonraki = 1
        self.komutlar = []
        self.kisa_ad = False

    def ekle(self, kutu, ham, bayrak=()):
        uid, self.sonraki = self.sonraki, self.sonraki + 1
        self.kutular[kutu][uid] = [ham, set(bayrak)]
        return uid

    def run(self):
        while True:
            try:
                s, _adres = self.dinleyici.accept()
            except OSError:
                return
            threading.Thread(target=self.konus, args=(s,), daemon=True).start()

    def konus(self, s):
        import re
        f = s.makefile("rwb")
        kutu, girdi = None, False

        def yaz(veri):
            f.write(veri if isinstance(veri, bytes) else veri.encode())
            f.flush()

        def uidler(metin):
            return [int(x) for x in metin.split(",") if int(x) in self.kutular[kutu]]

        yaz("* OK hazir\r\n")
        while satir := f.readline():
            etiket, komut = satir.decode().rstrip("\r\n").split(" ", 1)
            blok = None
            if m := re.search(r"\{(\d+)\}$", komut):
                yaz("+ devam\r\n")
                blok = f.read(int(m.group(1)))
                f.readline()
            self.komutlar.append(komut)
            son = "OK tamam"
            b = komut.upper()
            if b == "CAPABILITY":
                yaz("* CAPABILITY %s\r\n" % (self.yetenek if girdi else "IMAP4rev1"))
            elif b.startswith("LOGIN"):
                girdi = True
                son = "OK girdi" if "dogru" in komut and not (self.kisa_ad and "@" in komut) else "NO sifre yanlis"
            elif b.startswith("LIST"):
                for ad in self.kutular:
                    isaret = {"Trash": " \\Trash", "Hepsi": " \\All"}.get(ad, "")
                    yaz("* LIST (\\HasNoChildren%s) \"/\" \"%s\"\r\n" % (isaret, ad))
            elif b.startswith(("SELECT", "EXAMINE")):
                kutu = re.search(r"\"(.*)\"", komut).group(1)
                yaz("* %d EXISTS\r\n* OK [UIDVALIDITY 7] x\r\n" % len(self.kutular[kutu]))
                son = "OK [READ-WRITE] x" if b.startswith("SELECT") else "OK [READ-ONLY] x"
            elif b.startswith("APPEND"):
                self.ekle(re.search(r"\"(.*?)\"", komut).group(1), blok, {"\\Seen"})
            elif b.startswith("UID SEARCH"):
                bulunan = []
                for uid, (ham, bayrak) in self.kutular[kutu].items():
                    aranan = blok if "TEXT" in b else None
                    if "HEADER" in b:
                        aranan = re.search(r"\"(.*)\"", komut).group(1).encode()
                    if "UNSEEN" in b and "\\Seen" in bayrak or aranan and aranan not in ham:
                        continue
                    bulunan.append(str(uid))
                yaz("* SEARCH %s\r\n" % " ".join(bulunan))
            elif b.startswith("UID FETCH"):
                for sira, uid in enumerate(uidler(komut.split()[2]), 1):
                    ham, bayrak = self.kutular[kutu][uid]
                    if "HEADER.FIELDS" in b:
                        ust = ham.split(b"\r\n\r\n")[0] + b"\r\n\r\n"
                        yapi = "(\"TEXT\" \"PLAIN\" (\"NAME\" {3}\r\na)b) NIL (\"ATTACHMENT\" NIL))" if b"attachment" in ham else "(\"TEXT\" \"PLAIN\")"
                        yaz("* %d FETCH (UID %d FLAGS (%s) INTERNALDATE \"%02d-Jan-2026 10:00:00 +0300\" BODYSTRUCTURE %s "
                            "BODY[HEADER.FIELDS (FROM TO SUBJECT)] {%d}\r\n" % (sira, uid, " ".join(bayrak), uid, yapi, len(ust)))
                        yaz(ust + b")\r\n")
                    else:
                        yaz(b"* %d FETCH (UID %d BODY[] {%d}\r\n%s)\r\n" % (sira, uid, len(ham), ham))
            elif b.startswith("UID STORE"):
                for uid in uidler(komut.split()[2]):
                    bayrak = self.kutular[kutu][uid][1]
                    (bayrak.add if "+FLAGS" in b else bayrak.discard)(re.search(r"\((.*)\)", komut).group(1))
            elif b.startswith("UID EXPUNGE"):
                for uid in uidler(komut.split()[2]):
                    del self.kutular[kutu][uid]
            elif b.startswith(("UID MOVE", "UID COPY")):
                hedef = re.search(r"\"(.*)\"", komut).group(1)
                eski = uidler(komut.split()[2])
                yeni = [self.ekle(hedef, *self.kutular[kutu][uid]) for uid in eski]
                kod = "[COPYUID 7 %s %s]" % (",".join(map(str, eski)), ",".join(map(str, yeni)))
                if "MOVE" in b:
                    for uid in eski:
                        del self.kutular[kutu][uid]
                    yaz("* OK %s tasindi\r\n" % kod)
                else:
                    son = "OK %s kopyalandi" % kod
            yaz("%s %s\r\n" % (etiket, son))
        s.close()


class Imap(Temel):
    def setUp(self):
        super().setUp()
        self.s = SahteImap()
        self.s.start()
        self.addCleanup(self.s.dinleyici.close)
        im = imap_account.imaplib
        for yama in (
            mock.patch.object(im, "IMAP4_SSL", lambda ad, kapi, ssl_context, timeout: im.IMAP4("127.0.0.1", self.s.kapi, timeout)),
            mock.patch.object(imap_account, "time", types.SimpleNamespace(sleep=lambda s: None, mktime=time.mktime)),
        ):
            yama.start()
            self.addCleanup(yama.stop)
        self.h = self.hesap("dogru")
        self.addCleanup(self.h.izni_iptal_et)
        for i in range(1, 5):
            self.s.ekle("INBOX", ("From: =?utf-8?b?QXnFn2U=?= <a@x.com>\r\nTo: ben@x.com\r\nSubject: Konu %d\r\n\r\nmetin şu %d" % (i, i)).encode(),
                        {"\\Seen"} if i < 4 else ())

    def hesap(self, sifre):
        return imap_account.ImapHesabi("diger", "ben@x.com", sifre, ("h", "s", 465))

    def test_klasorler(self):
        k = self.h.klasorler()
        self.assertEqual([x.kimlik for x in k], ["INBOX", "SENT", "DRAFT", "TRASH", "imap:Gelen &AdY-ler"])
        self.assertEqual((k[0].okunmamis, k[-1].ad), (1, "Gelen \u01d6ler"))

    def test_listeleme_sayfalama_ve_arama(self):
        o, sonraki = self.h.listele("INBOX", 3)
        self.assertEqual([x.konu for x in o], ["Konu 4", "Konu 3", "Konu 2"])
        self.assertEqual((o[0].kimden, o[0].okunmadi, o[1].okunmadi, o[0].ek_var), ("Ayşe <a@x.com>", True, False, False))
        o, sonraki = self.h.listele("INBOX", 3, sonraki)
        self.assertEqual(([x.konu for x in o], sonraki), (["Konu 1"], None))
        self.assertEqual([x.konu for x in self.h.listele("", 10, arama="şu 3")[0]], ["Konu 3"])
        self.assertEqual(len(self.h.yeni_okunmamislar()), 1)
        self.assertEqual(self.h.ozetler(self.h.yeni_okunmamislar())[0].konu, "Konu 4")

    def test_ekli_iletiyi_acma(self):
        ek = os.path.join(self.klasor, "ödev.txt")
        with open(ek, "wb") as f:
            f.write(b"icerik")
        self.s.ekle("INBOX", messages.ileti_olustur("b@x.com", "", "", "Ekli", "Gövde ğ", [messages.Ek.dosyadan(ek)]))
        o = self.h.listele("INBOX", 5)[0]
        self.assertEqual([x.ek_var for x in o], [True, False, False, False, False])
        ileti = self.h.ac(o[0])
        self.assertEqual((ileti.metin, ileti.ekler[0].ad, ileti.ekler[0].oku()), ("Gövde ğ", "ödev.txt", b"icerik"))
        self.assertTrue(self.s.kutular["INBOX"][4][1] == set())  # Okumak bayrağı değiştirmez.

    def sil_geri_al(self):
        o = self.h.listele("INBOX", 5)[0]
        geri = self.h.cope_tasi(o[1:3])
        self.assertEqual((len(self.s.kutular["INBOX"]), len(self.s.kutular["Trash"])), (2, 2))
        self.h.copten_al(geri)
        self.assertEqual((len(self.s.kutular["INBOX"]), len(self.s.kutular["Trash"])), (4, 0))

    def test_silme_move(self):
        self.sil_geri_al()
        self.assertTrue(any(k.startswith("UID MOVE") for k in self.s.komutlar))

    def test_silme_move_olmadan(self):
        self.s.yetenek = "IMAP4rev1 UIDPLUS"
        self.sil_geri_al()

    def test_gmail_sifreyle(self):
        self.h.saglayici = imap_account.GMAIL_SIFRE
        self.s.kutular["Hepsi"] = {}
        self.s.ekle("Hepsi", b"From: a@x.com\r\nSubject: Arsiv\r\n\r\nm")
        self.assertEqual([o.konu for o in self.h.listele("", 5, arama="Arsiv")[0]], ["Arsiv"])
        self.assertIn("Tüm Postalar", [k.ad for k in self.h.klasorler()])
        t = self.h.taslak_kaydet(messages.ileti_olustur("", "", "", "a", "bir", taslak=True))
        self.h.taslak_sil(t)
        self.assertEqual((self.s.kutular["Drafts"], self.s.kutular["Trash"]), ({}, {}))

    def test_sifredeki_bosluklar_silinir(self):
        y = mock.Mock()
        y.imap_ekle.return_value = "ben@gmail.com"
        p = dialogs.SifreliHesapPenceresi(None, y, *dialogs.SAGLAYICILAR[0])
        self.addCleanup(p.Destroy)
        p._adres.SetValue("ben@gmail.com")
        p._sifre.SetValue("abcd efgh ijkl mnop")
        with mock.patch.object(p, "EndModal"):
            p._ekle(None)
            bekle(lambda: p.adres)
        self.assertEqual(y.imap_ekle.call_args[0][:3], ("gmail_sifre", "ben@gmail.com", "abcdefghijklmnop"))

    def test_okundu(self):
        o = self.h.listele("INBOX", 1)[0]
        self.h.okundu_yap(o, True)
        self.assertEqual(self.s.kutular["INBOX"][4][1], {"\\Seen"})
        self.h.okundu_yap(o, False)
        self.assertEqual(self.s.kutular["INBOX"][4][1], set())

    def test_degisen_klasorde_islem_yapilmaz(self):
        o = self.h.listele("INBOX", 1)[0]
        o[0].kimlik = o[0].kimlik.replace("7:", "6:", 1)
        with self.assertRaises(net.PostaHatasi):
            self.h.cope_tasi(o)
        self.assertEqual(len(self.s.kutular["INBOX"]), 4)

    def test_yanlis_sifre_ve_kopan_baglanti(self):
        with self.assertRaises(net.GirisHatasi):
            self.hesap("yanlis").klasorler()
        self.h.klasorler()
        self.h._baglanti.sock.close()
        self.assertEqual(len(self.h.listele("INBOX", 9)[0]), 4)

    def girisler(self):
        return [k.split()[1].strip('"') for k in self.s.komutlar if k.upper().startswith("LOGIN")]

    def test_icloud_kisa_adla_giris(self):
        self.s.kisa_ad = True
        h = imap_account.ImapHesabi("icloud", "ben@icloud.com", "dogru", ("h", "s", 587))
        self.addCleanup(h.izni_iptal_et)
        h.klasorler()
        self.assertEqual(self.girisler(), ["ben@icloud.com", "ben"])
        h._kapat(h._baglanti)
        h.listele("INBOX", 1)
        self.assertEqual(self.girisler(), ["ben@icloud.com", "ben", "ben"])  # Çalışan ad hatırlanır.

    def test_kisa_ad_yalnizca_icloudda_ve_gerekirse_denenir(self):
        h = imap_account.ImapHesabi("icloud", "ben@icloud.com", "dogru", ("h", "s", 587))
        self.addCleanup(h.izni_iptal_et)
        h.klasorler()
        self.assertEqual(self.girisler(), ["ben@icloud.com"])
        with self.assertRaises(net.GirisHatasi):
            imap_account.ImapHesabi("icloud", "ben@icloud.com", "yanlis", ("h", "s", 587)).klasorler()
        with self.assertRaises(net.GirisHatasi):
            self.hesap("yanlis").klasorler()
        self.assertEqual(self.girisler()[1:], ["ben@icloud.com", "ben", "ben@x.com"])

    def test_taslak_guncelle_ve_sil(self):
        t = self.h.taslak_kaydet(messages.ileti_olustur("", "", "", "a", "bir", taslak=True))
        t = self.h.taslak_kaydet(messages.ileti_olustur("", "", "", "a", "iki", taslak=True), None, t)
        self.assertEqual(len(self.s.kutular["Drafts"]), 1)
        self.assertEqual(self.h.ac(self.h.listele("DRAFT", 5)[0][0]).metin, "iki")
        self.h.taslak_sil(t)
        self.assertEqual(self.s.kutular["Drafts"], {})

    def test_gonderme(self):
        smtp = mock.Mock()
        smtp.sendmail.return_value = {}
        with mock.patch.object(imap_account.smtplib, "SMTP_SSL", return_value=smtp):
            self.h.gonder(messages.ileti_olustur("Öz <a@x.com>", "c@x.com", "gizli@x.com, " + "g" * 60 + "@x.com", "k", "m"))
        gonderen, alicilar, ham = smtp.sendmail.call_args[0]
        self.assertEqual(alicilar, ["a@x.com", "c@x.com", "gizli@x.com", "g" * 60 + "@x.com"])
        self.assertNotIn(b"gizli", ham)
        self.assertNotIn(b"ggg", ham)
        self.assertEqual(email.message_from_bytes(ham)["From"], "ben@x.com")
        self.assertEqual(email.message_from_bytes(ham, policy=email.policy.default).get_content().strip(), "m")
        self.assertEqual(len(self.s.kutular["Sent"]), 1)

    def test_hesap_kaydi(self):
        depo = storage.Depo(self.klasor)
        y = accounts.Hesaplar(depo)
        with mock.patch.object(imap_account.smtplib, "SMTP_SSL"):
            y.imap_ekle("yandex", "ben@yandex.com", "dogru")
        h = accounts.Hesaplar(storage.Depo(self.klasor)).liste[0]
        self.assertEqual((h.saglayici, h._imap_adi, h._sifre), ("yandex", "imap.yandex.com", "dogru"))

    def test_sunucu_bulma(self):
        xml = (b"<clientConfig><emailProvider><incomingServer type=\"pop3\"><hostname>p</hostname><port>995</port></incomingServer>"
               b"<incomingServer type=\"imap\"><hostname>i.x</hostname><port>993</port></incomingServer>"
               b"<outgoingServer type=\"smtp\"><hostname>s.x</hostname><port>587</port></outgoingServer></emailProvider></clientConfig>")
        with mock.patch.object(imap_account, "istek", return_value=({}, xml)) as istek:
            self.assertEqual(imap_account.sunucu_bul("ben@x.com"), ("i.x", "s.x", 587))
        self.assertNotIn("ben", istek.call_args[0][1])
        with mock.patch.object(imap_account, "istek", side_effect=net.HttpHatasi(404, b"")):
            self.assertEqual(imap_account.sunucu_bul("ben@x.com"), ("imap.x.com", "smtp.x.com", 465))



class CeviriTestleri(unittest.TestCase):
    def test_butun_diller_tam(self):
        metinler = set()
        klasor = os.path.join(KOK, "kaynak", "globalPlugins", "eMail")
        for ad in os.listdir(klasor):
            if ad.endswith(".py"):
                with open(os.path.join(klasor, ad), encoding="utf-8") as f:
                    agac = ast.parse(f.read())
                metinler |= {
                    d.args[0].value for d in ast.walk(agac)
                    if isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "_"}
        self.assertGreater(len(metinler), 200)
        for dil in os.listdir(YERELLER):
            katalog = gettext.translation("nvda", YERELLER, [dil])._catalog
            for metin in metinler:
                with self.subTest(dil=dil, metin=metin):
                    self.assertTrue(katalog.get(metin))
                    self.assertEqual(
                        sorted(re.findall(r"{\w+}", metin)), sorted(re.findall(r"{\w+}", katalog[metin])))

    def test_gonder_dugmesinde_yalnizca_ctrl_enter(self):
        for dil in os.listdir(YERELLER):
            etiket = gettext.translation("nvda", YERELLER, [dil]).gettext("Send (Ctrl+Enter)")
            self.assertNotIn("&", etiket)
        self.assertEqual(TURKCE.gettext("Send (Ctrl+Enter)"), "Gönder (Ctrl+Enter)")


if __name__ == "__main__":
    unittest.main()
