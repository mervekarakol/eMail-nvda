# -*- coding: utf-8 -*-
"""Şifreyle bağlanılan IMAP/SMTP hesapları (Yandex, Yahoo, iCloud ve diğerleri)."""

import base64
import email
import email.policy
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from email.utils import formatdate, getaddresses, make_msgid

import addonHandler

from .gmail import COP, GELEN, GONDERILEN, TASLAK, TUMU, Klasor, metin_coz, sade_basliklar
from .messages import Ek, Ileti, Ozet
from .net import GirisHatasi, HttpHatasi, PostaHatasi, istek, ssl_baglami
from .vendor import imaplib, smtplib

addonHandler.initTranslation()

# Çok e-postalı kutularda numara listesi varsayılan satır sınırını aşar.
imaplib._MAXLINE = 20_000_000

GMAIL_SIFRE = "gmail_sifre"
SPAM = "SPAM"
ZAMAN_ASIMI = 30

# Özel klasörler önce sunucunun bildirdiği işaretle, yoksa yaygın adlarla bulunur.
_ROLLER = (
    (GELEN, _("Inbox"), None, ()),
    ("STARRED", _("Starred"), "\\flagged", ()),
    (GONDERILEN, _("Sent"), "\\sent", ("sent", "sent messages", "sent items", "gönderilenler", "gönderilmiş öğeler")),
    (TASLAK, _("Drafts"), "\\drafts", ("drafts", "draft", "taslaklar")),
    (TUMU, _("All Mail"), "\\all", ()),
    (SPAM, _("Spam"), "\\junk", ("spam", "junk", "bulk mail", "bulk", "junk e-mail", "önemsiz")),
    (COP, _("Trash"), "\\trash", ("trash", "deleted messages", "deleted items", "çöp kutusu", "silinmiş öğeler")),
)

# (IMAP sunucusu, SMTP sunucusu, SMTP kapısı); IMAP her zaman 993/TLS kullanır.
HAZIR_SUNUCULAR = {
    GMAIL_SIFRE: ("imap.gmail.com", "smtp.gmail.com", 465),
    "yandex": ("imap.yandex.com", "smtp.yandex.com", 465),
    "yahoo": ("imap.mail.yahoo.com", "smtp.mail.yahoo.com", 465),
    "icloud": ("imap.mail.me.com", "smtp.mail.me.com", 587),
}


def utf7_coz(ad):
    """IMAP klasör adlarındaki değiştirilmiş UTF-7 kodlamasını çözer."""
    def parca(m):
        if not m.group(1):
            return "&"
        veri = m.group(1).replace(",", "/")
        return base64.b64decode(veri + "=" * (-len(veri) % 4)).decode("utf-16-be", "replace")
    return re.sub(r"&([^-]*)-", parca, ad)


def _tirnakla(ad):
    return '"%s"' % ad.replace("\\", "\\\\").replace('"', '\\"')


def liste_satiri_coz(satir):
    """LIST yanıtından (bayraklar, ayraç, ham ad) çıkarır."""
    if isinstance(satir, tuple):  # Ad, ayrı veri bloğu olarak gelmiş.
        ust, ad = satir[0], satir[1].decode("utf-8", "replace")
    else:
        ust, ad = satir, None
    if not ust:
        return None
    m = re.match(r'\((.*?)\) (?:"(\\?.)"|NIL) (.*)', ust.decode("utf-8", "replace"))
    if not m:
        return None
    if ad is None:
        ad = m.group(3).strip()
        if ad.startswith('"') and ad.endswith('"'):
            ad = re.sub(r"\\(.)", r"\1", ad[1:-1])
    return m.group(1).lower().split(), (m.group(2) or "")[-1:], ad


def fetch_grupla(yanit):
    """FETCH yanıtını ileti başına (üst bilgi, veri blokları) olarak toplar."""
    gruplar = []
    for oge in yanit or ():
        if oge is None:
            continue
        ust, veri = oge if isinstance(oge, tuple) else (oge, None)
        if re.match(rb"\d+ \(", ust) or not gruplar:
            gruplar.append([b"", []])
        gruplar[-1][0] += ust + b" "
        if veri is not None:
            gruplar[-1][1].append((ust, veri))
    return gruplar


def _uid_araligi(metin):
    sonuc = []
    for parca in metin.split(","):
        bas, _iki_nokta, son = parca.partition(":")
        bas, son = int(bas), int(son or bas)
        sonuc += range(min(bas, son), max(bas, son) + 1)
    return sonuc


def sunucu_bul(adres):
    """Alan adına göre sunucuları bulur; (imap, smtp, smtp kapısı) döndürür.

    Mozilla'nın herkese açık veritabanına yalnızca alan adı gönderilir.
    """
    alan = adres.rpartition("@")[2].lower()
    try:
        veri = istek("GET", "https://autoconfig.thunderbird.net/v1.1/" + urllib.parse.quote(alan, safe=""))[1]
        kok = ET.fromstring(veri)
    except (PostaHatasi, HttpHatasi, ET.ParseError):
        return "imap." + alan, "smtp." + alan, 465
    imap = next((s.findtext("hostname") for s in kok.iter("incomingServer")
                 if s.get("type") == "imap" and s.findtext("port") == "993"), None)
    smtp = next(((s.findtext("hostname"), int(s.findtext("port"))) for s in kok.iter("outgoingServer")
                 if s.findtext("port") in ("465", "587")), None)
    return imap or "imap." + alan, *(smtp or ("smtp." + alan, 465))


class ImapHesabi:
    def __init__(self, saglayici, adres, sifre, sunucular):
        self.saglayici = saglayici
        self.adres = adres
        self._sifre = sifre
        self._imap_adi, self._smtp_adi, self._smtp_kapisi = sunucular
        self._imap_adlari = [adres]
        if saglayici == "icloud":
            # Apple, IMAP girişinde bazı hesaplarda adresin yalnızca @ öncesini kabul eder.
            self._imap_adlari.append(adres.partition("@")[0])
        self._kilit = threading.RLock()
        self._baglanti = None
        self._klasorler = None

    # Bağlantı

    def _baglan(self):
        if not self._sifre:
            raise GirisHatasi(_("The sign-in information for this account could not be read. Add the account again."))
        for ad in self._imap_adlari[:-1]:
            try:
                imap = self._giris_yap(ad)
            except GirisHatasi:
                continue
            self._imap_adlari = [ad]
            return imap
        imap = self._giris_yap(self._imap_adlari[-1])
        self._imap_adlari = self._imap_adlari[-1:]
        return imap

    def _giris_yap(self, ad):
        imap = imaplib.IMAP4_SSL(self._imap_adi, 993, ssl_context=ssl_baglami(), timeout=ZAMAN_ASIMI)
        try:
            imap.login(ad, self._sifre)
            # Bazı sunucular (iCloud) yeteneklerinin tamamını ancak girişten sonra bildirir.
            imap.capabilities = tuple(self._tamam(imap.capability())[0].decode("ascii").upper().split())
        except (imaplib.IMAP4.error, UnicodeError) as e:
            self._kapat(imap)
            if isinstance(e, imaplib.IMAP4.abort):
                raise
            raise GirisHatasi(_("Could not sign in. Check the address and the app password.")) from e
        return imap

    @staticmethod
    def _kapat(imap):
        try:
            imap.shutdown()
        except (OSError, imaplib.IMAP4.error):
            pass

    @contextmanager
    def _oturum(self):
        """Tek bağlantıyı sırayla kullandırır; ağ hatalarını anlaşılır hale getirir."""
        with self._kilit:
            try:
                if self._baglanti is not None:
                    try:
                        self._baglanti.noop()  # Boşta kopmuş bağlantıyı işe başlamadan fark et.
                    except (OSError, imaplib.IMAP4.error):
                        self._kapat(self._baglanti)
                        self._baglanti = None
                if self._baglanti is None:
                    self._baglanti = self._baglan()
                yield self._baglanti
            except (OSError, imaplib.IMAP4.error) as e:
                if self._baglanti is not None:
                    self._kapat(self._baglanti)
                    self._baglanti = None
                if isinstance(e, (OSError, imaplib.IMAP4.abort)):
                    raise PostaHatasi(_("Could not connect to the email server: {sunucu}").format(
                        sunucu=self._imap_adi)) from e
                raise PostaHatasi(_("The email server rejected the request. {ayrinti}").format(ayrinti=e)) from e

    @staticmethod
    def _tamam(sonuc):
        tip, veri = sonuc
        if tip != "OK":
            ayrinti = b" ".join(v for v in veri if isinstance(v, bytes)).decode("utf-8", "replace")
            raise PostaHatasi(_("The email server rejected the request. {ayrinti}").format(ayrinti=ayrinti))
        return veri

    def _sec(self, imap, ham, yaz=False):
        """Klasörü açar ve UIDVALIDITY değerini döndürür."""
        self._tamam(imap.select(_tirnakla(ham), readonly=not yaz))
        return (imap.response("UIDVALIDITY")[1] or [b"0"])[0].decode("ascii")

    def denetle(self):
        """Hesap eklenirken hem alma hem gönderme girişini dener."""
        with self._oturum():
            pass
        self._smtp_oturumu().quit()

    # Klasörler

    def _klasorleri_oku(self, imap):
        satirlar = [s for s in map(liste_satiri_coz, self._tamam(imap.list())) if s]
        satirlar = [s for s in satirlar if "\\noselect" not in s[0] and "\\nonexistent" not in s[0]]
        roller = {GELEN: "INBOX"}
        for kimlik, _ad, isaret, _adlar in _ROLLER[1:]:
            ham = next((h for b, _a, h in satirlar if isaret in b), None)
            if ham:
                roller[kimlik] = ham
        for kimlik, _ad, _isaret, adlar in _ROLLER[1:]:
            if kimlik not in roller:
                for _b, ayrac, h in satirlar:
                    son = utf7_coz(h).split(ayrac)[-1] if ayrac else utf7_coz(h)
                    if son.lower() in adlar and h not in roller.values():
                        roller[kimlik] = h
                        break
        kullanilan = {h.upper() if h.upper() == "INBOX" else h for h in roller.values()}
        ozel = [h for _b, _a, h in satirlar if h not in kullanilan and h.upper() != "INBOX"]
        self._klasorler = (roller, ozel)
        return self._klasorler

    def _ham_ad(self, imap, klasor):
        roller, _ozel = self._klasorler or self._klasorleri_oku(imap)
        if klasor.startswith("imap:"):
            return klasor[5:]
        if klasor not in roller:
            raise PostaHatasi(_("The required folder was not found in this account."))
        return roller[klasor]

    def klasorler(self):
        with self._oturum() as imap:
            roller, ozel = self._klasorleri_oku(imap)
            self._sec(imap, "INBOX")
            okunmamis = len(self._tamam(imap.uid("SEARCH", "UNSEEN", "UNDELETED"))[0].split())
        sonuc = [Klasor(k, ad) for k, ad, _i, _a in _ROLLER if k in roller]
        sonuc[0].okunmamis = okunmamis
        return sonuc + sorted((Klasor("imap:" + h, utf7_coz(h)) for h in ozel), key=lambda k: k.ad.casefold())

    # Listeleme

    def _ara(self, imap, arama):
        if not arama:
            return [int(u) for u in self._tamam(imap.uid("SEARCH", "UNDELETED"))[0].split()]
        imap.literal = arama.encode("utf-8")
        try:
            veri = self._tamam(imap.uid("SEARCH", "CHARSET", "UTF-8", "UNDELETED", "TEXT"))
        finally:
            imap.literal = None
        return [int(u) for u in (veri[0] or b"").split()]

    def listele(self, klasor, sayi, sayfa=None, arama=None):
        with self._oturum() as imap:
            roller, ozel = self._klasorler or self._klasorleri_oku(imap)
            if klasor or TUMU in roller:
                return self._klasoru_listele(imap, self._ham_ad(imap, klasor), sayi, sayfa, arama)
            # Hesabın tamamında arama: çöp, spam ve taslaklar dışındaki klasörler.
            ozetler = []
            for ham in [roller[k] for k in (GELEN, GONDERILEN) if k in roller] + ozel:
                ozetler += self._klasoru_listele(imap, ham, sayi, None, arama)[0]
        ozetler.sort(key=lambda o: o.zaman, reverse=True)
        return ozetler[:sayi], None

    def _klasoru_listele(self, imap, ham, sayi, sayfa, arama):
        gecerlilik = self._sec(imap, ham)
        uidler = sorted(u for u in self._ara(imap, arama) if sayfa is None or u < sayfa)
        secilen = uidler[-sayi:]
        ozetler = self._ozetleri_al(imap, ham, gecerlilik, secilen)
        ozetler.sort(key=lambda o: o.zaman, reverse=True)
        return ozetler, secilen[0] if len(uidler) > len(secilen) else None

    def _ozetleri_al(self, imap, ham, gecerlilik, uidler):
        if not uidler:
            return []
        yanit = self._tamam(imap.uid(
            "FETCH", ",".join(map(str, uidler)),
            "(UID FLAGS INTERNALDATE BODYSTRUCTURE BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT)])"))
        sonuc = []
        for ust, bloklar in fetch_grupla(yanit):
            uid = re.search(rb"\bUID (\d+)", ust)
            if not uid:
                continue
            bayraklar = re.search(rb"\bFLAGS \(([^)]*)\)", ust)
            bayraklar = bayraklar.group(1).lower().split() if bayraklar else []
            tarih = re.search(rb'INTERNALDATE "[^"]+"', ust)
            tarih = imaplib.Internaldate2tuple(tarih.group()) if tarih else None
            baslik = next((v for u, v in bloklar if b"HEADER.FIELDS" in u.upper()), b"")
            b = _basliklar(email.message_from_bytes(baslik))
            sonuc.append(Ozet(
                hesap=self,
                kimlik="%s:%s:%s" % (gecerlilik, uid.group(1).decode(), ham),
                konusma="",
                kimden=b.get("from", ""),
                kime=b.get("to", ""),
                konu=b.get("subject", ""),
                zaman=time.mktime(tarih) if tarih else 0,
                okunmadi=b"\\seen" not in bayraklar,
                ek_var=re.search(rb'\("attachment"', ust, re.I) is not None,
            ))
        return sonuc

    def yeni_okunmamislar(self, sayi=10):
        with self._oturum() as imap:
            gecerlilik = self._sec(imap, "INBOX")
            uidler = self._tamam(imap.uid("SEARCH", "UNSEEN", "UNDELETED"))[0].split()
        return ["%s:%s:INBOX" % (gecerlilik, u.decode()) for u in reversed(uidler[-sayi:])]

    def ozetler(self, kimlikler):
        sonuc = []
        with self._oturum() as imap:
            for ham, uidler in _grupla(kimlikler).items():
                sonuc += self._ozetleri_al(imap, ham, self._ac_ve_denetle(imap, ham, uidler), [u for _g, u in uidler])
        return sonuc

    def _ac_ve_denetle(self, imap, ham, uidler, yaz=False):
        """Klasörü açar; numaralar sunucuda yeniden dağıtıldıysa yanlış e-postaya dokunmaz."""
        gecerlilik = self._sec(imap, ham, yaz)
        if any(g != gecerlilik for g, _u in uidler):
            raise PostaHatasi(_("The folder has changed on the server. Refresh with F5 and try again."))
        return gecerlilik

    # Okuma

    def _ham_ileti(self, kimlik):
        with self._oturum() as imap:
            for ham, uidler in _grupla([kimlik]).items():
                self._ac_ve_denetle(imap, ham, uidler)
                yanit = self._tamam(imap.uid("FETCH", str(uidler[0][1]), "(UID BODY.PEEK[])"))
                for _ust, bloklar in fetch_grupla(yanit):
                    if bloklar:
                        return email.message_from_bytes(bloklar[0][1])
        raise PostaHatasi(_("The email was not found. It may have been deleted or moved."))

    def ac(self, ozet):
        m = self._ham_ileti(ozet.kimlik)
        b = _basliklar(m)
        ileti = Ileti(
            ozet=ozet, kimden=b.get("from", ""), kime=b.get("to", ""), bilgi=b.get("cc", ""),
            gizli=b.get("bcc", ""), yanit_adresi=b.get("reply-to", ""), konu=b.get("subject", ""),
            ileti_kimligi=b.get("message-id", ""), basvurular=b.get("references", ""),
        )
        duzler, htmller, ekler = [], [], []
        _parcalari_ayir(m, duzler, htmller, ekler)
        ileti.duz, ileti.html = "\n".join(duzler), "\n".join(htmller)
        for sira, (ad, tur, veri) in enumerate(ekler):
            # Ek verisi bellekte tutulmaz; istenince e-posta yeniden indirilir.
            ileti.ekler.append(Ek(ad, tur, len(veri), indir=lambda s=sira: self._ek_indir(ozet.kimlik, s)))
        return ileti

    def _ek_indir(self, kimlik, sira):
        ekler = []
        _parcalari_ayir(self._ham_ileti(kimlik), [], [], ekler)
        return ekler[sira][2]

    # Değiştirme

    def okundu_yap(self, ozetler, okundu):
        with self._oturum() as imap:
            for ham, uidler in _grupla(o.kimlik for o in ozetler).items():
                self._ac_ve_denetle(imap, ham, uidler, yaz=True)
                self._tamam(imap.uid("STORE", _kume(uidler), "+FLAGS.SILENT" if okundu else "-FLAGS.SILENT", "(\\Seen)"))

    def _tasi(self, imap, ham, uidler, hedef):
        """Taşır; hedefteki yeni kimlikleri, sunucu bildirmiyorsa None döndürür."""
        self._ac_ve_denetle(imap, ham, uidler, yaz=True)
        imap.response("COPYUID")  # Önceki işlemden kalanı temizle.
        if "MOVE" in imap.capabilities:
            self._tamam(imap.uid("MOVE", _kume(uidler), _tirnakla(hedef)))
            kod = imap.response("COPYUID")[1]
        else:
            self._tamam(imap.uid("COPY", _kume(uidler), _tirnakla(hedef)))
            kod = imap.response("COPYUID")[1]
            self._kaldir(imap, uidler)
        kod = next((k for k in kod or () if k), None)
        if not kod:
            return None
        gecerlilik, _kaynak, yeni = kod.decode("ascii").split()
        return ["%s:%d:%s" % (gecerlilik, u, hedef) for u in _uid_araligi(yeni)]

    def _kaldir(self, imap, uidler):
        self._tamam(imap.uid("STORE", _kume(uidler), "+FLAGS.SILENT", "(\\Deleted)"))
        # Düz EXPUNGE başka programların işaretlediği e-postaları da silerdi.
        if "UIDPLUS" in imap.capabilities:
            self._tamam(imap.uid("EXPUNGE", _kume(uidler)))

    def cope_tasi(self, ozetler):
        """Çöpe taşır; copten_al için gereken bilgiyi döndürür."""
        geri = []
        with self._oturum() as imap:
            cop = self._ham_ad(imap, COP)
            for ham, uidler in _grupla(o.kimlik for o in ozetler).items():
                geri.append((ham, self._tasi(imap, ham, uidler, cop)))
        return geri

    def copten_al(self, geri):
        if any(yeni is None for _ham, yeni in geri):
            raise PostaHatasi(_("This server does not support undoing deletion. The email is in the Trash folder."))
        with self._oturum() as imap:
            for hedef, kimlikler in geri:
                for ham, uidler in _grupla(kimlikler).items():
                    self._tasi(imap, ham, uidler, hedef)

    # Yazma

    def _smtp_oturumu(self):
        try:
            if self._smtp_kapisi == 465:
                smtp = smtplib.SMTP_SSL(self._smtp_adi, 465, timeout=ZAMAN_ASIMI, context=ssl_baglami())
            else:
                smtp = smtplib.SMTP(self._smtp_adi, self._smtp_kapisi, timeout=ZAMAN_ASIMI)
                smtp.starttls(context=ssl_baglami())
            smtp.login(self.adres, self._sifre)
            return smtp
        except (smtplib.SMTPAuthenticationError, UnicodeError) as e:
            raise GirisHatasi(_("Could not sign in to the outgoing server. Check the app password.")) from e
        except (OSError, smtplib.SMTPException) as e:
            raise PostaHatasi(_("Could not connect to the outgoing server: {sunucu}").format(sunucu=self._smtp_adi)) from e

    def _tamamla(self, ham):
        """Gmail'in kendisinin eklediği başlıkları ekler; (ileti, ileti kimliği) döndürür."""
        kimlik = make_msgid(domain=self.adres.rpartition("@")[2])
        ust = "From: %s\r\nDate: %s\r\nMessage-ID: %s\r\n" % (self.adres, formatdate(localtime=True), kimlik)
        return ust.encode("ascii") + ham, kimlik

    def gonder(self, ham, konusma=None):
        ham, kimlik = self._tamamla(ham)
        basliklar, ayrac, govde = ham.partition(b"\r\n\r\n")
        m = email.message_from_bytes(basliklar + b"\r\n\r\n", policy=email.policy.default)
        alicilar = list(dict.fromkeys(
            a.addr_spec for ad in ("To", "Cc", "Bcc") if m[ad] for a in m[ad].addresses))
        gizlisiz = re.sub(rb"(?im)^Bcc:.*\r\n(?:[ \t].*\r\n)*", b"", basliklar + b"\r\n")
        smtp = self._smtp_oturumu()
        try:
            reddedilen = smtp.sendmail(self.adres, alicilar, gizlisiz + b"\r\n" + govde)
        except smtplib.SMTPRecipientsRefused as e:
            raise PostaHatasi(_("The server did not accept the recipient addresses: {adresler}").format(
                adresler=", ".join(e.recipients))) from e
        except (OSError, smtplib.SMTPException) as e:
            raise PostaHatasi(_("The email could not be sent. {ayrinti}").format(ayrinti=e)) from e
        finally:
            smtp.close()
        try:
            self._gonderilenlere_ekle(ham, kimlik)
        except PostaHatasi:
            pass  # E-posta gitti; kopyanın saklanamaması yeniden göndermeye yol açmamalı.
        if reddedilen:
            return _("These addresses were not accepted: {adresler}").format(adresler=", ".join(reddedilen))

    def _gonderilenlere_ekle(self, ham, kimlik):
        """Sunucu kendisi saklamadıysa kopyayı Gönderilenler'e ekler."""
        time.sleep(3)
        with self._oturum() as imap:
            klasor = self._ham_ad(imap, GONDERILEN)
            self._sec(imap, klasor)
            if not self._tamam(imap.uid("SEARCH", "HEADER", "Message-ID", _tirnakla(kimlik)))[0]:
                self._tamam(imap.append(_tirnakla(klasor), "(\\Seen)", None, ham))

    def taslak_kaydet(self, ham, konusma=None, taslak=None):
        ham, kimlik = self._tamamla(ham)
        with self._oturum() as imap:
            klasor = self._ham_ad(imap, TASLAK)
            self._tamam(imap.append(_tirnakla(klasor), "(\\Draft \\Seen)", None, ham))
            gecerlilik = self._sec(imap, klasor)
            uidler = self._tamam(imap.uid("SEARCH", "HEADER", "Message-ID", _tirnakla(kimlik)))[0].split()
            if not uidler:
                raise PostaHatasi(_("The draft was saved but could not be found on the server."))
            if taslak:
                self._taslagi_kaldir(imap, taslak)
        return "%s:%s:%s" % (gecerlilik, uidler[-1].decode(), klasor)

    def _taslagi_kaldir(self, imap, taslak):
        for ham, uidler in _grupla([taslak]).items():
            if self.saglayici == GMAIL_SIFRE:
                # Gmail klasörden kaldırılanı Tüm Postalar'da tutabilir; çöpten silinen gerçekten silinir.
                yeni = self._tasi(imap, ham, uidler, self._ham_ad(imap, COP))
                if not yeni:
                    return
                (ham, uidler), = _grupla(yeni).items()
            self._ac_ve_denetle(imap, ham, uidler, yaz=True)
            self._kaldir(imap, uidler)

    def taslak_sil(self, taslak):
        with self._oturum() as imap:
            self._taslagi_kaldir(imap, taslak)

    def taslak_kimligi(self, ozet):
        return ozet.kimlik

    def izni_iptal_et(self):
        """Uygulama şifresini yalnızca kullanıcı, sağlayıcının sayfasından iptal edebilir."""
        with self._kilit:
            if self._baglanti is not None:
                self._kapat(self._baglanti)
                self._baglanti = None


def _grupla(kimlikler):
    """Kimlikleri klasöre göre {ham ad: [(uidvalidity, uid)]} olarak ayırır."""
    sonuc = {}
    for k in kimlikler:
        gecerlilik, uid, ham = k.split(":", 2)
        sonuc.setdefault(ham, []).append((gecerlilik, int(uid)))
    return sonuc


def _kume(uidler):
    return ",".join(str(u) for _g, u in uidler)


def _basliklar(m):
    return sade_basliklar({"headers": [{"name": ad, "value": str(deger)} for ad, deger in m.items()]})


def _parcalari_ayir(parca, duzler, htmller, ekler):
    tur = parca.get_content_type()
    if tur != "message/rfc822" and parca.is_multipart():
        for alt in parca.get_payload():
            _parcalari_ayir(alt, duzler, htmller, ekler)
        return
    ekli = parca.get_content_disposition() == "attachment"
    ad = parca.get_filename() or ""
    if "=?" in ad:
        ad = sade_basliklar({"headers": [{"name": "ad", "value": ad}]})["ad"]
    if tur == "message/rfc822":
        ic = parca.get_payload()
        veri = ic[0].as_bytes() if isinstance(ic, list) and ic else b""
        ekler.append((ad or _("forwarded email") + ".eml", tur, veri))
        return
    veri = parca.get_payload(decode=True) or b""
    if tur in ("text/plain", "text/html") and not ad and not ekli:
        (htmller if tur == "text/html" else duzler).append(metin_coz(veri, str(parca.get("Content-Type", ""))))
    elif not (tur.startswith("image/") and parca.get("Content-ID") and not ekli):
        ekler.append((ad or _("unnamed attachment"), tur, veri))
