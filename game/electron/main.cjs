const { app, BrowserWindow } = require('electron');
const path = require('node:path');

const DEV_URL = process.env.VITE_DEV_SERVER_URL || 'http://localhost:5173';

function createWindow() {
  const win = new BrowserWindow({
    width: 1600,
    height: 900,
    backgroundColor: '#2c1f16',
    autoHideMenuBar: true,
    title: 'Project Sovereign',
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  // Packaged (or forced): load the built bundle; otherwise the Vite dev server.
  if (app.isPackaged || process.env.SOVEREIGN_LOAD_DIST === '1') {
    win.loadFile(path.join(__dirname, '..', 'dist', 'index.html'));
  } else {
    win.loadURL(DEV_URL);
  }
}

app.whenReady().then(createWindow);
app.on('window-all-closed', () => app.quit());
