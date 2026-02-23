const { app, BrowserWindow, ipcMain } = require('electron');
const path = require('path');
const fs = require('fs');

// ── PENCERE ─────────────────────────────────────────────────
function createWindow() {
  const win = new BrowserWindow({
    width: 1300, height: 800, minWidth: 1000, minHeight: 600,
    backgroundColor: '#060610',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      devTools: true,
    },
    title: 'Admin Panel',
  });
  win.setMenu(null);
  win.loadFile('index.html');
}

app.whenReady().then(() => {
  createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});
app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

// ── IPC — Tarama dosyalarını diske yaz ──────────────────────
// Klasör: C:\ProgramData\HostingControl\taramalar\<kadi>\<site_adi>\
function taramaKlasoru() {
  return path.join(
    process.env.PROGRAMDATA || 'C:\\ProgramData',
    'HostingControl', 'taramalar'
  );
}

ipcMain.handle('tarama-kaydet', (_, { kadi, site_adi, tarih, dosyalar }) => {
  try {
    // Tarih: "2026-02-21 18:30:00" → "2026-02-21_18-30-00"
    const tarihKlasor = (tarih || new Date().toISOString().slice(0, 19))
      .replace(/:/g, '-').replace(' ', '_');

    // Klasör yolu: taramalar/kullanici/site/tarih/
    const klasor = path.join(
      taramaKlasoru(),
      _guvenliAd(kadi),
      _guvenliAd(site_adi || 'tarama'),
      tarihKlasor
    );
    fs.mkdirSync(klasor, { recursive: true });

    const kaydedilenler = [];
    for (const [dosyaAdi, icerik] of Object.entries(dosyalar)) {
      if (!icerik) continue;
      const tam = path.join(klasor, dosyaAdi);
      fs.writeFileSync(tam, icerik, 'utf-8');
      kaydedilenler.push(tam);
    }
    return { ok: true, klasor, kaydedilenler };
  } catch (e) {
    return { ok: false, hata: e.message };
  }
});

ipcMain.handle('klasor-ac', (_, klasorYolu) => {
  try {
    require('child_process').exec(`explorer "${klasorYolu}"`);
    return { ok: true };
  } catch (e) { return { ok: false }; }
});

function _guvenliAd(s) {
  return String(s || 'bilinmeyen')
    .replace(/[<>:"/\\|?*]/g, '_')
    .replace(/\s+/g, '_')
    .slice(0, 60);
}