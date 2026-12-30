# -*- coding: utf-8 -*-
"""Sağlayıcılardan bağımsız ileti modeli, metin dönüştürme ve ileti oluşturma."""

import datetime
import html
import mimetypes
import os
import re
from dataclasses import dataclass, field
from email.header import Header
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import getaddresses
from html.parser import HTMLParser

import addonHandler

from .net import PostaHatasi

addonHandler.initTranslation()

AZAMI_ILETI_BOYUTU = 25 * 1024 * 1024


@dataclass
class Ozet:
    """Listede gösterilen e-posta bilgisi."""

    hesap: object
    kimlik: str
    konusma: str
    kimden: str
    kime: str
    konu: str
    zaman: float
    okunmadi: bool
    ek_var: bool
    gelen_kutusunda: bool = False


@dataclass
class Ek:
    """Gelen e-postadaki, istenince indirilen veya diskteki ek."""

    ad: str
    tur: str = "application/octet-stream"
    boyut: int = 0
    yol: str = ""
    indir: object = None
    _veri: bytes = None

    def oku(self):
        if self._veri is None:
            if self.yol:
                try:
                    with open(self.yol, "rb") as f:
                        return f.read()
                except OSError as e:
                    raise PostaHatasi(_("The attachment could not be read: {ad}").format(ad=self.ad)) from e
            self._veri = self.indir()
        return self._veri

    @classmethod
    def dosyadan(cls, yol):
        tur = mimetypes.guess_type(yol)[0] or "application/octet-stream"
        return cls(os.path.basename(yol), tur, os.path.getsize(yol), yol)


@dataclass
class Ileti:
    """Açılmış e-posta."""

    ozet: Ozet
    kimden: str = ""
    kime: str = ""
    bilgi: str = ""
    gizli: str = ""
    yanit_adresi: str = ""
    konu: str = ""
    ileti_kimligi: str = ""
    basvurular: str = ""
    duz: str = ""
    html: str = ""
    ekler: list = field(default_factory=list)

    @property
    def metin(self):
        # HTML varsa ondan üretilen metin, gönderenin çoğu zaman özensiz
        # bıraktığı düz metin sürümünden daha eksiksizdir.
        if self.html:
            metin = htmlden_metne(self.html)
            if metin:
                return metin
        return self.duz.replace("\r\n", "\n").strip()


# Gösterim

AYLAR = (
    _("January"), _("February"), _("March"), _("April"), _("May"), _("June"),
    _("July"), _("August"), _("September"), _("October"), _("November"), _("December"),
)


def tarih_yaz(zaman, simdi=None):
    t = datetime.datetime.fromtimestamp(zaman)
    simdi = simdi or datetime.datetime.now()
    saat = t.strftime("%H:%M")
    fark = (simdi.date() - t.date()).days
    if fark == 0:
        return _("Today {saat}").format(saat=saat)
    if fark == 1:
        return _("Yesterday {saat}").format(saat=saat)
    gun = "%d %s" % (t.day, AYLAR[t.month - 1])
    if t.year != simdi.year:
        gun += " %d" % t.year
    return "%s %s" % (gun, saat)


def boyut_yaz(boyut):
    # Translators: decimal separator
    if boyut >= 1024 * 1024:
        return ("%.1f MB" % (boyut / 1024 / 1024)).replace(".", _("."))
    return "%d KB" % max(1, round(boyut / 1024))


def kisa_ad(adresler):
    """Adres başlığından okunması kolay ad listesi çıkarır."""
    return ", ".join(ad or adres for ad, adres in getaddresses([adresler]) if ad or adres)


# HTML

_BLOKLAR = {
    "address", "article", "aside", "blockquote", "br", "center", "dd", "div", "dl", "dt",
    "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main",
    "ol", "p", "pre", "section", "table", "tr", "ul",
}
_BOS_ETIKETLER = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr",
}
_ATLANANLAR = {"head", "script", "style", "template", "title"}
_GIZLI = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)
_GORUNMEYENLER = re.compile("[\u00ad\u034f\u200b-\u200f\u2060-\u2064\ufeff]")


class _MetinCikarici(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parcalar = []
        self._atlanan = None
        self._derinlik = 0

    def handle_starttag(self, etiket, ozellikler):
        if self._atlanan:
            if etiket == self._atlanan:
                self._derinlik += 1
            return
        ozellikler = dict(ozellikler)
        if etiket not in _BOS_ETIKETLER and (
            etiket in _ATLANANLAR or _GIZLI.search(ozellikler.get("style") or "")
        ):
            self._atlanan = etiket
            self._derinlik = 1
            return
        if etiket in _BLOKLAR:
            self.parcalar.append("\n")
        if etiket == "li":
            self.parcalar.append("• ")
        elif etiket in ("td", "th"):
            self.parcalar.append(" ")
        elif etiket == "img" and (ozellikler.get("alt") or "").strip():
            self.parcalar.append(" %s " % ozellikler["alt"].strip())

    def handle_startendtag(self, etiket, ozellikler):
        if not self._atlanan and etiket in _BOS_ETIKETLER:
            self.handle_starttag(etiket, ozellikler)

    def handle_endtag(self, etiket):
        if self._atlanan:
            if etiket == self._atlanan:
                self._derinlik -= 1
                if not self._derinlik:
                    self._atlanan = None
            # Kapatılmamış gizli öğe iletinin kalanını yutmasın.
            elif etiket in ("body", "html") or (self._atlanan == "head" and etiket == "head"):
                self._atlanan = None
            return
        if etiket in _BLOKLAR:
            self.parcalar.append("\n")

    def handle_data(self, veri):
        if not self._atlanan:
            self.parcalar.append(re.sub(r"\s+", " ", veri))


def htmlden_metne(kaynak):
    cikarici = _MetinCikarici()
    cikarici.feed(kaynak)
    cikarici.close()
    metin = _GORUNMEYENLER.sub("", "".join(cikarici.parcalar)).replace("\xa0", " ")
    satirlar = (re.sub(r"[ \t]+", " ", s).strip() for s in metin.split("\n"))
    return "\n".join(s for s in satirlar if s and s != "•")


_IZINLI_ETIKETLER = {
    "a", "b", "blockquote", "br", "caption", "center", "code", "dd", "div", "dl", "dt", "em",
    "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "img", "li", "ol", "p", "pre", "s", "small",
    "span", "strong", "sub", "sup", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul",
}
# Resim adresi (src) bilerek izinli değildir: uzak resimler gönderene izleme bilgisi verir.
_IZINLI_OZELLIKLER = {
    "a": {"href", "title"},
    "img": {"alt"},
    "ol": {"start"},
    "table": {"role"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan", "scope"},
}


def html_temizle(kaynak):
    import nh3
    return nh3.clean(
        kaynak,
        tags=_IZINLI_ETIKETLER,
        clean_content_tags={"script", "style", "title", "template"},
        attributes=_IZINLI_OZELLIKLER,
        url_schemes={"http", "https", "mailto"},
    )


_ADRES = re.compile(r"https?://[^\s<>\"]+")


def duz_metni_htmle(metin):
    parcalar, son = [], 0
    for m in _ADRES.finditer(metin):
        adres = m.group().rstrip(".,;:!?)]}'")
        parcalar.append(html.escape(metin[son:m.start()]))
        parcalar.append('<a href="%s">%s</a>' % (html.escape(adres), html.escape(adres)))
        son = m.start() + len(adres)
    parcalar.append(html.escape(metin[son:]))
    return "<p>%s</p>" % "".join(parcalar).replace("\r\n", "\n").replace("\n", "<br>")


def ileti_sayfasi(ileti):
    """Okuma penceresinde gösterilen tam ve güvenli HTML sayfası."""
    satirlar = [
        (_("From"), ileti.kimden),
        (_("To"), ileti.kime),
        (_("Cc"), ileti.bilgi),
        (_("Date"), tarih_yaz(ileti.ozet.zaman)),
        (_("Attachments"), ", ".join("%s (%s)" % (e.ad, boyut_yaz(e.boyut)) for e in ileti.ekler)),
    ]
    ust = "<br>".join(
        "%s: %s" % (html.escape(ad), html.escape(deger)) for ad, deger in satirlar if deger
    )
    govde = html_temizle(ileti.html) if ileti.html else duz_metni_htmle(ileti.duz)
    konu = html.escape(ileti.konu or _("(No subject)"))
    return (
        '<!DOCTYPE html><html><head><meta http-equiv="X-UA-Compatible" content="IE=edge">'
        '<meta charset="utf-8"><title>%s</title><style>body{font-family:Segoe UI,sans-serif}</style></head>'
        "<body><h1>%s</h1><p>%s</p><hr>%s</body></html>"
    ) % (konu, konu, ust, govde)


# Yazma

def _adresleri_ayir(metin):
    """Noktalı virgülü virgül gibi kabul eder; tırnak içindekilere dokunmaz."""
    sonuc, tirnakta = [], False
    for ch in metin.replace("\r", " ").replace("\n", " "):
        if ch == '"':
            tirnakta = not tirnakta
        sonuc.append("," if ch == ";" and not tirnakta else ch)
    # Sondaki veya art arda gelen virgüller hata sayılmasın.
    temiz = re.sub(r",(\s*,)+", ",", "".join(sonuc)).strip(" ,")
    return getaddresses([temiz]) if temiz else []


def adresleri_coz(metin):
    """Kullanıcının yazdığı alıcıları doğrular."""
    sonuc = []
    if metin.strip(" ,;\r\n") and not _adresleri_ayir(metin):
        raise PostaHatasi(_("Invalid email address: {adres}").format(adres=metin.strip()))
    for ad, adres in _adresleri_ayir(metin):
        try:
            if not re.fullmatch(r"[^@\s,<>]+@[^@\s,<>]+\.[^@\s,<>.]+", adres):
                raise ValueError(adres)
            sonuc.append(Address(ad, addr_spec=adres))
        except Exception as e:  # headerregistry farklı türde ayrıştırma hataları verir
            raise PostaHatasi(_("Invalid email address: {adres}").format(adres=adres or ad or metin)) from e
    return sonuc


def adres_yaz(ad, adres):
    if not ad:
        return adres
    if re.search(r'[",;<>@()\[\]:\\.]', ad):
        ad = '"%s"' % ad.replace("\\", "\\\\").replace('"', '\\"')
    return "%s <%s>" % (ad, adres)


def _kimlikler(metin):
    return re.findall(r"<[^<>\s]+>", metin or "")


def ileti_olustur(kime, bilgi, gizli, konu, metin, ekler=(), yanitlanan=None, taslak=False):
    """Gönderilmeye hazır ileti baytlarını üretir."""
    ileti = EmailMessage(policy=SMTP.clone(cte_type="7bit"))
    alici_var = False
    for baslik, deger in (("To", kime), ("Cc", bilgi), ("Bcc", gizli)):
        if taslak:
            try:
                adresler = adresleri_coz(deger)
            except PostaHatasi:
                adresler = []  # Yarım kalmış adres taslağın kaydını engellemesin.
        else:
            adresler = adresleri_coz(deger)
        if adresler:
            ileti[baslik] = adresler
            alici_var = True
    if not alici_var and not taslak:
        raise PostaHatasi(_("Enter at least one recipient."))
    ileti.set_content(metin.replace("\r\n", "\n"))
    for ek in ekler:
        ana, _ayrac, alt = ek.tur.partition("/")
        if not alt or ana in ("multipart", "message"):
            ana, alt = "application", "octet-stream"
        ileti.add_attachment(ek.oku(), maintype=ana, subtype=alt, filename=ek.ad)
    # EmailMessage uzun ve Türkçe harfli konulara fazladan boşluk eklediği için konu elle yazılır.
    konu = " ".join(konu.split())
    baslik = Header(konu, "us-ascii" if konu.isascii() else "utf-8", header_name="Subject")
    veri = ("Subject: %s\r\n" % baslik.encode(linesep="\r\n")).encode("ascii") + ileti.as_bytes()
    if yanitlanan and yanitlanan.ileti_kimligi:
        # Uzun kimlikler email paketinde bozulduğu için bu başlıklar elle yazılır.
        kimlik = _kimlikler(yanitlanan.ileti_kimligi)[:1]
        if kimlik:
            zincir = [k for k in _kimlikler(yanitlanan.basvurular) if k != kimlik[0]][-9:] + kimlik
            veri = ("In-Reply-To: %s\r\nReferences: %s\r\n" % (kimlik[0], "\r\n ".join(zincir))).encode(
                "ascii", "ignore") + veri
    if len(veri) > AZAMI_ILETI_BOYUTU:
        raise PostaHatasi(_("The attachments are too large. Their total size cannot exceed about 18 MB."))
    return veri


def yanit_alicilari(ileti, hesap_adresi, tumu):
    """(kime, bilgi) metinlerini döndürür; kullanıcının kendi adresini çıkarır."""
    ben = hesap_adresi.lower()
    asil = getaddresses([ileti.yanit_adresi or ileti.kimden])
    if getaddresses([ileti.kimden])[0:1] and getaddresses([ileti.kimden])[0][1].lower() == ben:
        asil = getaddresses([ileti.kime])  # Kendi gönderdiğim iletiyi yanıtlıyorum.
    gorulen = {ben}

    def sec(liste):
        sonuc = []
        for ad, adres in liste:
            if adres and adres.lower() not in gorulen:
                gorulen.add(adres.lower())
                sonuc.append(adres_yaz(ad, adres))
        return sonuc

    kime = sec(asil) or [adres_yaz(ad, adres) for ad, adres in asil if adres]
    bilgi = sec(getaddresses([ileti.kime, ileti.bilgi])) if tumu else []
    return ", ".join(kime), ", ".join(bilgi)


def konu_on_eki(konu, on_ek, eski_ekler):
    if re.match(r"\s*(%s)\s*:" % "|".join(eski_ekler), konu, re.I):
        return konu
    return "%s: %s" % (on_ek, konu)


def alinti(ileti):
    ust = _("{kisi} wrote ({tarih}):").format(
        tarih=tarih_yaz(ileti.ozet.zaman), kisi=ileti.kimden)
    return "%s\n%s" % (ust, "\n".join("> " + s for s in ileti.metin.split("\n")))


def iletilen_metin(ileti):
    satirlar = [
        _("---------- Forwarded email ----------"),
        _("From: {deger}").format(deger=ileti.kimden),
        _("Date: {deger}").format(deger=tarih_yaz(ileti.ozet.zaman)),
        _("Subject: {deger}").format(deger=ileti.konu),
        _("To: {deger}").format(deger=ileti.kime),
        "",
        ileti.metin,
    ]
    return "\n".join(satirlar)


# Ek kaydetme

_AYRILMIS = {"CON", "PRN", "AUX", "NUL"} | {"%s%d" % (a, i) for a in ("COM", "LPT") for i in range(1, 10)}


def guvenli_dosya_adi(ad):
    ad = re.sub(r'[<>:"/\\|?*\x00-\x1f\u202a-\u202e\u2066-\u2069]', "_", ad).strip(" .")
    govde, uzanti = os.path.splitext(ad)
    if not govde or govde.split(".")[0].strip().upper() in _AYRILMIS:
        govde = "ek_" + govde
    return govde[:120] + uzanti[:20]


def ekleri_kaydet(ekler, klasor):
    """Ekleri var olan dosyaların üzerine yazmadan kaydeder."""
    for ek in ekler:
        veri = ek.oku()
        govde, uzanti = os.path.splitext(guvenli_dosya_adi(ek.ad))
        sira = 1
        while True:
            yol = os.path.join(klasor, govde + ("" if sira == 1 else " (%d)" % sira) + uzanti)
            try:
                with open(yol, "xb") as f:
                    f.write(veri)
                break
            except FileExistsError:
                sira += 1
            except OSError as e:
                raise PostaHatasi(_("The attachment could not be saved: {ad}").format(ad=ek.ad)) from e
        try:
            # Windows'un "internetten geldi" uyarısı çalışsın.
            with open(yol + ":Zone.Identifier", "w") as f:
                f.write("[ZoneTransfer]\nZoneId=3\n")
        except OSError:
            pass
