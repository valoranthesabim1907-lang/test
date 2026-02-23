const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('electron', {
  ready: () => true,
  // Tarama dosyalarını diske kaydet
  taramaKaydet: (data) => ipcRenderer.invoke('tarama-kaydet', data),
  // Klasörü Explorer'da aç
  klasorAc: (yol) => ipcRenderer.invoke('klasor-ac', yol),
});
