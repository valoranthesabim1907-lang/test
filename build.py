"""
build.py — HostingControl Build Script
======================================
Calistirma: python build.py

Ne yapar:
  1. PyInstaller ile bot_backend.py -> hosting_svc.exe
  1.5. hc_server_config.json'dan otomatik site_config.json olusturur
  2. electron-builder ile bot-gui -> Hosting Control Bot Setup.exe
  3. electron-builder ile admin-panel -> Hosting Admin Panel Setup.exe

Gereksinimler:
  pip install pyinstaller
  pip install flask flask-cors cryptography
  npm install (her iki klasorde de)
"""

import os, sys, shutil, subprocess, json
from pathlib import Path

def yaz(msg, renk=""):
    kodlar = {"yesil":"\033[92m","sari":"\033[93m","kirmizi":"\033[91m","mavi":"\033[94m","":"\033[0m"}
    print(f"{kodlar.get(renk,'')}{msg}\033[0m")

def calistir(cmd, cwd=None):
    yaz(f"  -> {cmd}", "mavi")
    r = subprocess.run(cmd, shell=True, cwd=cwd)
    if r.returncode != 0:
        yaz(f"  HATA! (cikis kodu: {r.returncode})", "kirmizi")
        sys.exit(1)
    return r

ROOT            = Path(__file__).parent.resolve()
BOT_DIR         = ROOT / "bot-gui"
ADMIN_DIR       = ROOT / "admin-panel"
BACKEND_PY      = BOT_DIR / "bot_backend.py"
BACKEND_EXE_OUT = BOT_DIR / "backend"
HC_CONFIG       = ROOT / "hc-server" / "hc_server_config.json"

# ════════════════════════════════════════════════════════════
#  ADIM 1 — PyInstaller: bot_backend.py -> hosting_svc.exe
# ════════════════════════════════════════════════════════════
def build_backend():
    yaz("\n[1/3] hosting_svc.exe olusturuluyor...", "sari")

    for d in ["dist", "build", "__pycache__"]:
        p = BOT_DIR / d
        if p.exists():
            shutil.rmtree(p)
            yaz(f"  Temizlendi: {p}", "")

    spec = BOT_DIR / "hosting_svc.spec"
    if spec.exists():
        spec.unlink()

    cmd = (
        f'pyinstaller '
        f'--onefile '
        f'--noconsole '
        f'--name hosting_svc '
        f'--hidden-import cryptography '
        f'--hidden-import cryptography.hazmat.primitives.ciphers.aead '
        f'--hidden-import flask '
        f'--hidden-import flask_cors '
        f'--hidden-import auto_core '
        f'"{BACKEND_PY}"'
    )
    calistir(cmd, cwd=BOT_DIR)

    dist_exe = BOT_DIR / "dist" / "hosting_svc.exe"
    if not dist_exe.exists():
        yaz("  hosting_svc.exe bulunamadi!", "kirmizi")
        sys.exit(1)

    BACKEND_EXE_OUT.mkdir(exist_ok=True)
    hedef = BACKEND_EXE_OUT / "hosting_svc.exe"
    shutil.copy2(dist_exe, hedef)
    yaz(f"  Kopyalandi: {hedef}", "yesil")

    shutil.rmtree(BOT_DIR / "dist", ignore_errors=True)
    shutil.rmtree(BOT_DIR / "build", ignore_errors=True)
    if spec.exists():
        spec.unlink()

    yaz("  Backend build tamamlandi", "yesil")

# ════════════════════════════════════════════════════════════
#  ADIM 1.5 — site_config.json otomatik olustur
# ════════════════════════════════════════════════════════════
def site_config_olustur():
    yaz("\n[1.5] site_config.json olusturuluyor...", "sari")

    if not HC_CONFIG.exists():
        yaz(f"  hc_server_config.json bulunamadi: {HC_CONFIG}", "kirmizi")
        sys.exit(1)

    cfg = json.loads(HC_CONFIG.read_text(encoding="utf-8-sig"))
    domain = cfg.get("ngrok_domain", "").strip()
    secret = cfg.get("hc_secret", "").strip()

    if not domain:
        yaz("  ngrok_domain bos! hc_server_config.json'u kontrol edin.", "kirmizi")
        sys.exit(1)

    site_cfg = {
        "hc_server_url": f"https://{domain}",
        "hc_secret": secret
    }

    hedef = BOT_DIR / "site_config.json"
    hedef.write_text(json.dumps(site_cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    yaz(f"  site_config.json olusturuldu", "yesil")
    yaz(f"  URL    : {site_cfg['hc_server_url']}", "")
    yaz(f"  Secret : {secret[:4]}***", "")

# ════════════════════════════════════════════════════════════
#  ADIM 2 — electron-builder: bot-gui -> Setup.exe
# ════════════════════════════════════════════════════════════
def build_bot():
    yaz("\n[2/3] Bot kurulum exe'si olusturuluyor...", "sari")

    # hosting_svc.exe var mi kontrol et
    hosting_svc = BACKEND_EXE_OUT / "hosting_svc.exe"
    if not hosting_svc.exists():
        yaz("  hosting_svc.exe bulunamadi, once backend build ediliyor...", "sari")
        build_backend()

    # site_config.json var mi kontrol et
    site_cfg = BOT_DIR / "site_config.json"
    if not site_cfg.exists():
        yaz("  site_config.json bulunamadi, otomatik olusturuluyor...", "sari")
        site_config_olustur()

    calistir("npm install", cwd=BOT_DIR)
    calistir("npm run build", cwd=BOT_DIR)

    exeler = list((BOT_DIR / "dist").glob("*.exe"))
    if exeler:
        yaz(f"  Bot exe: {exeler[0]}", "yesil")
    else:
        yaz("  Bot exe bulunamadi!", "kirmizi")

# ════════════════════════════════════════════════════════════
#  ADIM 3 — electron-builder: admin-panel -> Setup.exe
# ════════════════════════════════════════════════════════════
def build_admin():
    yaz("\n[3/3] Admin panel exe'si olusturuluyor...", "sari")
    calistir("npm install", cwd=ADMIN_DIR)
    calistir("npm run build", cwd=ADMIN_DIR)

    exeler = list((ADMIN_DIR / "dist").glob("*.exe"))
    if exeler:
        yaz(f"  Admin exe: {exeler[0]}", "yesil")
    else:
        yaz("  Admin exe bulunamadi!", "kirmizi")

def ozet():
    yaz("\n================================", "yesil")
    yaz("  BUILD TAMAMLANDI!", "yesil")
    yaz("================================", "yesil")

    yaz("\nKullaniciya gonderilecek:", "sari")
    for f in (BOT_DIR / "dist").glob("*.exe"):
        yaz(f"  {f}", "yesil")

    yaz("\nSenin kullanacagin:", "sari")
    for f in (ADMIN_DIR / "dist").glob("*.exe"):
        yaz(f"  {f}", "yesil")

if __name__ == "__main__":
    yaz("╔══════════════════════════════════╗", "mavi")
    yaz("║   HostingControl Build Script    ║", "mavi")
    yaz("╚══════════════════════════════════╝", "mavi")

    args = sys.argv[1:]
    if not args or "all" in args:
        build_backend()
        site_config_olustur()
        build_bot()
        build_admin()
    elif "backend" in args:
        build_backend()
    elif "bot" in args:
        build_bot()
    elif "admin" in args:
        build_admin()
    else:
        yaz("Kullanim: python build.py [all|backend|bot|admin]", "sari")
        sys.exit(0)

    ozet()