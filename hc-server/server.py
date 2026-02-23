"""
HostingControl — Merkezi Sunucu (Ngrok / Yerel PC)
Depolama: Tüm veriler DATA_DIR klasöründe JSON olarak saklanır.
          DATA_DIR: hc_server_config.json'un yanındaki /data klasörü
"""
import os, json, hashlib, threading, uuid, re, ssl
from datetime import datetime, timezone, timedelta
from pathlib import Path
from flask import Flask, jsonify, request, Response, stream_with_context
from flask_cors import CORS

app  = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # 500MB
CORS(app)

_SCRIPT_DIR = Path(__file__).parent.resolve()
DATA_DIR    = _SCRIPT_DIR / "data"

# ── CONFIG DOSYASINDAN SECRET OKU (env yoksa fallback) ────────
def _config_secret():
    """hc_server_config.json varsa oradan oku — bat'taki ! sorununun çözümü."""
    cfg = _SCRIPT_DIR / "hc_server_config.json"
    try:
        d = json.loads(cfg.read_text(encoding="utf-8"))
        s = d.get("hc_secret", "").strip()
        if s:
            return s
    except Exception:
        pass
    return ""

HC_SECRET   = os.environ.get("HC_SECRET", "").strip() or _config_secret() or "hc_gizli_anahtar_degistir"
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "").strip() or HC_SECRET

# ── VERİ KLASÖRÜ ──────────────────────────────────────────────
# Tüm veriler bu klasörde tutulur — PC restart'ta kaybolmaz.
# server.py ile aynı klasördeki /data alt klasörü kullanılır.
DATA_DIR    = _SCRIPT_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
TMP         = DATA_DIR

# Dosya yolları
USERS_FILE   = DATA_DIR / "users_db.json"
DEVICES_FILE = DATA_DIR / "devices_db.json"
TARAMA_FILE  = DATA_DIR / "taramalar.json"
TARAMA_FILES = DATA_DIR / "tarama_dosyalar"
TARAMA_FILES.mkdir(parents=True, exist_ok=True)
VERSIYON_FILE = DATA_DIR / "versiyon.json"
AYARLAR_FILE  = DATA_DIR / "ayarlar.json"

_lock = threading.Lock()
_clk  = threading.Lock()

# ── KULLANICI DB (SAF DOSYA TABANLI) ────────────────────────
# Tüm veriler DATA_DIR/users_db.json'da tutulur.
# PC restart olsa bile kaybolmaz — Railway yok.

_users_mem: dict  = {}
_users_lock       = threading.Lock()
_users_last_mtime : float = 0.0

def _dosyadan_oku() -> dict:
    try:
        if USERS_FILE.exists():
            return json.loads(USERS_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}

def _dosyaya_yaz_atomic(data: dict):
    """Atomic yaz: önce .tmp, sonra rename — yarım yazma olmaz."""
    tmp_path = USERS_FILE.with_suffix(".tmp")
    try:
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(USERS_FILE)
    except Exception:
        try:
            USERS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

def db_oku() -> dict:
    """Bellek cache + dosya mtime kontrolü ile okur."""
    global _users_last_mtime
    try:
        mtime = USERS_FILE.stat().st_mtime if USERS_FILE.exists() else 0.0
        with _users_lock:
            if mtime != _users_last_mtime:
                data = _dosyadan_oku()
                _users_mem.clear()
                _users_mem.update(data)
                _users_last_mtime = mtime
            return dict(_users_mem)
    except Exception:
        with _users_lock:
            return dict(_users_mem)

def db_yaz(data: dict, kritik: bool = True):
    """Atomic olarak dosyaya yazar, belleği günceller."""
    global _users_last_mtime
    _dosyaya_yaz_atomic(data)
    with _users_lock:
        _users_mem.clear()
        _users_mem.update(data)
        try:
            _users_last_mtime = USERS_FILE.stat().st_mtime
        except Exception:
            pass

def _db_yukle():
    global _users_last_mtime
    if USERS_FILE.exists():
        try:
            data = _dosyadan_oku()
            if data:
                print(f"[HC] DB yüklendi: {len(data)} kullanıcı")
                with _users_lock:
                    _users_mem.update(data)
                    _users_last_mtime = USERS_FILE.stat().st_mtime
                return
        except Exception:
            pass
    print("[HC] DB boş başlatıldı.")

_db_yukle()

# ── DOSYA YARDIMCILARı ──────────────────────────────────────
def _oku(path):
    try:
        if path.exists(): return json.loads(path.read_text(encoding="utf-8"))
    except: pass
    return {}

def _yaz(path, data):
    try: path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except: pass

def dev_oku():
    with _lock: return _oku(DEVICES_FILE)
def dev_yaz(d):
    with _lock: _yaz(DEVICES_FILE, d)
def tarama_oku():
    with _lock: return _oku(TARAMA_FILE)
def tarama_yaz(d):
    with _lock: _yaz(TARAMA_FILE, d)

# ── YARDIMCILAR ──────────────────────────────────────────────
def shash(s): return hashlib.sha256(s.encode()).hexdigest()

def auth_bot():
    s = request.headers.get("X-HC-Secret") or request.args.get("secret","")
    return s == HC_SECRET

def auth_admin():
    s = request.headers.get("X-HC-Secret") or request.args.get("secret","")
    return s in (ADMIN_TOKEN, HC_SECRET)

def parse_iso(s):
    if not s: return None
    try: return datetime.fromisoformat(s.replace("Z","+00:00"))
    except:
        try: return datetime.strptime(s[:19],"%Y-%m-%dT%H:%M:%S")
        except: return None

def expired(u):
    exp = u.get("expires")
    if not exp: return False
    dt = parse_iso(exp)
    if not dt: return False
    now = datetime.now(timezone.utc) if dt.tzinfo else datetime.now()
    return now > dt

def time_left(exp):
    if not exp: return "Sınırsız"
    dt = parse_iso(exp)
    if not dt: return "Sınırsız"
    now = datetime.now(timezone.utc) if dt.tzinfo else datetime.now()
    d = dt - now
    if d.total_seconds() <= 0: return "Süresi Doldu"
    g=d.days; s=d.seconds; h=s//3600; m=(s%3600)//60
    parts=[]
    if g: parts.append(f"{g}g")
    if h: parts.append(f"{h}s")
    if m: parts.append(f"{m}d")
    return " ".join(parts) or "<1d"

_cihazlar = {}

def cihaz_al(mac):
    with _clk:
        if mac not in _cihazlar:
            _cihazlar[mac] = {"komutlar":[],"sonuclar":[],"son_gorulme":None,"hostname":"?","kullanici":"?"}
        return _cihazlar[mac]

def _cihaz_kaydet_db(mac, kadi, info):
    dev=dev_oku(); simdi=datetime.now().isoformat()
    if mac in dev:
        dev[mac]["son_calisma"]=simdi
        dev[mac]["calisma_sayisi"]=dev[mac].get("calisma_sayisi",1)+1
        if kadi and kadi not in dev[mac].get("kullanicilar",[]):
            dev[mac].setdefault("kullanicilar",[]).append(kadi)
        # max_kullanici yoksa varsayılan ekle
        if "max_kullanici" not in dev[mac]:
            dev[mac]["max_kullanici"] = 0  # 0 = sınırsız
    else:
        dev[mac]={"mac":mac,"hostname":info.get("hostname","?"),"username":info.get("username","?"),
                  "win_release":info.get("win_release","?"),"ilk_calisma":simdi,"son_calisma":simdi,
                  "calisma_sayisi":1,"kullanicilar":[kadi] if kadi else [],"engellendi":False,
                  "max_kullanici":0}  # 0 = sınırsız
    dev_yaz(dev)

# ── GENEL ────────────────────────────────────────────────────
@app.route("/ping")
def ping():
    secret_ok = HC_SECRET != "hc_gizli_anahtar_degistir"
    return jsonify({
        "ok"           : True,
        "zaman"        : datetime.now().isoformat(),
        "secret_set"   : secret_ok,
        "kullanici_say": len(db_oku()),
        "secret_bas"   : HC_SECRET[:4] + "***" if secret_ok else "AYARLANMAMIS"
    })

@app.route("/debug")
def debug():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    db=db_oku(); dev=dev_oku()
    with _clk:
        botlar={mac:{"hostname":v["hostname"],"kullanici":v["kullanici"],"son_gorulme":v["son_gorulme"]} for mac,v in _cihazlar.items()}
    return jsonify({
        "ok":True,"kullanici_sayisi":len(db),"cihaz_sayisi":len(dev),
        "online_bot":len(botlar),"botlar":botlar,

    })

# ── AUTH ──────────────────────────────────────────────────────
@app.route("/auth/kayit", methods=["POST"])
def kayit():
    if not auth_bot(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    d=request.json or {}
    kadi=d.get("kadi","").strip().lower(); sifre=d.get("sifre","").strip()
    site=d.get("site","").strip(); mac=d.get("mac","").strip()
    if not re.match(r"^[a-zA-Z0-9_]{4,20}$",kadi):
        return jsonify({"ok":False,"hata":"Kullanıcı adı 4-20 karakter, harf/rakam/alt çizgi olmalı."})
    if len(sifre)<6: return jsonify({"ok":False,"hata":"Şifre en az 6 karakter olmalı."})
    db=db_oku()  # Kayıt için tek okuma yeterli
    if kadi in db: return jsonify({"ok":False,"hata":"Bu kullanıcı adı alınmış."})
    # Cihaz başına max üyelik kontrolü
    if mac:
        dev=dev_oku()
        if mac in dev:
            cihaz=dev[mac]
            if cihaz.get("engellendi"): return jsonify({"ok":False,"hata":"Bu cihaz engellendi."})
            max_k=cihaz.get("max_kullanici",0)
            if max_k>0:
                mevcut_uye_say=len([k for k,v in db.items() if mac in v.get("macler",[])])
                if mevcut_uye_say>=max_k:
                    return jsonify({"ok":False,"hata":f"Bu cihazda maksimum {max_k} üyelik açılabilir."})
    # Onaylanmamış/kilitli eski kayıt varsa sil (temizlik)
    for k,v in list(db.items()):
        if mac and mac in v.get("macler",[]):
            if not v.get("approved") or v.get("locked"):
                del db[k]
                db_yaz(db)
                break
    db[kadi]={"pw":shash(sifre),"pw_plain":sifre,"approved":False,"max_dev":3,"expires":None,
               "active":[],"macler":[mac] if mac else [],"locked":False,"site":site,"reg_date":datetime.now().isoformat()}
    db_yaz(db)
    if mac: _cihaz_kaydet_db(mac,kadi,d)
    return jsonify({"ok":True})

@app.route("/auth/giris", methods=["POST"])
def giris():
    if not auth_bot(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    d=request.json or {}
    kadi=d.get("kadi","").strip().lower(); sifre=d.get("sifre","").strip(); mac=d.get("mac","").strip()
    # Retry: dosya henüz senkron olmamış olabilir, 3 deneme yap
    db={}
    for _attempt in range(3):
        db=db_oku()
        if kadi in db: break
        if _attempt < 2: import time; time.sleep(0.3)
    if kadi not in db: return jsonify({"ok":False,"hata":"Kullanıcı bulunamadı."})
    u=db[kadi]
    if u["pw"]!=shash(sifre): return jsonify({"ok":False,"hata":"Şifre hatalı."})
    if not u.get("approved"): return jsonify({"ok":False,"hata":"Hesabınız henüz onaylanmadı. Admin onayını bekleyin."})
    if u.get("locked"): return jsonify({"ok":False,"hata":"Hesabınız kilitlendi. Adminle iletişime geçin."})
    if expired(u): return jsonify({"ok":False,"hata":"Kullanım süreniz doldu. Adminle iletişime geçin."})
    macler=u.get("macler",[]); max_dev=u.get("max_dev",1)
    if mac and mac not in macler:
        if len(macler)>=max_dev: return jsonify({"ok":False,"hata":f"Maksimum cihaz sayısına ({max_dev}) ulaştınız."})
        db[kadi]["macler"].append(mac)
    if mac and mac not in db[kadi].get("active",[]):
        db[kadi].setdefault("active",[]).append(mac)
    db_yaz(db, kritik=False)  # sadece active[] güncelleniyor
    if mac: _cihaz_kaydet_db(mac,kadi,d)
    return jsonify({"ok":True,"kadi":kadi,"site":u.get("site",""),"sure":time_left(u.get("expires")),
                    "max_dev":max_dev,"cihaz_say":len(db[kadi].get("macler",[])),"expires":u.get("expires","")})

@app.route("/auth/cikis", methods=["POST"])
def cikis():
    if not auth_bot(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    d=request.json or {}; kadi=d.get("kadi","").lower(); mac=d.get("mac","")
    db=db_oku()
    if kadi in db and mac:
        aktif=db[kadi].get("active",[])
        if mac in aktif: aktif.remove(mac); db[kadi]["active"]=aktif; db_yaz(db, kritik=False)
    return jsonify({"ok":True})

@app.route("/auth/profil/<kadi>")
def profil(kadi):
    if not auth_bot(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    kadi=kadi.lower(); db=db_oku(); u=db.get(kadi)
    if not u: return jsonify({"ok":False})
    return jsonify({"ok":True,"kadi":kadi,"site":u.get("site",""),"sure":time_left(u.get("expires")),
                    "expires":u.get("expires",""),"max_dev":u.get("max_dev",1),
                    "cihaz_say":len(u.get("macler",[])),"approved":u.get("approved"),"locked":u.get("locked")})

# ── ADMIN KULLANICI ───────────────────────────────────────────
@app.route("/admin/kullanicilar")
def admin_kullanicilar():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    return jsonify({"ok":True,"kullanicilar":db_oku()})

@app.route("/admin/onayla", methods=["POST"])
def admin_onayla():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    d=request.json or {}; kadi=d.get("kadi","").lower()
    max_dev=int(d.get("max_dev",3)); gun=int(d.get("gun",30))
    db=db_oku()
    if kadi not in db: return jsonify({"ok":False,"hata":"Bulunamadı."})
    db[kadi]["approved"]=True; db[kadi]["max_dev"]=max_dev
    if gun>0: db[kadi]["expires"]=(datetime.now()+timedelta(days=gun)).isoformat()
    db_yaz(db); return jsonify({"ok":True})

@app.route("/admin/duzenle", methods=["POST"])
def admin_duzenle():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    d=request.json or {}; kadi=d.get("kadi","").lower()
    max_dev=int(d.get("max_dev",1)); gun=int(d.get("gun",0))
    yon=int(d.get("yon",1)); yeni_pw=d.get("yeni_sifre","").strip()
    db=db_oku()
    if kadi not in db: return jsonify({"ok":False,"hata":"Bulunamadı."})
    db[kadi]["max_dev"]=max_dev
    if gun>0:
        cur=db[kadi].get("expires"); base=parse_iso(cur) if cur else None
        if not base or base<datetime.now(): base=datetime.now()
        yeni=base+timedelta(days=gun*yon)
        if yeni<datetime.now(): yeni=datetime.now()
        db[kadi]["expires"]=yeni.isoformat()
    if yeni_pw and len(yeni_pw)>=6:
        db[kadi]["pw"]=shash(yeni_pw); db[kadi]["pw_plain"]=yeni_pw
    db_yaz(db); return jsonify({"ok":True})

@app.route("/admin/kilitle", methods=["POST"])
def admin_kilitle():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    d=request.json or {}; kadi=d.get("kadi","").lower(); durum=bool(d.get("kilitle",True))
    db=db_oku()
    if kadi not in db: return jsonify({"ok":False})
    db[kadi]["locked"]=durum
    if durum: db[kadi]["active"]=[]
    db_yaz(db); return jsonify({"ok":True})

@app.route("/admin/sil", methods=["POST"])
def admin_sil():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    kadi=(request.json or {}).get("kadi","").lower(); db=db_oku()
    if kadi in db:
        kullanici_macleri = db[kadi].get("macler", [])
        if kullanici_macleri:
            dev = dev_oku()
            for mac in kullanici_macleri:
                if mac in dev: del dev[mac]
            dev_yaz(dev)
            with _clk:
                for mac in kullanici_macleri: _cihazlar.pop(mac, None)
        del db[kadi]
        db_yaz(db)
    return jsonify({"ok":True})

@app.route("/admin/reset", methods=["POST"])
def admin_reset():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    onay = (request.json or {}).get("onay","")
    if onay != "SIFIRLA":
        return jsonify({"ok":False,"hata":"Onay için body'de onay=SIFIRLA gönderin."})
    db_yaz({})
    dev_yaz({})
    with _clk: _cihazlar.clear()
    return jsonify({"ok":True,"mesaj":"Tüm kullanıcı ve cihaz verisi silindi."})

@app.route("/admin/mac-temizle", methods=["POST"])
def admin_mac_temizle():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    mac = (request.json or {}).get("mac","").strip()
    if not mac: return jsonify({"ok":False,"hata":"mac gerekli"})
    db=db_oku(); dev=dev_oku(); temizlenen=[]
    for k,v in db.items():
        if mac in v.get("macler",[]):
            v["macler"].remove(mac); temizlenen.append(k)
            if mac in v.get("active",[]): v["active"].remove(mac)
    if temizlenen: db_yaz(db)
    if mac in dev: del dev[mac]; dev_yaz(dev)
    with _clk: _cihazlar.pop(mac, None)
    return jsonify({"ok":True,"temizlenen_kullanicilar":temizlenen})

# ── ADMIN CİHAZ ──────────────────────────────────────────────
@app.route("/admin/cihazlar")
def admin_cihazlar():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    return jsonify({"ok":True,"cihazlar":dev_oku()})

@app.route("/admin/cihaz/engelle", methods=["POST"])
def admin_cihaz_engelle():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    d=request.json or {}; mac=d.get("mac",""); eng=bool(d.get("engelle",True))
    dev=dev_oku()
    if mac in dev: dev[mac]["engellendi"]=eng; dev_yaz(dev)
    return jsonify({"ok":True})

@app.route("/admin/cihaz/max-kullanici", methods=["POST"])
def admin_cihaz_max_kullanici():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    d=request.json or {}; mac=d.get("mac",""); max_k=int(d.get("max_kullanici",0))
    dev=dev_oku()
    if mac not in dev: return jsonify({"ok":False,"hata":"Cihaz bulunamadı."})
    dev[mac]["max_kullanici"]=max_k
    dev_yaz(dev)
    return jsonify({"ok":True})

@app.route("/admin/cihaz/sil", methods=["POST"])
def admin_cihaz_sil():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    mac=(request.json or {}).get("mac",""); dev=dev_oku()
    if mac in dev: del dev[mac]; dev_yaz(dev)
    return jsonify({"ok":True})

# ── KOMUT ─────────────────────────────────────────────────────
@app.route("/komut/bekle/<mac>", methods=["GET","POST"])
def komut_bekle(mac):
    if not auth_bot(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    dev=dev_oku()
    if dev.get(mac,{}).get("engellendi"): return jsonify({"ok":False,"hata":"Cihaz engellendi."}),403
    simdi=datetime.now().isoformat(); cihaz_al(mac)
    with _clk:
        _cihazlar[mac]["son_gorulme"]=simdi
        if request.json:
            _cihazlar[mac]["hostname"]=request.json.get("hostname","?")
            _cihazlar[mac]["kullanici"]=request.json.get("kullanici","?")
        if _cihazlar[mac]["komutlar"]:
            return jsonify({"ok":True,"komut":_cihazlar[mac]["komutlar"].pop(0)})
    return jsonify({"ok":True,"komut":None})

@app.route("/komut/gonder", methods=["POST"])
def komut_gonder():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    d=request.json or {}; mac=d.get("mac","").strip(); komut=d.get("komut","").strip()
    if not mac or not komut: return jsonify({"ok":False,"hata":"mac ve komut gerekli"})
    kid=str(uuid.uuid4())[:8]; cihaz_al(mac)
    with _clk: _cihazlar[mac]["komutlar"].append({"id":kid,"cmd":komut,"zaman":datetime.now().isoformat()})
    return jsonify({"ok":True,"id":kid})

@app.route("/komut/sonuc", methods=["POST"])
def komut_sonuc():
    if not auth_bot(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    d=request.json or {}; mac=d.get("mac","").strip()
    if not mac: return jsonify({"ok":False})
    cihaz_al(mac)
    with _clk:
        _cihazlar[mac]["sonuclar"].append({"id":d.get("id",""),"stdout":d.get("stdout",""),
            "stderr":d.get("stderr",""),"returncode":d.get("returncode",-1),"zaman":datetime.now().isoformat()})
        _cihazlar[mac]["sonuclar"]=_cihazlar[mac]["sonuclar"][-50:]
    return jsonify({"ok":True})

@app.route("/komut/oku/<mac>")
def komut_oku(mac):
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    cihaz_al(mac)
    with _clk: sonuclar=list(_cihazlar[mac]["sonuclar"])
    return jsonify({"ok":True,"sonuclar":sonuclar})

@app.route("/komut/liste")
def komut_liste():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    with _clk:
        liste=[{"mac":mac,"hostname":v["hostname"],"kullanici":v["kullanici"],
                "son_gorulme":v["son_gorulme"],"bekleyen":len(v["komutlar"])} for mac,v in _cihazlar.items()]
    return jsonify({"ok":True,"cihazlar":liste})

# ── TARAMA SONUÇLARI ──────────────────────────────────────────
@app.route("/tarama/sonuc", methods=["POST"])
def tarama_sonuc():
    if not auth_bot(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    d=request.json or {}
    mac=d.get("mac",""); kadi=d.get("kadi","?")
    tarih=d.get("tarih",datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    tid=str(uuid.uuid4())[:8]
    kayit={"id":tid,"mac":mac,"kadi":kadi,"hedef":d.get("hedef",""),"site_adi":d.get("site_adi",""),
           "tarih":tarih,"toplam":d.get("toplam",0),"basarili":d.get("basarili",0),
           "hatali":d.get("hatali",0),"bos":d.get("bos",0)}
    klasor = TARAMA_FILES / tid
    klasor.mkdir(parents=True, exist_ok=True)
    for alan,dosya in [("basarili_txt","basarili.txt"),("hatali_txt","hatali.txt"),("bos_txt","bos.txt")]:
        icerik=d.get(alan,"")
        if icerik: (klasor/dosya).write_text(icerik, encoding="utf-8")
    db=tarama_oku()
    if kadi not in db: db[kadi]=[]
    db[kadi].insert(0,kayit); db[kadi]=db[kadi][:100]
    tarama_yaz(db)
    return jsonify({"ok":True,"id":tid})

@app.route("/admin/taramalar")
def admin_taramalar():
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    kadi=request.args.get("kadi",""); db=tarama_oku()
    if kadi: return jsonify({"ok":True,"taramalar":{kadi:db.get(kadi,[])}})
    return jsonify({"ok":True,"taramalar":db})

@app.route("/admin/tarama/dosya/<tarama_id>/<dosya>")
def admin_tarama_dosya(tarama_id,dosya):
    if not auth_admin(): return jsonify({"ok":False,"hata":"Yetkisiz"}),403
    if dosya not in ("basarili.txt","hatali.txt","bos.txt"):
        return jsonify({"ok":False,"hata":"Geçersiz"}),400
    p=TARAMA_FILES/tarama_id/dosya
    if not p.exists(): return jsonify({"ok":True,"icerik":""})
    return jsonify({"ok":True,"icerik":p.read_text(encoding="utf-8")})

# ── VERSİYON / GÜNCELLEME ────────────────────────────────────
# Railway env var'larından okunur:
#   HC_APP_VERSION  = "1.2.0"
#   HC_UPDATE_URL   = "https://github.com/KULLANICI/REPO/releases/download/v1.2.0/HostingControlBot-Setup.exe"
#   HC_UPDATE_NOTES = "Bu sürümde: hata düzeltmeleri, yeni özellikler..."

# ── VERSİYON DEPOSU (bellekte + dosyada) ────────────────────
# Gerçek exe URL'si hiçbir zaman client'a gönderilmez.
# Sadece sunucu bilir, proxy üzerinden servis eder.
_versiyon_bilgi: dict = {
    "versiyon": os.environ.get("HC_APP_VERSION", "1.0.0"),
    "notlar"  : os.environ.get("HC_UPDATE_NOTES", "Yeni güncelleme mevcut."),
    "zorunlu" : os.environ.get("HC_UPDATE_ZORUNLU", "false").lower() == "true",
    "exe_url" : os.environ.get("HC_UPDATE_URL", ""),  # GİZLİ — client'a gönderilmez
}
_versiyon_lock = threading.Lock()

def _versiyon_yukle():
    """Sunucu başlangıcında /tmp/versiyon.json varsa yükle."""
    global _versiyon_bilgi
    p = TMP / "versiyon.json"
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            with _versiyon_lock:
                _versiyon_bilgi.update(d)
        except Exception:
            pass

_versiyon_yukle()


@app.route("/versiyon")
def versiyon():
    """
    Güncel versiyon bilgisi — exe her açılışta kontrol eder.
    Auth: HC_SECRET gerekli (anonim erişim yok).
    ÖNEMLİ: exe_url client'a GÖNDERİLMEZ — sadece indirme hazır mı bilgisi döner.
    """
    if not auth_bot(): return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    with _versiyon_lock:
        v = dict(_versiyon_bilgi)
    return jsonify({
        "ok"           : True,
        "versiyon"     : v.get("versiyon", "1.0.0"),
        "notlar"       : v.get("notlar", ""),
        "zorunlu"      : v.get("zorunlu", False),
        "indir_hazir"  : bool(v.get("exe_url", "").strip()),
        # exe_url burada YOK — client göremez
    })


@app.route("/admin/exe-yukle", methods=["POST"])
def admin_exe_yukle():
    """Admin exe dosyasini sunucuya yukler."""
    if not auth_admin(): return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    if "dosya" not in request.files:
        return jsonify({"ok": False, "hata": "Dosya gonderilmedi"})
    f = request.files["dosya"]
    if not f.filename.endswith(".exe"):
        return jsonify({"ok": False, "hata": "Sadece .exe dosyasi yuklenebilir"})
    hedef = DATA_DIR / "guncelleme.exe"
    f.save(str(hedef))
    boyut = hedef.stat().st_size
    return jsonify({"ok": True, "boyut": boyut, "mesaj": f"Yuklendi ({boyut//1024//1024} MB)"})

@app.route("/admin/exe-durum")
def admin_exe_durum():
    """data/guncelleme.exe var mı ve boyutu nedir bilgisi döner."""
    if not auth_admin(): return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    hedef = DATA_DIR / "guncelleme.exe"
    if hedef.exists():
        boyut = hedef.stat().st_size
        return jsonify({"ok": True, "mevcut": True, "boyut": boyut, "boyut_mb": round(boyut / 1024 / 1024, 2)})
    return jsonify({"ok": True, "mevcut": False})

@app.route("/exe-indir")
def exe_indir():
    """Kullanici exe'yi buradan indirir. Auth gerekli."""
    if not auth_bot(): return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    hedef = DATA_DIR / "guncelleme.exe"
    if not hedef.exists():
        return jsonify({"ok": False, "hata": "Guncelleme dosyasi bulunamadi"}), 404
    from flask import send_file
    return send_file(str(hedef), as_attachment=True, download_name="HostingControlBot-Setup.exe")

@app.route("/guncelleme-indir")
def guncelleme_indir():
    """
    Exe'yi stream eder.
    Once data/guncelleme.exe'ye bakar, yoksa exe_url proxy kullanir.
    Auth: HC_SECRET gerekli.
    """
    if not auth_bot(): return jsonify({"ok": False, "hata": "Yetkisiz"}), 403

    with _versiyon_lock:
        exe_url = _versiyon_bilgi.get("exe_url", "").strip()
        versiyon = _versiyon_bilgi.get("versiyon", "1.0.0")

    dosya_adi = f"HostingControlBot-v{versiyon}-Setup.exe"
    local_exe = DATA_DIR / "guncelleme.exe"

    # Oncelik 1: Local dosya varsa direkt serve et
    if local_exe.exists():
        boyut = local_exe.stat().st_size
        def _stream_local():
            with open(str(local_exe), "rb") as f:
                while True:
                    chunk = f.read(65536)
                    if not chunk:
                        break
                    yield chunk
        resp = Response(
            stream_with_context(_stream_local()),
            mimetype="application/octet-stream",
        )
        resp.headers["Content-Disposition"] = f'attachment; filename="{dosya_adi}"'
        resp.headers["Content-Length"] = str(boyut)
        resp.headers["Cache-Control"] = "no-cache"
        resp.headers["X-Accel-Buffering"] = "no"
        return resp

    # Oncelik 2: exe_url varsa proxy et
    if not exe_url:
        return jsonify({"ok": False, "hata": "Guncelleme dosyasi bulunamadi."}), 404

    import urllib.request as _ur

    def _stream_url():
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = _ur.Request(exe_url, headers={"User-Agent": "HC-Update/1.0"})
        try:
            with _ur.urlopen(req, timeout=30, context=ctx) as resp:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    yield chunk
        except Exception as e:
            yield b""

    return Response(
        stream_with_context(_stream_url()),
        mimetype="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{dosya_adi}"',
        }
    )


@app.route("/admin/versiyon-guncelle", methods=["POST"])
def admin_versiyon_guncelle():
    """
    Admin panelden versiyon bilgisini ve gizli exe URL'sini güncelle.
    exe_url sadece burada set edilir, client'a hiç gönderilmez.
    """
    if not auth_admin(): return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    d       = request.json or {}
    ver     = d.get("versiyon", "").strip()
    exe_url = d.get("exe_url", "").strip()   # GitHub/Drive/herhangi bir link
    notlar  = d.get("notlar", "").strip()
    zorunlu = bool(d.get("zorunlu", False))
    if not ver:
        return jsonify({"ok": False, "hata": "versiyon zorunlu"})
    yeni = {"versiyon": ver, "exe_url": exe_url, "notlar": notlar, "zorunlu": zorunlu}
    with _versiyon_lock:
        _versiyon_bilgi.update(yeni)
    try:
        (TMP / "versiyon.json").write_text(json.dumps(yeni, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        return jsonify({"ok": False, "hata": str(e)})
    return jsonify({"ok": True, "mesaj": f"v{ver} ayarlandı, exe_url gizli tutuldu."})


# ── GÜNCELLEME BİLDİRİM LOGU ──────────────────────────────
_guncelleme_log: list = []
_guncelleme_log_lock = threading.Lock()
GUNCELLEME_LOG_FILE = TMP / "guncelleme_log.json"

def _guncelleme_log_yukle():
    global _guncelleme_log
    try:
        if GUNCELLEME_LOG_FILE.exists():
            _guncelleme_log = json.loads(GUNCELLEME_LOG_FILE.read_text(encoding="utf-8"))
    except Exception:
        _guncelleme_log = []

_guncelleme_log_yukle()

@app.route("/guncelleme-bildir", methods=["POST"])
def guncelleme_bildir():
    if not auth_bot(): return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    d = request.json or {}
    kadi = d.get("kadi", "bilinmiyor").strip()
    eski = d.get("eski_versiyon", "?").strip()
    yeni = d.get("yeni_versiyon", "?").strip()
    kayit = {
        "kadi"          : kadi,
        "eski_versiyon" : eski,
        "yeni_versiyon" : yeni,
        "tarih"         : datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
        "ip"            : request.remote_addr or "?"
    }
    with _guncelleme_log_lock:
        _guncelleme_log.insert(0, kayit)
        if len(_guncelleme_log) > 500:
            _guncelleme_log.pop()
        try:
            GUNCELLEME_LOG_FILE.write_text(json.dumps(_guncelleme_log, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return jsonify({"ok": True})

@app.route("/admin/guncelleme-log")
def admin_guncelleme_log():
    if not auth_admin(): return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    with _guncelleme_log_lock:
        log = list(_guncelleme_log)
    return jsonify({"ok": True, "log": log})


if __name__=="__main__":
    port=int(os.environ.get("PORT",5000))
    app.run(host="0.0.0.0",port=port)

# ══════════════════════════════════════════════════════════════
#  KULLANICI AYARLARI — site_config + hesaplar (Railway'de saklanır)
#  Her kullanıcı kendi ayarlarını Railway'e yazar/okur.
#  Böylece exe'nin kurulu olduğu klasöre yazma gerekmez.
# ══════════════════════════════════════════════════════════════

# Kullanıcı bazlı ayarlar: {kadi: {site_config:{...}, hesaplar:"...", ...}}
_ayarlar_mem: dict = {}
_ayarlar_lock = threading.Lock()
AYARLAR_FILE = TMP / "ayarlar.json"

def ayarlar_oku_tumu() -> dict:
    with _ayarlar_lock:
        return dict(_ayarlar_mem)

def ayarlar_yaz_tumu(data: dict):
    with _ayarlar_lock:
        _ayarlar_mem.clear()
        _ayarlar_mem.update(data)
    try:
        AYARLAR_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    # Ayrıca users_db içine göm (Railway kalıcı storage)
    try:
        db = db_oku()
        for kadi, ayar in data.items():
            if kadi in db:
                db[kadi]["_ayarlar"] = ayar
        db_yaz(db)
    except Exception:
        pass

def ayarlar_oku(kadi: str) -> dict:
    with _ayarlar_lock:
        return dict(_ayarlar_mem.get(kadi, {}))

def ayarlar_yaz(kadi: str, ayar: dict):
    with _ayarlar_lock:
        _ayarlar_mem[kadi] = ayar
    # Kalıcı yaz
    tumu = dict(_ayarlar_mem)
    try:
        AYARLAR_FILE.write_text(json.dumps(tumu, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    try:
        db = db_oku()
        if kadi in db:
            db[kadi]["_ayarlar"] = ayar
            db_yaz(db)
    except Exception:
        pass

def _ayarlar_yukle():
    """Sunucu başlarken ayarları users_db'den çek."""
    global _ayarlar_mem
    try:
        db = db_oku()
        for kadi, v in db.items():
            if "_ayarlar" in v:
                _ayarlar_mem[kadi] = v["_ayarlar"]
        if _ayarlar_mem:
            print(f"[HC] Ayarlar {len(_ayarlar_mem)} kullanıcı için yüklendi.")
    except Exception:
        pass

_ayarlar_yukle()


# ── KULLANICI AYAR ENDPOINTLERİ ──────────────────────────────

@app.route("/kullanici/site-config", methods=["GET"])
def kullanici_site_config_get():
    """Bot, login olduktan sonra kendi site_config'ini çeker."""
    if not auth_bot():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    kadi = request.args.get("kadi", "").strip().lower()
    if not kadi:
        return jsonify({"ok": False, "hata": "kadi gerekli"}), 400
    ayar = ayarlar_oku(kadi)
    return jsonify({"ok": True, "config": ayar.get("site_config", {})})


@app.route("/kullanici/site-config", methods=["POST"])
def kullanici_site_config_post():
    """Bot, site_config'ini Railway'e kaydeder."""
    if not auth_bot():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    d = request.json or {}
    kadi = d.get("kadi", "").strip().lower()
    cfg  = d.get("config", {})
    if not kadi:
        return jsonify({"ok": False, "hata": "kadi gerekli"}), 400
    ayar = ayarlar_oku(kadi)
    ayar["site_config"] = cfg
    ayarlar_yaz(kadi, ayar)
    return jsonify({"ok": True})


@app.route("/kullanici/hesaplar", methods=["GET"])
def kullanici_hesaplar_get():
    """Bot, hesaplar listesini Railway'den çeker."""
    if not auth_bot():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    kadi = request.args.get("kadi", "").strip().lower()
    if not kadi:
        return jsonify({"ok": False, "hata": "kadi gerekli"}), 400
    ayar = ayarlar_oku(kadi)
    icerik = ayar.get("hesaplar", "")
    satirlar = [l for l in icerik.splitlines() if l.strip() and ":" in l]
    return jsonify({"ok": True, "icerik": icerik, "adet": len(satirlar)})


@app.route("/kullanici/hesaplar", methods=["POST"])
def kullanici_hesaplar_post():
    """Bot, hesaplar listesini Railway'e kaydeder."""
    if not auth_bot():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    d = request.json or {}
    kadi   = d.get("kadi", "").strip().lower()
    icerik = d.get("icerik", "")
    if not kadi:
        return jsonify({"ok": False, "hata": "kadi gerekli"}), 400
    ayar = ayarlar_oku(kadi)
    ayar["hesaplar"] = icerik
    ayarlar_yaz(kadi, ayar)
    adet = len([l for l in icerik.splitlines() if l.strip() and ":" in l])
    return jsonify({"ok": True, "adet": adet})


@app.route("/kullanici/basarili", methods=["GET"])
def kullanici_basarili_get():
    """Bot, başarılı sonuçları Railway'den okur (anlık)."""
    if not auth_bot():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    kadi = request.args.get("kadi", "").strip().lower()
    ayar = ayarlar_oku(kadi)
    return jsonify({"ok": True, "icerik": ayar.get("basarili", "")})


@app.route("/kullanici/basarili", methods=["POST"])
def kullanici_basarili_post():
    """Bot, başarılı sonuçları Railway'e ekler (append)."""
    if not auth_bot():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    d = request.json or {}
    kadi   = d.get("kadi", "").strip().lower()
    satir  = d.get("satir", "")
    mod    = d.get("mod", "append")  # "append" | "clear"
    ayar   = ayarlar_oku(kadi)
    if mod == "clear":
        ayar["basarili"] = ""
    else:
        mevcut = ayar.get("basarili", "")
        ayar["basarili"] = (mevcut + "\n" + satir).strip()
    ayarlar_yaz(kadi, ayar)
    return jsonify({"ok": True})


@app.route("/kullanici/hatali", methods=["GET"])
def kullanici_hatali_get():
    if not auth_bot():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    kadi = request.args.get("kadi", "").strip().lower()
    ayar = ayarlar_oku(kadi)
    return jsonify({"ok": True, "icerik": ayar.get("hatali", "")})


@app.route("/kullanici/hatali", methods=["POST"])
def kullanici_hatali_post():
    if not auth_bot():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    d = request.json or {}
    kadi  = d.get("kadi", "").strip().lower()
    satir = d.get("satir", "")
    mod   = d.get("mod", "append")
    ayar  = ayarlar_oku(kadi)
    if mod == "clear":
        ayar["hatali"] = ""
    else:
        mevcut = ayar.get("hatali", "")
        ayar["hatali"] = (mevcut + "\n" + satir).strip()
    ayarlar_yaz(kadi, ayar)
    return jsonify({"ok": True})


@app.route("/kullanici/bos", methods=["GET"])
def kullanici_bos_get():
    if not auth_bot():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    kadi = request.args.get("kadi", "").strip().lower()
    ayar = ayarlar_oku(kadi)
    return jsonify({"ok": True, "icerik": ayar.get("bos", "")})


@app.route("/kullanici/bos", methods=["POST"])
def kullanici_bos_post():
    if not auth_bot():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    d = request.json or {}
    kadi  = d.get("kadi", "").strip().lower()
    satir = d.get("satir", "")
    mod   = d.get("mod", "append")
    ayar  = ayarlar_oku(kadi)
    if mod == "clear":
        ayar["bos"] = ""
    else:
        mevcut = ayar.get("bos", "")
        ayar["bos"] = (mevcut + "\n" + satir).strip()
    ayarlar_yaz(kadi, ayar)
    return jsonify({"ok": True})


@app.route("/kullanici/temizle", methods=["POST"])
def kullanici_temizle():
    """Başarılı/hatalı/boş listelerini sıfırla."""
    if not auth_bot():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    d = request.json or {}
    kadi    = d.get("kadi", "").strip().lower()
    dosyalar = d.get("dosyalar", ["basarili", "hatali", "bos"])
    ayar    = ayarlar_oku(kadi)
    for k in dosyalar:
        ayar[k] = ""
    ayarlar_yaz(kadi, ayar)
    return jsonify({"ok": True})


# ── ADMIN: Kullanıcı ayarlarını görme ────────────────────────

@app.route("/admin/kullanici/ayarlar")
def admin_kullanici_ayarlar():
    """Admin, belirli bir kullanıcının tüm ayarlarını görebilir."""
    if not auth_admin():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    kadi = request.args.get("kadi", "").strip().lower()
    if not kadi:
        # Tüm kullanıcıların özeti
        tumu = ayarlar_oku_tumu()
        ozet = {}
        for k, v in tumu.items():
            ozet[k] = {
                "site_config": v.get("site_config", {}),
                "hesap_sayisi": len([l for l in v.get("hesaplar","").splitlines() if ":" in l]),
                "basarili_sayisi": len([l for l in v.get("basarili","").splitlines() if l.strip()]),
                "hatali_sayisi": len([l for l in v.get("hatali","").splitlines() if l.strip()]),
            }
        return jsonify({"ok": True, "ayarlar": ozet})
    ayar = ayarlar_oku(kadi)
    return jsonify({"ok": True, "kadi": kadi, "ayar": ayar})


@app.route("/admin/kullanici/basarili")
def admin_kullanici_basarili():
    """Admin, kullanıcının başarılı listesini indirir."""
    if not auth_admin():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    kadi = request.args.get("kadi", "").strip().lower()
    ayar = ayarlar_oku(kadi)
    return jsonify({"ok": True, "kadi": kadi, "icerik": ayar.get("basarili", "")})


@app.route("/admin/kullanici/hatali")
def admin_kullanici_hatali():
    """Admin, kullanıcının hatalı listesini indirir."""
    if not auth_admin():
        return jsonify({"ok": False, "hata": "Yetkisiz"}), 403
    kadi = request.args.get("kadi", "").strip().lower()
    ayar = ayarlar_oku(kadi)
    return jsonify({"ok": True, "kadi": kadi, "icerik": ayar.get("hatali", "")})