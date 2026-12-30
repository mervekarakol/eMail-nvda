# -*- coding: utf-8 -*-
"""Gmail hesabı.

Pencereler yalnızca buradaki genel yöntemleri kullanır. Yeni bir sağlayıcı aynı
yöntemleri sunan bir sınıf yazılıp accounts.SAGLAYICILAR listesine eklenerek bağlanır.
"""

import base64
import email
import email.header
import json
import re
import secrets
import threading
import time
import urllib.parse
from dataclasses import dataclass, replace

import addonHandler

from . import google_login
from .messages import Ek, Ileti, Ozet
from .net import GirisHatasi, HttpHatasi, PostaHatasi, istek

addonHandler.initTranslation()

KOK = "https://gmail.googleapis.com"
KULLANICI = "/gmail/v1/users/me"
# Google hesap başına dakikada 6000 birim verir: "metadata" 20, "full" 60 birimdir.
# Büyük toplu istekler ayrıca eşzamanlı istek sınırına takılır.
TOPLU_SINIR = 20
OZET_SORGUSU = urllib.parse.urlencode({
    "format": "metadata",
    "metadataHeaders": ["From", "To", "Subject"],
    "fields": "id,threadId,labelIds,internalDate,payload/headers",
}, doseq=True)
OZET_BELLEGI_SINIRI = 5000

GELEN = "INBOX"
TASLAK = "DRAFT"
COP = "TRASH"
GONDERILEN = "SENT"
TUMU = ""


@dataclass
class Klasor:
    kimlik: str
    ad: str
    okunmamis: int = 0


SISTEM_KLASORLERI = (
    (GELEN, _("Inbox")),
    ("STARRED", _("Starred")),
    (GONDERILEN, _("Sent")),
    (TASLAK, _("Drafts")),
    (TUMU, _("All Mail")),
    ("SPAM", _("Spam")),
    (COP, _("Trash")),
)


def _b64(metin):
    return base64.urlsafe_b64decode(metin + "=" * (-len(metin) % 4))


def _yol(deger):
    return urllib.parse.quote(deger, safe="")


class GmailHesabi:
    saglayici = "gmail"

    def __init__(self, adres, istemci, yenileme):
        self.adres = adres
        self._istemci = istemci
        self._yenileme = yenileme
        self._erisim = None
        self._bitis = 0
        self._kilit = threading.Lock()
        self._ozet_bellegi = {}

    # Ağ

    def _yetki(self, eskisi=None):
        with self._kilit:
            if self._erisim is None or self._erisim == eskisi or time.monotonic() > self._bitis:
                if not self._yenileme or not self._istemci:
                    raise GirisHatasi(_("The sign-in information for this account could not be read. Add the account again."))
                self._erisim, sure = google_login.erisim_anahtari_al(self._istemci, self._yenileme)
                self._bitis = time.monotonic() + max(60, sure - 120)
            return self._erisim

    def _gonder(self, yontem, yol, govde=None, tur="application/json", **sorgu):
        adres = KOK + yol
        if sorgu:
            adres += "?" + urllib.parse.urlencode({k: v for k, v in sorgu.items() if v is not None}, doseq=True)
        anahtar = self._yetki()
        yenilendi = False
        for deneme in range(4):
            basliklar = {"Authorization": "Bearer " + anahtar}
            if govde is not None:
                basliklar["Content-Type"] = tur
            elif yontem != "GET":
                basliklar["Content-Length"] = "0"
            try:
                return istek(yontem, adres, govde, basliklar, 120 if govde and len(govde) > 100000 else 30)
            except HttpHatasi as e:
                if e.kod == 401 and not yenilendi:
                    yenilendi = True
                    anahtar = self._yetki(eskisi=anahtar)
                    continue
                # Sunucu hatasında gönderme yinelenmez: ileti iki kez gidebilir.
                tekrar = self._kota_hatasi(e) or (e.kod >= 500 and yontem == "GET")
                if tekrar and deneme < 3:
                    time.sleep(2 ** deneme)
                    continue
                raise self._hata(e) from e
        raise self._yogun()

    @staticmethod
    def _yogun():
        return PostaHatasi(_("Google's per-minute request limit was reached. Wait a minute and refresh with F5."))

    @staticmethod
    def _kota_hatasi(e):
        return e.kod == 429 or (e.kod == 403 and b"ateLimitExceeded" in e.govde)

    @classmethod
    def _hata(cls, e):
        if cls._kota_hatasi(e):
            return cls._yogun()
        if e.kod == 401:
            return GirisHatasi(_("The Google sign-in is not valid. Add the account again."))
        if e.kod == 403 and (b"accessNotConfigured" in e.govde or b"SERVICE_DISABLED" in e.govde):
            return PostaHatasi(_("The Gmail API is not enabled in your Google project. See the setup steps in the user guide."))
        if e.kod == 404:
            return PostaHatasi(_("The email was not found. It may have been deleted or moved."))
        try:
            ayrinti = json.loads(e.govde)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            ayrinti = ""
        return PostaHatasi(_("Gmail error {kod}. {ayrinti}").format(kod=e.kod, ayrinti=ayrinti).strip())

    def _json(self, yontem, yol, veri=None, **sorgu):
        govde = json.dumps(veri).encode("utf-8") if veri is not None else None
        yanit = self._gonder(yontem, KULLANICI + yol, govde, **sorgu)[1]
        return json.loads(yanit) if yanit.strip() else {}

    # Klasörler

    def adresi_ogren(self):
        self.adres = self._json("GET", "/profile")["emailAddress"]
        return self.adres

    def klasorler(self):
        etiketler = self._json("GET", "/labels").get("labels", [])
        gelen = self._json("GET", "/labels/" + GELEN)
        sonuc = [Klasor(k, ad) for k, ad in SISTEM_KLASORLERI]
        sonuc[0].okunmamis = gelen.get("messagesUnread", 0)
        ozel = [Klasor(e["id"], e["name"]) for e in etiketler if e.get("type") == "user"]
        return sonuc + sorted(ozel, key=lambda k: k.ad.casefold())

    # Listeleme

    def listele(self, klasor, sayi, sayfa=None, arama=None):
        """(özetler, sonraki sayfa) döndürür; en yeni önce."""
        anahtar, atlanan = sayfa or (None, 0)
        kimlikler, sonraki = self._kimlikler(klasor, sayi, anahtar, arama)
        if not kimlikler:
            return [], None
        ozetler = self.ozetler(kimlikler)
        # Bellekteki özetlerin okunma durumu eskimiş olabilir. İlk N e-postanın
        # okunmamışları, okunmamışların ilk N tanesi içindedir; iki ucuz sorgu yeter.
        sinir = min(500, atlanan + len(kimlikler))
        okunmamis = set(self._kimlikler(klasor, sinir, arama=arama, ek_etiket="UNREAD")[0])
        ekliler = set(self._kimlikler(
            klasor, sinir, arama=("(%s) " % arama if arama else "") + "has:attachment")[0])
        ozetler = [
            replace(o, okunmadi=o.kimlik in okunmamis, ek_var=o.kimlik in ekliler) for o in ozetler
        ]
        return ozetler, (sonraki, atlanan + len(kimlikler)) if sonraki else None

    def _kimlikler(self, klasor, sayi, anahtar=None, arama=None, ek_etiket=None):
        yanit = self._json(
            "GET", "/messages",
            maxResults=sayi,
            pageToken=anahtar,
            q=arama or None,
            labelIds=[e for e in (klasor, ek_etiket) if e] or None,
            includeSpamTrash="true" if klasor in ("SPAM", COP) else None,
        )
        return [m["id"] for m in yanit.get("messages", [])], yanit.get("nextPageToken")

    def ozetler(self, kimlikler):
        if len(self._ozet_bellegi) > OZET_BELLEGI_SINIRI:
            self._ozet_bellegi = {}
        # Yarıda kalan yüklemede alınanlar bellekte kalır, yeniden istenmez.
        bulunan = self._ozet_bellegi
        kalan = [k for k in kimlikler if k not in bulunan]
        for deneme in range(5):
            if not kalan:
                break
            if deneme:
                time.sleep(2 ** (deneme - 1))
            yinelenecek = []
            for i in range(0, len(kalan), TOPLU_SINIR):
                yinelenecek += self._toplu_al(kalan[i:i + TOPLU_SINIR], bulunan)
            kalan = yinelenecek
        if kalan:
            raise self._yogun()
        return [bulunan[k] for k in kimlikler if k in bulunan]

    def _toplu_al(self, kimlikler, bulunan):
        """Özetleri tek istekte alır; yeniden denenmesi gerekenleri döndürür."""
        sinir = "eposta_" + secrets.token_hex(12)
        parcalar = []
        for sira, kimlik in enumerate(kimlikler):
            parcalar.append(
                "--%s\r\nContent-Type: application/http\r\nContent-ID: <%d>\r\n\r\n"
                "GET %s/messages/%s?%s\r\n\r\n" % (sinir, sira, KULLANICI, _yol(kimlik), OZET_SORGUSU)
            )
        govde = ("".join(parcalar) + "--%s--\r\n" % sinir).encode("ascii")
        basliklar, veri = self._gonder("POST", "/batch/gmail/v1", govde, "multipart/mixed; boundary=" + sinir)
        zarf = b"Content-Type: " + basliklar["Content-Type"].encode("latin-1") + b"\r\n\r\n" + veri
        gorulen, yinelenecek = set(), []
        for parca in email.message_from_bytes(zarf).walk():
            if parca.get_content_type() != "application/http":
                continue
            sira = re.search(r"(\d+)>?\s*$", parca.get("Content-ID", ""))
            if not sira:
                continue
            kimlik = kimlikler[int(sira.group(1))]
            gorulen.add(kimlik)
            ham = parca.get_payload(decode=True).replace(b"\r\n", b"\n").lstrip()
            ust, _ayrac, icerik = ham.partition(b"\n\n")
            kod = int(ust.split(None, 2)[1])
            if kod == 200:
                bulunan[kimlik] = self._ozet(json.loads(icerik))
            elif self._kota_hatasi(HttpHatasi(kod, icerik)) or kod >= 500:
                yinelenecek.append(kimlik)
            elif kod != 404:
                raise self._hata(HttpHatasi(kod, icerik))
        return yinelenecek + [k for k in kimlikler if k not in gorulen]

    def _ozet(self, m):
        yuk = m.get("payload", {})
        b = sade_basliklar(yuk)
        etiketler = m.get("labelIds", [])
        return Ozet(
            hesap=self,
            kimlik=m["id"],
            konusma=m.get("threadId", ""),
            kimden=b.get("from", ""),
            kime=b.get("to", ""),
            konu=b.get("subject", ""),
            zaman=int(m.get("internalDate", 0)) / 1000,
            okunmadi="UNREAD" in etiketler,
            ek_var=False,
            gelen_kutusunda=GELEN in etiketler,
        )

    def yeni_okunmamislar(self, sayi=10):
        yanit = self._json("GET", "/messages", maxResults=sayi, labelIds=[GELEN, "UNREAD"])
        return [m["id"] for m in yanit.get("messages", [])]

    # Okuma

    def ac(self, ozet):
        m = self._json("GET", "/messages/" + _yol(ozet.kimlik), format="full")
        yuk = m.get("payload", {})
        b = sade_basliklar(yuk)
        ileti = Ileti(
            ozet=ozet,
            kimden=b.get("from", ""),
            kime=b.get("to", ""),
            bilgi=b.get("cc", ""),
            gizli=b.get("bcc", ""),
            yanit_adresi=b.get("reply-to", ""),
            konu=b.get("subject", ""),
            ileti_kimligi=b.get("message-id", ""),
            basvurular=b.get("references", ""),
        )
        duzler, htmller = [], []
        self._parcalari_ayir(ozet.kimlik, yuk, duzler, htmller, ileti.ekler)
        ileti.duz = "\n".join(duzler)
        ileti.html = "\n".join(htmller)
        return ileti

    def _parcalari_ayir(self, kimlik, parca, duzler, htmller, ekler):
        tur = parca.get("mimeType", "").lower()
        ad = parca.get("filename", "")
        b = sade_basliklar(parca)
        govde = parca.get("body", {})
        ekli = b.get("content-disposition", "").lower().startswith("attachment")
        if tur in ("text/plain", "text/html") and not ad and not ekli:
            if govde.get("data"):
                veri = _b64(govde["data"])
            elif govde.get("attachmentId"):
                veri = self._ek_indir(kimlik, govde["attachmentId"])
            else:
                return
            (htmller if tur == "text/html" else duzler).append(metin_coz(veri, b.get("content-type", "")))
            return
        if tur.startswith("multipart/"):
            for alt in parca.get("parts", []):
                self._parcalari_ayir(kimlik, alt, duzler, htmller, ekler)
            return
        # Metnin içine gömülü resimler ek sayılmaz.
        if tur.startswith("image/") and b.get("content-id") and not ekli:
            return
        ek_kimligi = govde.get("attachmentId")
        if ek_kimligi or govde.get("data"):
            veri = _b64(govde["data"]) if govde.get("data") else None
            ekler.append(Ek(
                ad or (_("forwarded email") + ".eml" if tur == "message/rfc822" else _("unnamed attachment")),
                tur or "application/octet-stream",
                govde.get("size", 0),
                indir=lambda: self._ek_indir(kimlik, ek_kimligi),
                _veri=veri,
            ))
        elif tur == "message/rfc822":
            for alt in parca.get("parts", []):
                self._parcalari_ayir(kimlik, alt, duzler, htmller, ekler)

    def _ek_indir(self, kimlik, ek_kimligi):
        yanit = self._json("GET", "/messages/%s/attachments/%s" % (_yol(kimlik), _yol(ek_kimligi)))
        return _b64(yanit.get("data", ""))

    # Değiştirme

    def okundu_yap(self, ozetler, okundu):
        alan = "removeLabelIds" if okundu else "addLabelIds"
        self._json("POST", "/messages/batchModify", {"ids": [o.kimlik for o in ozetler], alan: ["UNREAD"]})

    def cope_tasi(self, ozetler):
        """Çöpe taşır; copten_al için gereken bilgiyi döndürür."""
        for o in ozetler:
            self._json("POST", "/messages/%s/trash" % _yol(o.kimlik))
        return [(o.kimlik, o.gelen_kutusunda) for o in ozetler]

    def copten_al(self, geri):
        for kimlik, _gelen in geri:
            self._json("POST", "/messages/%s/untrash" % _yol(kimlik))
        # Çöpten çıkarma, gelen kutusu etiketini her zaman geri koymaz.
        gelenler = [kimlik for kimlik, gelen in geri if gelen]
        if gelenler:
            self._json("POST", "/messages/batchModify", {"ids": gelenler, "addLabelIds": [GELEN]})

    # Yazma

    def _yukle(self, yontem, yol, ham, ust_veri):
        sinir = "eposta_" + secrets.token_hex(16)
        govde = (
            "--%s\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n%s\r\n"
            "--%s\r\nContent-Type: message/rfc822\r\n\r\n" % (sinir, json.dumps(ust_veri), sinir)
        ).encode("ascii") + ham + ("\r\n--%s--\r\n" % sinir).encode("ascii")
        yanit = self._gonder(
            yontem, "/upload" + KULLANICI + yol, govde,
            "multipart/related; boundary=" + sinir, uploadType="multipart",
        )[1]
        return json.loads(yanit)

    def gonder(self, ham, konusma=None):
        self._yukle("POST", "/messages/send", ham, {"threadId": konusma} if konusma else {})

    def taslak_kaydet(self, ham, konusma=None, taslak=None):
        """Taslağı kaydeder veya günceller; taslak kimliğini döndürür."""
        ust = {"message": {"threadId": konusma} if konusma else {}}
        if taslak:
            return self._yukle("PUT", "/drafts/" + _yol(taslak), ham, ust)["id"]
        return self._yukle("POST", "/drafts", ham, ust)["id"]

    def taslak_sil(self, taslak):
        self._json("DELETE", "/drafts/" + _yol(taslak))

    def taslak_kimligi(self, ozet):
        sayfa = None
        while True:
            yanit = self._json("GET", "/drafts", maxResults=500, pageToken=sayfa)
            for t in yanit.get("drafts", []):
                if t["message"]["id"] == ozet.kimlik:
                    return t["id"]
            sayfa = yanit.get("nextPageToken")
            if not sayfa:
                raise PostaHatasi(_("The draft was not found. Refresh the list."))

    def izni_iptal_et(self):
        if self._yenileme:
            google_login.izni_iptal_et(self._yenileme)


def sade_basliklar(parca):
    sonuc = {}
    for b in parca.get("headers", []):
        ad = b["name"].lower()
        if ad not in sonuc:
            deger = b["value"]
            if "=?" in deger:
                try:
                    deger = str(email.header.make_header(email.header.decode_header(deger)))
                except (ValueError, LookupError, email.errors.HeaderParseError):
                    pass
            sonuc[ad] = " ".join(deger.split())
    return sonuc


def metin_coz(veri, icerik_turu):
    m = re.search(r'charset\s*=\s*"?([\w.:-]+)', icerik_turu, re.I)
    for kodlama in ("utf-8", m.group(1) if m else "cp1254"):
        try:
            return veri.decode(kodlama)
        except (UnicodeDecodeError, LookupError):
            pass
    return veri.decode("cp1254", "replace")
