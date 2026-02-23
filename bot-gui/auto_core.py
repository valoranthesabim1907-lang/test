"""
auto_core.py  —  Tarama motoru
──────────────────────────────
Değişiklikler:
  • driver_ac(): DrissionPage'in gömülü Chromium yerine sistem Edge/Chrome.
    Geçici izole profil + rastgele debug port → WinError 14001 ve port 9222 çakışması yok.
  • giris_dene(): login_url, hatali_kw parametreleri eklendi.
  • cikis_yap(): login_url, logout_url parametreleri eklendi.
  • stat_oku(): css selector parametresi eklendi (varsayılan .stat).
"""

import re
import os
import time
import random
import tempfile
import threading

BEKLEME          = 2
KONTROL_ARALIGI  = 7
CAPTCHA_OTOMATIK = 20

# Dışarıdan set edilen durdur event'i — bot_backend.py tarafından yönetilir
_DUR_EVENT = None


# ── TARAYICI ──────────────────────────────────────────────────

EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def _tarayici_bul():
    for p in EDGE_PATHS + CHROME_PATHS:
        if os.path.exists(p):
            return p
    raise FileNotFoundError(
        "Microsoft Edge veya Google Chrome bulunamadı.\n"
        "Lütfen sisteminizde Edge ya da Chrome yüklü olduğundan emin olun."
    )


def driver_ac(profil_adi="hc_tarama"):
    """
    Sistem tarayıcısını (Edge/Chrome) AYRI geçici bir profille açar.
    - Açık olan tarayıcıyla user-data klasörü çakışmaz.
    - Rastgele debug portu → port 9222 ve 25600 çakışması yok.
    - profil_adi: farklı oturumlar için farklı profil (tarama vs wizard).
    """
    from DrissionPage import ChromiumPage, ChromiumOptions

    tarayici = _tarayici_bul()

    # Her çalıştırmada tamamen yeni geçici profil → çakışma yok
    profil = os.path.join(tempfile.gettempdir(), f"hc_{profil_adi}_{random.randint(1000,9999)}")
    os.makedirs(profil, exist_ok=True)
    port = random.randint(19000, 49000)

    opts = ChromiumOptions()
    opts.set_browser_path(tarayici)
    opts.set_user_data_path(profil)
    opts.set_local_port(port)
    opts.set_argument("--profile-directory=Default")
    opts.set_argument("--start-maximized")
    # -- Bot tespitini en aza indir --
    opts.set_argument("--disable-blink-features=AutomationControlled")
    opts.set_argument("--disable-save-password-bubble")
    opts.set_argument("--no-first-run")
    opts.set_argument("--no-default-browser-check")
    # --no-sandbox KALDIRILDI: Cloudflare bunu bot sinyali olarak algilar
    opts.set_argument("--disable-dev-shm-usage")
    opts.set_argument("--disable-extensions")
    opts.set_argument("--disable-plugins")
    opts.set_argument("--disable-default-apps")
    opts.set_argument("--disable-component-extensions-with-background-pages")
    opts.set_argument("--no-pings")
    opts.set_argument("--disable-background-networking")
    opts.set_argument("--disable-sync")
    opts.set_argument("--disable-infobars")
    opts.set_pref("credentials_enable_service", False)
    opts.set_pref("profile.password_manager_enabled", False)
    opts.set_pref("profile.password_manager_leak_detection", False)
    opts.set_pref("intl.accept_languages", "tr-TR,tr,en-US,en")

    page = ChromiumPage(addr_or_opts=opts)

    # navigator.webdriver = false yap (Cloudflare bunu kontrol eder)
    STEALTH_JS = (
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        "Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});"
        "Object.defineProperty(navigator, 'languages', {get: () => ['tr-TR','tr','en-US','en']});"
        "window.chrome = {runtime: {}};"
    )
    try:
        page.run_js(STEALTH_JS)
    except Exception:
        pass

    # Acilista gelen ekstra sekmeleri kapat
    try:
        time.sleep(0.5)
        tabs = page.get_tabs()
        for tab in tabs[1:]:
            try:
                tab.close()
            except Exception:
                pass
    except Exception:
        pass

    return page


# ── YARDIMCI ──────────────────────────────────────────────────

def email_gecerli_mi(email: str) -> bool:
    return bool(re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email.strip()))


# ── CAPTCHA ───────────────────────────────────────────────────

def captcha_token_dolu_mu(page) -> bool:
    try:
        token = page.run_js(
            "var el=document.getElementById('g-recaptcha-response');"
            "return el ? el.value : '';"
        )
        return bool(token and len(str(token)) > 20)
    except Exception:
        return False

def captcha_var_mi(page) -> bool:
    try:
        return page.ele("css:iframe[src*='recaptcha']", timeout=2) is not None
    except Exception:
        return False

def checkbox_tikla(page) -> bool:
    try:
        page.wait.doc_loaded()
        iframe = page.get_frame("css:iframe[src*='recaptcha/api2/anchor']")
        if not iframe:
            return False
        checkbox = iframe.ele("#recaptcha-anchor", timeout=5)
        if not checkbox:
            return False
        checkbox.click()
        time.sleep(2)
        return checkbox.attr("aria-checked") == "true"
    except Exception:
        return False

def checkbox_durumu(page):
    try:
        iframe = page.get_frame("css:iframe[src*='recaptcha/api2/anchor']")
        if not iframe: return None
        checkbox = iframe.ele("#recaptcha-anchor", timeout=3)
        if not checkbox: return None
        return checkbox.attr("aria-checked")
    except Exception:
        return None

def bframe_gozukuyor_mu(page) -> bool:
    try:
        sonuc = page.run_js("""
            var f = document.querySelector('iframe[src*="recaptcha/api2/bframe"]');
            if (!f) return false;
            var r = f.getBoundingClientRect();
            return r.width > 50 && r.height > 50 && r.top >= 0;
        """)
        return bool(sonuc)
    except Exception:
        return False

def manuel_bekle(page):
    enter_basildi = [False]
    def bekle():
        input()
        enter_basildi[0] = True
    threading.Thread(target=bekle, daemon=True).start()
    while True:
        if _DUR_EVENT and _DUR_EVENT.is_set():
            return
        if captcha_token_dolu_mu(page) or enter_basildi[0]:
            return
        time.sleep(2)

def captcha_coz(page):
    if not captcha_var_mi(page):
        return
    oto_gecti = checkbox_tikla(page)
    token_var = captcha_token_dolu_mu(page)
    durum     = checkbox_durumu(page)
    bframe_ac = bframe_gozukuyor_mu(page)

    if oto_gecti or token_var or durum == "true":
        return
    if durum == "false" and bframe_ac:
        manuel_bekle(page); return
    if durum == "false" and not bframe_ac:
        time.sleep(5)
        token_var = captcha_token_dolu_mu(page)
        durum     = checkbox_durumu(page)
        bframe_ac = bframe_gozukuyor_mu(page)
        if token_var or durum == "true": return
        if durum == "false" and bframe_ac:
            manuel_bekle(page); return

    toplam = 0
    while toplam < CAPTCHA_OTOMATIK:
        time.sleep(KONTROL_ARALIGI)
        toplam   += KONTROL_ARALIGI
        token_var = captcha_token_dolu_mu(page)
        durum     = checkbox_durumu(page)
        bframe_ac = bframe_gozukuyor_mu(page)
        if token_var or durum == "true": return
        if durum == "false" and bframe_ac:
            manuel_bekle(page); return

    manuel_bekle(page)


# ── GİRİŞ ────────────────────────────────────────────────────

def login_tikla(page, el_pass=None, login_btn: str = "") -> bool:
    """
    Submit butonunu bulup tıklar. Bulunamazsa şifre alanında Enter'a basar.
    login_btn: Kullanıcının girdiği özel CSS/id/name seçicisi (öncelikli denenir).
    Timeout 1sn — gereksiz bekleme yok.
    """
    # Önce kullanıcının özel selector'ını dene
    if login_btn:
        btn = None
        s = login_btn.strip()
        # css: prefix veya . ile başlıyorsa css olarak dene
        if s.startswith("css:") or s.startswith(".") or s.startswith("["):
            css_s = s if s.startswith("css:") else f"css:{s}"
            try:
                btn = page.ele(css_s, timeout=2)
            except Exception:
                pass
        else:
            # id, name veya tam xpath olabilir
            for prefix in (f"#{s}", f"@name={s}", f"css:#{s}", f"css:[data-testid='{s}']"):
                try:
                    btn = page.ele(prefix, timeout=1)
                    if btn:
                        break
                except Exception:
                    pass
        if btn:
            try:
                btn.click()
                return True
            except Exception:
                pass

    selectors = [
        "css:button[type='submit']",
        "css:input[type='submit']",
        "css:button[data-testid*='login']",
        "css:button[data-testid*='submit']",
        "css:button[data-testid*='signin']",
        "#login",
        "css:button[class*='login']",
        "css:button[class*='submit']",
        "css:input[id*='login']",
    ]
    for sel in selectors:
        try:
            btn = page.ele(sel, timeout=1)
            if btn:
                btn.click()
                return True
        except Exception:
            pass

    # Buton bulunamadı — şifre alanında Enter'a bas
    if el_pass:
        try:
            from DrissionPage.common import Keys
            el_pass.input(Keys.ENTER)
            return True
        except Exception:
            pass

    # Son çare: sayfada Enter
    try:
        from DrissionPage.common import Keys
        page.actions.key(Keys.ENTER)
        return True
    except Exception:
        pass

    return False

def iki_faktor_var_mi(page) -> bool:
    try:
        return "Two-Factor Authentication" in page.html
    except Exception:
        return False

def stat_oku(page, selector: str = ".stat") -> str:
    """
    Sayfadan stat değerini okur.
    - "N Records Found" / "N Kayıt Bulundu" gibi metinlerde ilk sayıyı alır.
    - Selector boş veya "auto" ise sayfada otomatik arama yapar.
    """
    import re as _re

    def _sayiyi_cek(metin: str) -> str:
        """Metinden ilk anlamlı sayıyı çıkar."""
        if not metin:
            return ""
        # "18 Records Found" → 18
        # "Records Found: 18" → 18
        # "$12.50 USD" → 12.50
        # Önce "N records/kayıt/item" kalıbını ara
        m = _re.search(r"(\d+(?:[.,]\d+)?)\s*(?:records?|kayıt|items?|results?|found|bulundu)", metin, _re.I)
        if m:
            return m.group(1).replace(",", ".")
        # "Records Found: N" veya "Page 1 of N" kalıbı
        m = _re.search(r"(?:records?|kayıt|items?|results?|found)[^\d]*(\d+)", metin, _re.I)
        if m:
            return m.group(1).replace(",", ".")
        # Genel: ilk sayı
        sayilar = _re.findall(r"\d+(?:[.,]\d+)?", metin)
        if sayilar:
            return sayilar[0].replace(",", ".")
        return metin.strip()

    # 1. Kullanıcının seçicisi
    selectors = []
    if selector and selector.strip() not in ("", "auto", ".stat"):
        selectors.append(selector.strip())
    selectors.append(".stat")

    for sel in selectors:
        try:
            els = page.eles(f"css:{sel}", timeout=4)
            if els:
                metin = els[0].text.strip()
                if metin:
                    return _sayiyi_cek(metin)
        except Exception:
            pass

    # 2. "Records Found" içeren herhangi bir element ara (otomatik)
    try:
        tum = page.eles("css:div,span,p,td,th,strong,b", timeout=3)
        for el in tum[:300]:
            try:
                t = (el.text or "").strip()
                if not t or len(t) > 80:
                    continue
                if _re.search(r"(records?\s+found|kayıt\s+bulundu|items?\s+found|\d+\s+records?)", t, _re.I):
                    sonuc = _sayiyi_cek(t)
                    if sonuc and sonuc != "-":
                        return sonuc
            except:
                continue
    except Exception:
        pass

    return "-"


def stat_oku_sayfadan(page, selector: str, stat_url_1: str = "", stat_url_2: str = "") -> tuple:
    """
    Stat okuma akışı:
      1. stat_url_1 doluysa → o sayfaya git ve ara (birincil stat sayfası)
         stat_url_1 boşsa → mevcut (login sonrası) sayfada ara
      2. Bulunamazsa stat_url_2'ye git ve ara
    Döndürür: (stat_degeri: str, kaynak: str)
    kaynak: "anasayfa" | "stat_url_1" | "stat_url_2" | "bulunamadi"
    """
    if stat_url_1:
        try:
            page.get(stat_url_1)
            page.wait.doc_loaded()
            time.sleep(0.3)
            s = stat_oku(page, selector)
            if s and s.strip() not in ("-", "", "None"):
                return s, "stat_url_1"
        except Exception:
            pass
    else:
        s = stat_oku(page, selector)
        if s and s.strip() not in ("-", "", "None"):
            return s, "anasayfa"

    if stat_url_2:
        try:
            page.get(stat_url_2)
            page.wait.doc_loaded()
            time.sleep(0.3)
            s = stat_oku(page, selector)
            if s and s.strip() not in ("-", "", "None"):
                return s, "stat_url_2"
        except Exception:
            pass

    return "-", "bulunamadi"

def cikis_yap(page, login_url: str, logout_url: str):
    def login_sayfasinda_mi():
        try:
            url = page.url.lower()
            return "login" in url or (
                "clientarea.php" in url
                and "incorrect" not in url
                and page.ele("@name=username", timeout=2) is not None
            )
        except Exception:
            return False

    try:
        logout = page.ele('css:a[href*="logout"]', timeout=3)
        if logout:
            logout.click()
            time.sleep(1)
    except Exception:
        pass

    if not login_sayfasinda_mi():
        page.get(logout_url)
        time.sleep(1)
    if not login_sayfasinda_mi():
        page.get(login_url)
        time.sleep(1)

def _kullanici_alani_bul(page):
    """
    Sayfadaki kullanıcı adı / e-posta alanını otomatik tespit eder.
    """
    # data-testid üzerinden ara (modern React/Vue formları)
    testid_adaylar = ["login-username-input", "login-email-input", "username-input", "email-input", "user-input"]
    for tid in testid_adaylar:
        try:
            el = page.ele(f"css:input[data-testid='{tid}']", timeout=1)
            if el: return el
        except Exception: pass

    aday_name = [
        "username", "email", "user", "login", "kullanici", "user_email",
        "user_login", "loginname", "loginemail", "userid", "account",
        "identifier", "handle", "mail",
    ]
    aday_id = aday_name + ["inputEmail", "inputUsername", "login-form-username"]

    for deger in aday_name:
        try:
            el = page.ele(f"@name={deger}", timeout=1)
            if el: return el
        except Exception: pass

    for deger in aday_id:
        try:
            el = page.ele(f"#{deger}", timeout=1)
            if el: return el
        except Exception: pass

    # type=email veya type=text olan ilk input
    for tip in ("email", "text"):
        try:
            el = page.ele(f"css:input[type='{tip}']:not([type='hidden'])", timeout=1)
            if el: return el
        except Exception: pass

    return None


def _sifre_alani_bul(page):
    """
    Sayfadaki şifre alanını otomatik tespit eder.
    """
    testid_adaylar = ["login-password-input", "password-input", "pass-input"]
    for tid in testid_adaylar:
        try:
            el = page.ele(f"css:input[data-testid='{tid}']", timeout=1)
            if el: return el
        except Exception: pass

    aday_name = ["password", "pass", "passwd", "sifre", "pwd", "user_pass", "login_password"]
    aday_id   = aday_name + ["inputPassword", "login-form-password"]

    for deger in aday_name:
        try:
            el = page.ele(f"@name={deger}", timeout=1)
            if el: return el
        except Exception: pass

    for deger in aday_id:
        try:
            el = page.ele(f"#{deger}", timeout=1)
            if el: return el
        except Exception: pass

    try:
        el = page.ele("css:input[type='password']", timeout=2)
        if el: return el
    except Exception: pass

    return None


def cloudflare_var_mi(page) -> bool:
    """Cloudflare Turnstile/challenge sayfasi oldugunu kontrol et."""
    try:
        html = page.html or ""
        url  = page.url  or ""
        # URL'de challenge varsa kesin Cloudflare
        if "challenge" in url.lower() and "cloudflare" in url.lower():
            return True
        # Sadece spesifik Cloudflare challenge işaretleri - genel "cloudflare" kelimesi yok
        markers = [
            "cf-turnstile",
            "cf_captcha_kind",
            "challenge-running",
            "Just a moment...",
            "checking your browser",
            "Please wait while we verify",
            "Verifying you are human",
            "Ray ID",
        ]
        # "Just a moment" + "Ray ID" beraber varsa Cloudflare
        if "Just a moment" in html and "Ray ID" in html:
            return True
        # Diğer spesifik işaretler
        return any(m in html for m in markers)
    except Exception:
        return False


def login_formu_hazir_mi(page, user_field: str = "") -> bool:
    """
    Username/password inputlari sayfada gorunuyor mu kontrol et.
    Tek bir JS sorgusuyla anlık sonuç döner — timeout döngüsü yok.
    """
    try:
        # Kullanıcı field adı biliniyorsa önce onu JS ile sorgula (en hızlı)
        if user_field:
            js = f"""
                var s = document.querySelector(
                    'input[name="{user_field}"], input[id="{user_field}"]'
                );
                return s ? true : false;
            """
            if page.run_js(js):
                return True

        # Genel: tüm yaygın username selector'larını tek sorguda kontrol et
        js_genel = """
            var selectors = [
                'input[name="username"]', 'input[name="email"]',
                'input[name="user"]',     'input[name="login"]',
                'input[name="user_email"]','input[name="user_login"]',
                'input[name="loginname"]', 'input[name="loginemail"]',
                'input[name="userid"]',    'input[name="identifier"]',
                'input[name="mail"]',      'input[name="handle"]',
                'input[id="username"]',    'input[id="email"]',
                'input[id="inputEmail"]',  'input[id="inputUsername"]',
                'input[type="email"]:not([type="hidden"])',
                'input[data-testid*="username"]',
                'input[data-testid*="email"]',
                'input[data-testid*="login"]'
            ];
            for (var i=0; i<selectors.length; i++) {
                if (document.querySelector(selectors[i])) return true;
            }
            return false;
        """
        return bool(page.run_js(js_genel))
    except Exception:
        return False


def login_formu_bekle(page, user_field: str = "", max_sn: int = 120) -> bool:
    """
    Login formunun (username input) gorunur olmasini bekle.
    CAPTCHA, Cloudflare veya yavaş sayfa - hangisi olursa olsun,
    form gorunene kadar bekler. Kullanici elle gecerse devam eder.
    """
    for _ in range(max_sn * 2):
        try:
            if _DUR_EVENT and _DUR_EVENT.is_set():
                return False
            if login_formu_hazir_mi(page, user_field):
                time.sleep(0.2)
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def cloudflare_bekle(page, max_sn: int = 120) -> bool:
    """Cloudflare challenge gecmesini bekle (artik login_formu_bekle kullaniliyor)."""
    return login_formu_bekle(page, max_sn=max_sn)


def giris_dene(page, email: str, sifre: str, login_url: str, hatali_kw: str = "incorrect=true", captcha_var: bool = True, user_field: str = "", pass_field: str = "", login_btn: str = ""):
    # Mevcut URL'ye bak — login sayfasında değilsek sadece o zaman page.get yap
    try:
        mevcut_url = page.url or ""
    except Exception:
        mevcut_url = ""

    login_base = login_url.rstrip("/").split("?")[0].lower()
    mevcut_base = mevcut_url.rstrip("/").split("?")[0].lower()

    # Eğer zaten login sayfasındaysak ve form hazırsa — sayfayı yeniden yükleme
    if login_base in mevcut_base and login_formu_hazir_mi(page, user_field):
        pass  # Form zaten hazır, yeniden yükleme
    else:
        # Login sayfasına git
        page.get(login_url)
        page.wait.doc_loaded()
        time.sleep(0.5)

    # CAPTCHA / Cloudflare kontrolü
    if cloudflare_var_mi(page):
        return "CAPTCHA", None

    # Login formunu bekle (max 15sn)
    form_hazir = login_formu_bekle(page, user_field=user_field, max_sn=15)
    if not form_hazir:
        if cloudflare_var_mi(page):
            return "CAPTCHA", None
        return "CAPTCHA", None

    # Kullanıcı adı / e-posta alanı — override varsa onu kullan
    if user_field:
        el_user = None
        if user_field.startswith("css:") or user_field.startswith(".") or user_field.startswith("["):
            try: el_user = page.ele(user_field if user_field.startswith("css:") else f"css:{user_field}", timeout=2)
            except Exception: pass
        else:
            for sel in (f"@name={user_field}", f"#{user_field}", f"css:input[data-testid='{user_field}']"):
                try:
                    el_user = page.ele(sel, timeout=1)
                    if el_user: break
                except Exception: pass
    else:
        el_user = _kullanici_alani_bul(page)

    if el_user is None:
        return "HATALI", None
    try:
        el_user.clear()
        el_user.input(email)
    except Exception:
        return "HATALI", None

    if pass_field:
        el_pass = None
        if pass_field.startswith("css:") or pass_field.startswith(".") or pass_field.startswith("["):
            try: el_pass = page.ele(pass_field if pass_field.startswith("css:") else f"css:{pass_field}", timeout=2)
            except Exception: pass
        else:
            for sel in (f"@name={pass_field}", f"#{pass_field}", f"css:input[data-testid='{pass_field}']"):
                try:
                    el_pass = page.ele(sel, timeout=1)
                    if el_pass: break
                except Exception: pass
    else:
        el_pass = _sifre_alani_bul(page)

    if el_pass is None:
        return "HATALI", None
    try:
        el_pass.clear()
        el_pass.input(sifre)
    except Exception:
        return "HATALI", None

    captcha_coz(page) if captcha_var else None
    login_tikla(page, el_pass, login_btn)

    # ── LOGIN SONUÇ TESPİTİ ──────────────────────────────────────────────
    # Strateji: buton tıklandıktan sonra sayfanın ne yaptığını hızlıca tespit et.
    # JS ile anlık sorgulama yapılır — DrissionPage timeout döngüsü yok.
    #
    # Kontrol sırası (her 150ms'de bir, max 6sn):
    #   1. hatali_kw URL'de → HATALI (anlık)
    #   2. URL değişti → BASARILI
    #   3. Login formu kayboldu (JS) → URL aynı ama giriş BASARILI (Freenom tipi)
    #   4. Login formu hâlâ var → devam bekle
    # 6sn sonunda form durumuna bakarak son karar verilir.

    POLL_ARALIK = 0.15   # sn
    MAX_BEKLEME = 6.0    # sn

    gecen = 0.0
    sonuc = None

    while gecen < MAX_BEKLEME:
        if _DUR_EVENT and _DUR_EVENT.is_set():
            return "HATALI", None

        try:
            url_simdi = page.url
        except Exception:
            break

        # 1. Hatalı keyword → anında HATALI
        if hatali_kw and hatali_kw in url_simdi:
            sonuc = "HATALI"
            break

        # 2. URL değişti → BASARILI
        if url_simdi.rstrip("/") != login_url.rstrip("/"):
            sonuc = "BASARILI"
            break

        # 3. URL aynı ama login formu kayboldu → BASARILI (Freenom tipi)
        if not login_formu_hazir_mi(page, user_field):
            # 2FA kontrolü
            if iki_faktor_var_mi(page):
                sonuc = "2FA"
            else:
                sonuc = "BASARILI"
            break

        time.sleep(POLL_ARALIK)
        gecen += POLL_ARALIK

    # Zaman aşımı — son durum kontrolü
    if sonuc is None:
        try:
            url_son = page.url
        except Exception:
            url_son = login_url
        if hatali_kw and hatali_kw in url_son:
            sonuc = "HATALI"
        elif url_son.rstrip("/") != login_url.rstrip("/"):
            sonuc = "BASARILI"
        elif iki_faktor_var_mi(page):
            sonuc = "2FA"
        elif login_formu_hazir_mi(page, user_field):
            sonuc = "HATALI"
        else:
            sonuc = "BASARILI"

    try:
        from DrissionPage.common import Keys
        page.actions.key(Keys.ESCAPE)
    except Exception:
        pass

    url = page.url
    return sonuc, (url if sonuc == "BASARILI" else None)