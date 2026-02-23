const { app, BrowserWindow, dialog, ipcMain } = require('electron');
const path   = require('path');
const fs     = require('fs');
const net    = require('net');
const https  = require('https');
const http   = require('http');
const { spawn, execSync } = require('child_process');

const MEVCUT_VERSIYON = app.getVersion();
let PORT=0, pyProcess=null, win=null, yeniden=true, hataLog=[], LOG_DOSYA=null;

// ── ÇOKLU INSTANCE DESTEĞİ ─────────────────────────────────
// Komut satırından: bot_gui.exe --instance=2
// Her instance kendi userData + workdir klasörünü kullanır
const _argv = process.argv.slice(1);
function _argAl(ad) {
  const p = _argv.find(a => a.startsWith(`--${ad}=`));
  return p ? p.split('=').slice(1).join('=') : null;
}
const INSTANCE_NO   = parseInt(_argAl('instance') || '1');
const INSTANCE_ADI  = `bot-${INSTANCE_NO}`;
// userData her instance için ayrı → Electron'un tüm verileri izole olur
if (INSTANCE_NO > 1) {
  app.setPath('userData', path.join(app.getPath('appData'), `HostingControl-${INSTANCE_ADI}`));
}
// workdir: site_config.json ve bot verilerinin tutulacağı klasör
// Geliştirme modunda workdir = bot-gui klasörü (site_config.json burada)
// Packaged modda = ProgramData altında (admin izni gerekmez)
const INSTANCE_WORKDIR = _argAl('workdir') ||
  (app.isPackaged
    ? path.join(process.env.PROGRAMDATA || 'C:/ProgramData', 'HostingControl', 'instances', INSTANCE_ADI)
    : __dirname);

function log(msg) {
  const satir = `[${new Date().toISOString()}] ${msg}`;
  hataLog.push(satir);
  if (LOG_DOSYA) try { fs.appendFileSync(LOG_DOSYA, satir+'\n'); } catch(e){}
  if (!app.isPackaged) console.log(satir);
}

function versiyonBuyukMu(yeni, mevcut) {
  const a=yeni.replace(/^v/,'').split('.').map(Number);
  const b=mevcut.replace(/^v/,'').split('.').map(Number);
  for (let i=0;i<Math.max(a.length,b.length);i++){
    const x=a[i]||0, y=b[i]||0;
    if(x>y) return true; if(x<y) return false;
  }
  return false;
}

function xorDecrypt(b64, keyStr) {
  try {
    const key=Buffer.from(keyStr,'utf8'), data=Buffer.from(b64,'base64'), out=Buffer.alloc(data.length);
    for(let i=0;i<data.length;i++) out[i]=data[i]^key[i%key.length];
    return out.toString('utf8');
  } catch(e){ return b64; }
}

const _ENC_KEY='HC_PRES_2026_XOR';

function _cfgOku(alan) {
  // Oncelik: resources/backend/ (build'e gomulu, her zaman guncel)
  // Sonra: ProgramData (kullanci ayarlari)
  const aramaYerleri=[
    app.isPackaged
      ? path.join(process.resourcesPath,'backend','site_config.json')
      : path.join(__dirname,'site_config.json'),
    path.join(process.env.PROGRAMDATA||'C:/ProgramData','HostingControl','site_config.json'),
  ];
  for(const p of aramaYerleri){
    try{
      if(fs.existsSync(p)){
        const cfg=JSON.parse(fs.readFileSync(p,'utf8'));
        if(!cfg[alan]) continue;
        return cfg._enc?xorDecrypt(cfg[alan],_ENC_KEY):cfg[alan];
      }
    }catch(e){}
  }
  return null;
}

function hcUrlOku(){ const v=_cfgOku('hc_server_url'); return v?v.replace(/\/$/,''):null; }
function hcSecretOku(){ return _cfgOku('hc_secret')||''; }

function exeIndir(url, hedef, cb) {
  return new Promise((resolve,reject)=>{
    const dosya=fs.createWriteStream(hedef);
    const proto=url.startsWith('https')?https:http;
    const istek=(u)=>{
      proto.get(u,(res)=>{
        if([301,302,303].includes(res.statusCode)){ dosya.destroy(); return istek(res.headers.location); }
        if(res.statusCode!==200){ reject(new Error(`İndirme hatası: HTTP ${res.statusCode}`)); return; }
        const toplam=parseInt(res.headers['content-length']||'0',10);
        let ind=0, t0=Date.now();
        res.on('data',chunk=>{
          ind+=chunk.length;
          if(toplam>0&&cb){
            const pct=Math.round((ind/toplam)*100);
            const hiz=ind/((Date.now()-t0)/1000||1);
            cb(pct,ind,toplam,hiz);
          }
        });
        res.pipe(dosya);
        dosya.on('finish',()=>{ dosya.close(); resolve(); });
        dosya.on('error',reject);
      }).on('error',reject);
    };
    istek(url);
  });
}

// HTML dosya yolu yardımcısı
function htmlYol(dosya) {
  // HTML dosyalari asar icinde - her zaman __dirname kullan
  return path.join(__dirname, dosya);
}

async function guncellemeyiKontrolEt() {
  const hcUrl=hcUrlOku(), hcSecret=hcSecretOku();
  if(!hcUrl){ log('Güncelleme kontrolü: URL bulunamadı, atlanıyor.'); return; }
  log(`Güncelleme kontrol ediliyor: ${hcUrl}/versiyon`);

  try {
    const data=await new Promise((resolve,reject)=>{
      const proto=hcUrl.startsWith('https')?https:http;
      const urlObj=new URL(`${hcUrl}/versiyon`);
      urlObj.searchParams.set('secret',hcSecret);
      proto.get(urlObj.toString(),(res)=>{
        let raw='';
        res.on('data',d=>raw+=d);
        res.on('end',()=>{ try{resolve(JSON.parse(raw));}catch(e){reject(e);} });
      }).on('error',reject);
    });

    if(!data.ok||!data.versiyon||!data.indir_hazir){ log('Güncelleme yok.'); return; }
    log(`Sunucu versiyonu: ${data.versiyon} | Mevcut: ${MEVCUT_VERSIYON}`);
    if(!versiyonBuyukMu(data.versiyon,MEVCUT_VERSIYON)){ log('Güncelleme yok, devam.'); return; }

    const notlar=data.notlar||'Yeni güncelleme mevcut.';
    const zorunlu=data.zorunlu===true;

    // ── GÜNCELLEME BİLDİRİM PENCERESİ ──
    const guncellemeKarari=await new Promise((resolve)=>{
      const updateWin=new BrowserWindow({
        width:480, height:zorunlu?390:430, resizable:false, frame:false,
        alwaysOnTop:true, center:true, backgroundColor:'#07070d',
        webPreferences:{ nodeIntegration:true, contextIsolation:false }
      });
      const params=new URLSearchParams({
        zorunlu:zorunlu?'1':'0',
        mevcut:MEVCUT_VERSIYON,
        yeni:data.versiyon,
        notlar:notlar
      });
      updateWin.loadFile(htmlYol('update_notify.html'), {query:Object.fromEntries(params)});
      ipcMain.once('upd-karar',(_, karar)=>{ try{updateWin.close();}catch(e){} resolve(karar); });
      updateWin.on('closed',()=>resolve(false));
    });

    if(!guncellemeKarari){ log('Kullanıcı reddetti.'); if(zorunlu) app.quit(); return; }

    // ── İNDİRME PENCERESİ ──
    const gecici=path.join(app.getPath('temp'),`hc_update_v${data.versiyon}.exe`);
    const indirUrl=(()=>{ const u=new URL(`${hcUrl}/guncelleme-indir`); u.searchParams.set('secret',hcSecret); return u.toString(); })();
    log(`İndiriliyor → ${gecici}`);

    let ilerlemeWin=new BrowserWindow({
      width:420, height:210, resizable:false, frame:false,
      alwaysOnTop:true, center:true, backgroundColor:'#07070d',
      webPreferences:{ nodeIntegration:false, contextIsolation:true }
    });
    ilerlemeWin.loadFile(htmlYol('update_progress.html'), {query:{yeni:data.versiyon}});

    let _winAcik=true;
    ilerlemeWin.on('closed',()=>{ _winAcik=false; });

    try {
      await exeIndir(indirUrl, gecici, (pct,ind,top,hiz)=>{
        if(!_winAcik) return;
        const hizStr=hiz>1048576?(hiz/1048576).toFixed(1)+' MB/s':Math.round(hiz/1024)+' KB/s';
        try{
          ilerlemeWin.webContents.executeJavaScript(
            `document.getElementById('fill').style.width='${pct}%';`+
            `document.getElementById('pct').textContent='%${pct}';`+
            `document.getElementById('spd').textContent='${hizStr}';`
          ).catch(()=>{});
        }catch(e){}
      });
    } catch(indirHata) {
      _winAcik=false;
      try{ilerlemeWin.close();}catch(e){}
      const errWin=new BrowserWindow({
        width:380, height:210, resizable:false, frame:false,
        alwaysOnTop:true, center:true, backgroundColor:'#07070d',
        webPreferences:{ nodeIntegration:false, contextIsolation:true }
      });
      errWin.loadFile(htmlYol('update_error.html'), {query:{hata:indirHata.message}});
      log(`İndirme hatası: ${indirHata.message}`);
      return;
    }

    _winAcik=false;
    try{ilerlemeWin.close();}catch(e){}
    log('İndirme tamamlandı.');

    // ── TAMAMLANDI PENCERESİ ──
    await new Promise((resolve)=>{
      const doneWin=new BrowserWindow({
        width:380, height:220, resizable:false, frame:false,
        alwaysOnTop:true, center:true, backgroundColor:'#07070d',
        webPreferences:{ nodeIntegration:true, contextIsolation:false }
      });
      doneWin.loadFile(htmlYol('update_done.html'), {query:{yeni:data.versiyon}});
      ipcMain.once('done-tamam',()=>{ try{doneWin.close();}catch(e){} resolve(); });
      doneWin.on('closed',resolve);
    });

    // Windows'ta temp klasöründeki exe'yi shell üzerinden çalıştır
    const { exec } = require('child_process');
    exec(`"${gecici}" /S`, { detached: true, windowsHide: false }, (err) => {
      if (err) log('Kurulum başlatma hatası: ' + err.message);
    });
    yeniden=false;
    app.quit();

  } catch(err) {
    log(`Güncelleme kontrolü hatası: ${err.message}`);
  }
}

function bosPortBul() {
  return new Promise((resolve)=>{
    const srv=net.createServer();
    srv.listen(0,'127.0.0.1',()=>{ const p=srv.address().port; srv.close(()=>resolve(p)); });
    srv.on('error',()=>resolve(17823+Math.floor(Math.random()*1000)));
  });
}

function pythonKomutBul() {
  for(const [cmd,args] of [['python',[]],['python3',[]],['py',['-3']],['py',[]]]){
    try{
      const s=execSync([cmd,...args,'--version'].join(' '),{timeout:3000,windowsHide:true,encoding:'utf8',stdio:'pipe'}).trim();
      log(`Python bulundu: ${cmd} → ${s}`); return {cmd,args};
    }catch(e){ log(`Denendi: ${cmd}`); }
  }
  return null;
}

function backendBaslat() {
  const exePath=app.isPackaged
    ?path.join(process.resourcesPath,'backend','hosting_svc.exe')
    :path.join(__dirname,'bot_backend.py');
  // hosting_svc.exe ve site_config.json resources/backend/ altindadir.
  // Workdir bu dizin olmali ki _hc_url_oku() site_config.json'u bulabilsin.
  // Her instance kendi workdir'ini kullanır (izole çalışma)
  const calismaKlasoru = app.isPackaged
    ? path.join(process.resourcesPath,'backend')
    : INSTANCE_WORKDIR;
  // workdir klasörünü oluştur (yoksa)
  try { if(!fs.existsSync(INSTANCE_WORKDIR)) fs.mkdirSync(INSTANCE_WORKDIR,{recursive:true}); } catch(e){}
  // site_config.json yönetimi
  const anaCfg = app.isPackaged
    ? path.join(process.resourcesPath,'backend','site_config.json')
    : path.join(__dirname,'site_config.json');
  // ProgramData'ya da kopyala (bot_backend.py buraya bakıyor)
  const programDataCfg = path.join(
    process.env.PROGRAMDATA || 'C:/ProgramData',
    'HostingControl', 'site_config.json'
  );
  if(fs.existsSync(anaCfg)){
    // INSTANCE_WORKDIR'e kopyala
    const instCfg = path.join(INSTANCE_WORKDIR,'site_config.json');
    if(!fs.existsSync(instCfg)){
      try{ fs.copyFileSync(anaCfg, instCfg); log(`site_config.json → ${instCfg}`); }catch(e){}
    }
    // ProgramData'ya kopyala (yoksa veya hc_server_url boşsa)
    try{
      let shouldCopy = !fs.existsSync(programDataCfg);
      if(!shouldCopy){
        const existing = JSON.parse(fs.readFileSync(programDataCfg,'utf8').replace(/^﻿/,''));
        if(!existing.hc_server_url) shouldCopy = true;
      }
      if(shouldCopy){
        require('fs').mkdirSync(path.dirname(programDataCfg),{recursive:true});
        fs.copyFileSync(anaCfg, programDataCfg);
        log(`site_config.json → ProgramData kopyalandı`);
      }
    }catch(e){ log(`ProgramData kopyalama: ${e.message}`); }
  }
  let cmd,cmdArgs;

  if(app.isPackaged){
    cmd=exePath; cmdArgs=[`--port=${PORT}`,`--workdir=${INSTANCE_WORKDIR}`];
    log(`Packaged: ${exePath}`);
  } else {
    log(`Script: ${exePath} | Port: ${PORT}`);
    const py=pythonKomutBul();
    if(!py){ dialog.showErrorBox('Python Bulunamadı','python/python3/py bulunamadı.\n\nhttps://python.org dan kurun.'); app.quit(); return; }
    cmd=py.cmd; cmdArgs=[...py.args,exePath,`--port=${PORT}`,`--workdir=${INSTANCE_WORKDIR}`];
    try{
      const t=execSync([cmd,...py.args,'-c','"import flask,flask_cors,cryptography;print(1)"'].join(' '),
        {timeout:6000,windowsHide:true,encoding:'utf8',stdio:'pipe'}).trim();
      log(`Bağımlılık: ${t}`);
    }catch(e){
      dialog.showErrorBox('Eksik Kütüphane',`${cmd} -m pip install flask flask-cors cryptography DrissionPage`);
      app.quit(); return;
    }
  }

  log(`Başlatılıyor: ${cmd} ${cmdArgs.join(' ')}`);
  pyProcess=spawn(cmd,cmdArgs,{detached:false,stdio:['ignore','pipe','pipe'],windowsHide:true,creationFlags:0x08000000});
  pyProcess.stdout.on('data',d=>log(`[py] ${d.toString().trim()}`));
  pyProcess.stderr.on('data',d=>log(`[py-err] ${d.toString().trim()}`));
  pyProcess.on('error',e=>log(`Spawn hatası: ${e.message}`));
  pyProcess.on('close',code=>{ log(`Backend kapandı: ${code}`); pyProcess=null; if(yeniden) bosPortBul().then(p=>{PORT=p;backendBaslat();}); });
}

function sunucuBekle(cb,deneme=0) {
  if(deneme%10===0) log(`Sunucu bekleniyor... ${deneme}`);
  http.get(`http://127.0.0.1:${PORT}/ping`,(res)=>{
    if(res.statusCode===200){log('Sunucu hazır!');cb(true);}
    else{deneme<50?setTimeout(()=>sunucuBekle(cb,deneme+1),500):cb(false);}
  }).on('error',()=>{ deneme<50?setTimeout(()=>sunucuBekle(cb,deneme+1),500):cb(false); });
}

function pencereAc(hazir) {
  if(!hazir){ dialog.showErrorBox('Başlatma Hatası',`Log: ${LOG_DOSYA}\n\n${hataLog.slice(-10).join('\n')}`); app.quit(); return; }
  win=new BrowserWindow({
    width:1100,height:700,minWidth:900,minHeight:600,backgroundColor:'#07070d',
    webPreferences:{nodeIntegration:false,contextIsolation:true,devTools:!app.isPackaged,additionalArguments:[`--hc-port=${PORT}`]},
    title:`Hosting Control [${INSTANCE_ADI}:${PORT}]`,autoHideMenuBar:true,
  });
  win.setMenu(null);
  win.loadFile(path.join(__dirname,'index.html'), {query:{port:String(PORT)}});
}

app.whenReady().then(async()=>{
  const pid=process.pid;
  LOG_DOSYA=path.join(app.getPath('userData'),`hc_start_${pid}.log`);
  try{fs.writeFileSync(LOG_DOSYA,'');}catch(e){}
  log(`=== BAŞLADI PID:${pid} v${MEVCUT_VERSIYON} instance:${INSTANCE_ADI} ===`);
  log(`WORKDIR: ${INSTANCE_WORKDIR}`);
  log(`isPackaged:${app.isPackaged} | __dirname:${__dirname}`);
  await guncellemeyiKontrolEt();
  PORT=await bosPortBul();
  log(`Port: ${PORT}`);
  backendBaslat();
  sunucuBekle(pencereAc);
});

function temizle(){ yeniden=false; try{if(pyProcess)pyProcess.kill();}catch(e){} }
app.on('window-all-closed',()=>{temizle();app.quit();});
app.on('before-quit',()=>temizle());