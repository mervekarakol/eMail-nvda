# E Mail – NVDA eklentisi

[English description below](#e-mail--nvda-add-on)

E Mail, e-posta hesaplarınızı NVDA içinden sade ve erişilebilir bir pencereyle kullanmanızı sağlar. Karmaşık menüler ve web sayfaları arasında kaybolmadan e-posta okuyabilir, yanıtlayabilir, yazabilir ve ek gönderebilirsiniz.

## Özellikler

- Gmail, Yandex, Yahoo, iCloud ve diğer IMAP hesapları. Outlook ve Hotmail henüz desteklenmiyor.
- Birden çok hesap ve hepsini birlikte gösteren "Tüm gelen kutuları"
- Arama, taslaklar, ekler, imza ve silmeyi geri alma
- Yeni e-postaları sesle veya konuşarak bildirme

## Gereksinim

NVDA 2026.1 veya sonrası

## Kurulum

1. Bu sayfanın Releases bölümünden `.nvda-addon` uzantılı dosyayı indirin.
2. Dosyayı açın ve NVDA'nın sorusunu onaylayın.
3. NVDA'yı yeniden başlatın.
4. **NVDA+Shift+nokta** tuşlarına basın ve Hesaplar menüsünden Hesap ekle'yi seçin.

NVDA'nın dizüstü klavye düzeninde bu tuşlar geçerli satırı okur. O düzeni kullanıyorsanız Girdi Hareketleri penceresinden başka bir kısayol atayın.

## Temel kısayollar

- Ctrl+N: Yeni e-posta
- Ctrl+R: Yanıtla
- Ctrl+Shift+R: Tümünü yanıtla
- Ctrl+Shift+F: İlet
- Ctrl+F: Ara
- Delete: Çöp kutusuna taşı
- F5: Yenile
- F1: Kılavuzun tamamı
- Ctrl+Enter: Yazma penceresinde gönder

## Gizlilik

- E-postalar bilgisayara kaydedilmez.
- Giriş anahtarları Windows hesabınıza bağlı olarak şifrelenip saklanır.
- E-postalardaki resimler yüklenmez; gönderen, e-postayı açtığınızı resimlerle izleyemez.

## Geliştiriciler için

- Eklentinin kaynağı `kaynak` klasöründedir.
- Kurulum paketini oluşturmak için PowerShell'de `.\paketle.ps1` çalıştırın.
- Testler Windows'ta Python ve wxPython ister: `python testler\test_eposta.py`

## Lisans

Telif hakkı © 2026 Merve Karakol. [GNU GPL sürüm 2](LICENSE) ile lisanslanmıştır. `vendor` klasöründeki `imaplib` ve `smtplib` modülleri Python'dan alınmıştır ve [Python lisansına](kaynak/globalPlugins/eMail/vendor/PYTHON_LICENSE.txt) tabidir. Bildirim sesi, HaelDB'nin CC0 ile yayımladığı [UI Sounds](https://opengameart.org/content/ui-sounds-0) paketinden alınmıştır.

---

# E Mail – NVDA add-on

E Mail lets you use your email accounts inside NVDA in one simple, accessible window. You can read, reply to and write emails and send attachments without getting lost in complicated menus and web pages.

## Features

- Gmail, Yandex, Yahoo, iCloud and other IMAP accounts. Outlook and Hotmail are not supported yet.
- Several accounts, with "All inboxes" showing them together
- Search, drafts, attachments, signature and undo for deletion
- New email notification by sound or speech

## Requirement

NVDA 2026.1 or later

## Installation

1. Download the `.nvda-addon` file from the Releases section of this page.
2. Open the file and confirm NVDA's question.
3. Restart NVDA.
4. Press **NVDA+Shift+period** and choose Add account in the Accounts menu.

In NVDA's laptop keyboard layout these keys read the current line. If you use that layout, assign another shortcut in the Input Gestures dialog.

## Main shortcuts

- Ctrl+N: New email
- Ctrl+R: Reply
- Ctrl+Shift+R: Reply all
- Ctrl+Shift+F: Forward
- Ctrl+F: Search
- Delete: Move to trash
- F5: Refresh
- F1: Full user guide
- Ctrl+Enter: Send, in the writing window

## Privacy

- Emails are not stored on the computer.
- Sign-in keys are stored encrypted for your Windows account.
- Images in emails are not loaded, so senders cannot use them to track that you opened an email.

## For developers

- The add-on source is in the `kaynak` folder.
- To build the installable package, run `.\paketle.ps1` in PowerShell.
- The tests need Python and wxPython on Windows: `python testler\test_eposta.py`

## License

Copyright © 2026 Merve Karakol. Licensed under the [GNU GPL version 2](LICENSE). The `imaplib` and `smtplib` modules in the `vendor` folder are taken from Python and are covered by the [Python license](kaynak/globalPlugins/eMail/vendor/PYTHON_LICENSE.txt). The notification sound is from the [UI Sounds](https://opengameart.org/content/ui-sounds-0) pack, released by HaelDB under CC0.
