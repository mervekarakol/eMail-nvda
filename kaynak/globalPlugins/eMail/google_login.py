# -*- coding: utf-8 -*-
"""Tarayıcı üzerinden Google girişi (OAuth 2.0, PKCE, yerel geri dönüş adresi).

Şifre yalnızca Google'ın sayfasına yazılır; eklentiye sadece bir izin anahtarı gelir.
"""

import base64
import hashlib
import html
import http.server
import json
import os
import secrets
import time
import urllib.parse

import addonHandler

from .net import GirisHatasi, HttpHatasi, PostaHatasi, istek

addonHandler.initTranslation()

YETKI_ADRESI = "https://accounts.google.com/o/oauth2/v2/auth"
ANAHTAR_ADRESI = "https://oauth2.googleapis.com/token"
IPTAL_ADRESI = "https://oauth2.googleapis.com/revoke"
IZIN = "https://www.googleapis.com/auth/gmail.modify"
GIRIS_SURESI = 300


class GirisIptal(Exception):
    """Kullanıcı girişten vazgeçti."""


class _Sunucu(http.server.HTTPServer):
    # Windows'ta adres paylaşımı başka programın aynı kapıyı dinlemesine izin verir.
    allow_reuse_address = False
    timeout = 0.5
    durum = ""
    sonuc = None

    def handle_error(self, request, client_address):
        pass


class _Isleyici(http.server.BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def do_GET(self):
        parca = urllib.parse.urlsplit(self.path)
        degerler = dict(urllib.parse.parse_qsl(parca.query))
        if parca.path != "/" or not secrets.compare_digest(
            degerler.get("state", "").encode("utf-8"), self.server.durum.encode("utf-8")
        ):
            self.send_error(404)
            return
        self.server.sonuc = degerler
        if "code" in degerler:
            baslik = _("Sign-in complete")
            metin = _("You can close this tab and return to the E Mail window.")
        else:
            baslik = _("Not signed in")
            metin = _("Permission was not granted. You can close this tab and try again from the E Mail window.")
        # Translators: language code of this translation, such as en or pt-BR
        sayfa = (
            '<!DOCTYPE html><html lang="%s"><head><meta charset="utf-8"><title>%s</title></head>'
            "<body><h1>%s</h1><p>%s</p></body></html>"
        ) % (_("en"), html.escape(baslik), html.escape(baslik), html.escape(metin))
        veri = sayfa.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(veri)))
        self.end_headers()
        self.wfile.write(veri)


def _anahtar_istegi(alanlar):
    veri = urllib.parse.urlencode(alanlar).encode("ascii")
    basliklar = {"Content-Type": "application/x-www-form-urlencoded"}
    try:
        yanit = istek("POST", ANAHTAR_ADRESI, veri, basliklar)[1]
    except HttpHatasi as e:
        try:
            hata = json.loads(e.govde).get("error", "")
        except (ValueError, AttributeError):
            hata = ""
        if hata == "invalid_grant":
            raise GirisHatasi(_("The Google session has expired or permission was removed. Add the account again.")) from e
        if hata in ("invalid_client", "unauthorized_client"):
            raise GirisHatasi(_("The Google app registration is not valid. Select the Google registration file again.")) from e
        raise PostaHatasi(_("Google sign-in did not respond (error {kod}).").format(kod=e.kod)) from e
    return json.loads(yanit)


def giris_yap(istemci, iptal, tarayici_ac=os.startfile):
    """Tarayıcıda giriş sayfasını açar ve kalıcı yenileme anahtarını döndürür.

    iptal: threading.Event; ayarlandığında bekleme sona erer.
    """
    kimlik, sir = istemci
    dogrulayici = secrets.token_urlsafe(64)
    ozet = hashlib.sha256(dogrulayici.encode("ascii")).digest()
    with _Sunucu(("127.0.0.1", 0), _Isleyici) as sunucu:
        sunucu.durum = secrets.token_urlsafe(32)
        donus = "http://127.0.0.1:%d/" % sunucu.server_address[1]
        tarayici_ac(YETKI_ADRESI + "?" + urllib.parse.urlencode({
            "client_id": kimlik,
            "redirect_uri": donus,
            "response_type": "code",
            "scope": IZIN,
            "state": sunucu.durum,
            "code_challenge": base64.urlsafe_b64encode(ozet).rstrip(b"=").decode("ascii"),
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent select_account",
        }))
        bitis = time.monotonic() + GIRIS_SURESI
        while sunucu.sonuc is None:
            if iptal.is_set():
                raise GirisIptal()
            if time.monotonic() > bitis:
                raise PostaHatasi(_("Sign-in was not completed within five minutes. Try again."))
            sunucu.handle_request()
        sonuc = sunucu.sonuc
    if "code" not in sonuc:
        raise PostaHatasi(_("Permission to access the Google account was not granted."))
    yanit = _anahtar_istegi({
        "client_id": kimlik,
        "client_secret": sir,
        "code": sonuc["code"],
        "code_verifier": dogrulayici,
        "redirect_uri": donus,
        "grant_type": "authorization_code",
    })
    if IZIN not in yanit.get("scope", "").split():
        raise PostaHatasi(_("The Gmail access permission was not checked. Try again and check the permission box."))
    if not yanit.get("refresh_token"):
        raise PostaHatasi(_("Google did not provide a permanent sign-in key. Try again."))
    return yanit["refresh_token"]


def erisim_anahtari_al(istemci, yenileme):
    """(erişim anahtarı, geçerlilik süresi saniye) döndürür."""
    kimlik, sir = istemci
    yanit = _anahtar_istegi({
        "client_id": kimlik,
        "client_secret": sir,
        "refresh_token": yenileme,
        "grant_type": "refresh_token",
    })
    return yanit["access_token"], int(yanit.get("expires_in", 3600))


def izni_iptal_et(yenileme):
    """Hesap kaldırılırken Google tarafındaki izni de geri alır."""
    istek("POST", IPTAL_ADRESI, urllib.parse.urlencode({"token": yenileme}).encode("ascii"),
          {"Content-Type": "application/x-www-form-urlencoded"})
