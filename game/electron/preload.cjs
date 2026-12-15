const { contextBridge } = require('electron');

// Minimal bridge for now; steamworks.js wiring arrives in M5.
contextBridge.exposeInMainWorld('__electron', {
  shell: true,
  versions: process.versions,
});
