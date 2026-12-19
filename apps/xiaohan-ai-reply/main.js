// 晓寒AI回复系统 Windows 桌面版 —— Electron 主进程
// 双模式：本机服务（内置 Python sidecar） / 连接服务器（远程后台）
// 功能：首次启动选模式、系统托盘、待人工提醒、开机自启、窗口记忆、单实例锁、下载管理
const { app, BrowserWindow, Tray, Menu, Notification, ipcMain, shell, session, nativeImage, dialog } = require('electron');
const path = require('path');
const fs = require('fs');
const http = require('http');
const https = require('https');
const { spawn } = require('child_process');

const APP_NAME = '晓寒AI回复';
const DEFAULT_PORT = 8765;

// ---------- 设置持久化 ----------
const settingsPath = () => path.join(app.getPath('userData'), 'settings.json');
const DEFAULT_SETTINGS = {
  mode: null,               // 'local' | 'remote'，null = 首次启动未选
  serverUrl: '',            // 远程模式地址，如 https://kf.example.com
  localPort: DEFAULT_PORT,  // 本机服务端口（冲突时自动顺延并记住）
  autoLaunch: false,
  minimizeToTray: true,
  windowBounds: null,
  windowMaximized: false,
};
let settings = { ...DEFAULT_SETTINGS };

function loadSettings() {
  try {
    const raw = fs.readFileSync(settingsPath(), 'utf-8');
    settings = { ...DEFAULT_SETTINGS, ...JSON.parse(raw) };
  } catch (_) { settings = { ...DEFAULT_SETTINGS }; }
  return settings;
}
function saveSettings() {
  try { fs.writeFileSync(settingsPath(), JSON.stringify(settings, null, 2), 'utf-8'); } catch (_) {}
}

// ---------- 全局状态 ----------
let mainWindow = null;
let setupWindow = null;
let tray = null;
let serverProc = null;
let serverOrigin = null;      // 当前后台地址，如 http://127.0.0.1:8765
let serverRestarts = 0;
let quitting = false;
let lastPending = 0;
let pollTimer = null;
let trayFlashTimer = null;
let trayFlashOn = false;

const iconPath = (name) => path.join(__dirname, 'assets', name);

// ---------- 小工具 ----------
function httpGet(url, headers = {}, timeoutMs = 4000) {
  return new Promise((resolve) => {
    const lib = url.startsWith('https:') ? https : http;
    const req = lib.get(url, { headers, timeout: timeoutMs }, (res) => {
      let body = '';
      res.on('data', (c) => { body += c; });
      res.on('end', () => resolve({ status: res.statusCode, body }));
    });
    req.on('timeout', () => { req.destroy(); resolve({ status: 0, body: '' }); });
    req.on('error', () => resolve({ status: 0, body: '' }));
  });
}

async function waitHealth(origin, tries = 60) {
  for (let i = 0; i < tries; i++) {
    const r = await httpGet(origin + '/api/health', {}, 1500);
    if (r.status === 200) return true;
    await new Promise((r2) => setTimeout(r2, 500));
  }
  return false;
}

function logServer(chunk) {
  try {
    const p = path.join(app.getPath('userData'), 'server.log');
    fs.appendFileSync(p, chunk.toString());
  } catch (_) {}
}

// ---------- 本机服务（sidecar） ----------
function sidecarCommand() {
  // 打包后：resources/server/xiaohan-server.exe（PyInstaller onedir）
  if (app.isPackaged) {
    return { cmd: path.join(process.resourcesPath, 'server', 'xiaohan-server.exe'), args: [], cwd: path.join(process.resourcesPath, 'server') };
  }
  // 开发模式：用本机 python 跑 server/app.py
  const serverDir = path.join(__dirname, 'server');
  const exe = path.join(__dirname, 'server-dist', 'xiaohan-server', process.platform === 'win32' ? 'xiaohan-server.exe' : 'xiaohan-server');
  if (fs.existsSync(exe)) return { cmd: exe, args: [], cwd: path.dirname(exe) };
  return { cmd: process.platform === 'win32' ? 'python' : 'python3', args: [path.join(serverDir, 'app.py')], cwd: serverDir };
}

async function startLocalServer() {
  const dataDir = path.join(app.getPath('userData'), 'data');
  fs.mkdirSync(dataDir, { recursive: true });
  const { cmd, args, cwd } = sidecarCommand();
  let port = settings.localPort || DEFAULT_PORT;

  for (let attempt = 0; attempt < 8; attempt++) {
    const origin = `http://127.0.0.1:${port}`;
    // 端口上若已有本系统在跑（上次未退干净），直接复用
    const pre = await httpGet(origin + '/api/health', {}, 800);
    if (pre.status === 200) { serverOrigin = origin; settings.localPort = port; saveSettings(); return origin; }

    logServer(`\n[${new Date().toISOString()}] 启动本机服务 ${cmd} port=${port}\n`);
    serverProc = spawn(cmd, args, {
      cwd,
      windowsHide: true,
      env: { ...process.env, DATA_DIR: dataDir, PORT: String(port), HOST: '127.0.0.1', PYTHONIOENCODING: 'utf-8' },
    });
    serverProc.stdout.on('data', logServer);
    serverProc.stderr.on('data', logServer);
    let exited = false;
    serverProc.on('exit', (code) => {
      exited = true;
      logServer(`[${new Date().toISOString()}] 本机服务退出 code=${code}\n`);
      if (!quitting && serverOrigin === origin && serverRestarts < 2) {
        serverRestarts++;
        setTimeout(() => { if (!quitting) startLocalServer().then((o) => { if (o && mainWindow) mainWindow.loadURL(o + '/'); }); }, 1500);
      }
    });
    serverProc.on('error', (err) => { exited = true; logServer(`启动失败: ${err.message}\n`); });

    const ok = await waitHealth(origin, 40);
    if (ok) { serverOrigin = origin; settings.localPort = port; saveSettings(); serverRestarts = 0; return origin; }
    if (!exited && serverProc) { try { serverProc.kill(); } catch (_) {} }
    port += 1; // 端口被占等原因，顺延重试
  }
  return null;
}

function stopLocalServer() {
  if (serverProc) { try { serverProc.kill(); } catch (_) {} serverProc = null; }
}

// ---------- 窗口 ----------
function createMainWindow(url) {
  const bounds = settings.windowBounds || { width: 1400, height: 900 };
  mainWindow = new BrowserWindow({
    ...bounds,
    minWidth: 980, minHeight: 640,
    title: APP_NAME,
    icon: iconPath('icon.png'),
    backgroundColor: '#070b1a',
    autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false },
  });
  if (settings.windowMaximized) mainWindow.maximize();
  mainWindow.loadURL(url + '/');

  mainWindow.on('close', (e) => {
    saveWindowState();
    if (!quitting && settings.minimizeToTray && tray) { e.preventDefault(); mainWindow.hide(); }
  });
  mainWindow.on('closed', () => { mainWindow = null; });
  mainWindow.webContents.setWindowOpenHandler(({ url: u }) => {
    if (serverOrigin && u.startsWith(serverOrigin)) return { action: 'allow' };
    shell.openExternal(u);
    return { action: 'deny' };
  });
  mainWindow.webContents.on('did-fail-load', (_e, code, desc, validatedUrl, isMainFrame) => {
    if (isMainFrame && code !== -3) showError(`页面加载失败（${code} ${desc}）`, validatedUrl);
  });
}

function saveWindowState() {
  if (!mainWindow) return;
  settings.windowMaximized = mainWindow.isMaximized();
  if (!mainWindow.isMaximized()) settings.windowBounds = mainWindow.getBounds();
  saveSettings();
}

function createSetupWindow(view = 'setup', extra = {}) {
  if (setupWindow) { setupWindow.focus(); setupWindow.webContents.send('xh:show-view', view, extra); return; }
  setupWindow = new BrowserWindow({
    width: 880, height: 640, resizable: false,
    title: APP_NAME + ' · 设置',
    icon: iconPath('icon.png'),
    backgroundColor: '#070b1a',
    autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false },
  });
  setupWindow.loadFile(path.join(__dirname, 'renderer', 'setup.html'), { query: { view, ...extra } });
  setupWindow.on('closed', () => { setupWindow = null; });
}

function showError(message, url) {
  createSetupWindow('error', { message, url: url || serverOrigin || '' });
}

function showMain() {
  if (mainWindow) { if (mainWindow.isMinimized()) mainWindow.restore(); mainWindow.show(); mainWindow.focus(); }
  else if (serverOrigin) createMainWindow(serverOrigin);
}

// ---------- 托盘与待人工提醒 ----------
function trayImage(alert) {
  const img = nativeImage.createFromPath(iconPath(alert ? 'tray-alert.png' : 'tray.png'));
  return img.isEmpty() ? nativeImage.createFromPath(iconPath('icon.png')) : img;
}

function updateTrayMenu() {
  if (!tray) return;
  const modeText = settings.mode === 'remote' ? `连接服务器：${settings.serverUrl}` : `本机服务：${serverOrigin || '启动中…'}`;
  tray.setToolTip(`${APP_NAME}\n${modeText}\n待人工：${lastPending} 条`);
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: '打开主窗口', click: showMain },
    { label: `待人工处理：${lastPending} 条`, click: showMain },
    { type: 'separator' },
    { label: '设置（模式/自启/托盘）', click: () => createSetupWindow('settings') },
    { label: '打开数据目录', click: () => shell.openPath(path.join(app.getPath('userData'), 'data')) },
    { label: '查看服务日志', click: () => shell.openPath(path.join(app.getPath('userData'), 'server.log')) },
    { type: 'separator' },
    { label: '退出', click: () => { quitting = true; app.quit(); } },
  ]));
}

function flashTray(on) {
  if (on && !trayFlashTimer) {
    trayFlashTimer = setInterval(() => { trayFlashOn = !trayFlashOn; if (tray) tray.setImage(trayImage(trayFlashOn)); }, 600);
    if (mainWindow) mainWindow.flashFrame(true);
  } else if (!on && trayFlashTimer) {
    clearInterval(trayFlashTimer); trayFlashTimer = null; trayFlashOn = false;
    if (tray) tray.setImage(trayImage(lastPending > 0));
    if (mainWindow) mainWindow.flashFrame(false);
  }
}

let cachedToken = '';
async function pollHandoffs() {
  if (!serverOrigin) return;
  try {
    // 后台令牌存页面 localStorage（Bearer），从主窗口读取并缓存（窗口隐藏/关闭后仍可用）
    if (mainWindow && !mainWindow.isDestroyed()) {
      try {
        const t = await mainWindow.webContents.executeJavaScript('localStorage.getItem("xh_token")||""', true);
        if (t) cachedToken = t;
      } catch (_) {}
    }
    if (!cachedToken) return; // 未登录，不提醒
    const r = await httpGet(serverOrigin + '/api/admin/handoffs', { Authorization: 'Bearer ' + cachedToken }, 4000);
    if (r.status !== 200) return;
    const data = JSON.parse(r.body);
    const pending = data.pending || 0;
    if (pending > lastPending) {
      const first = (data.items || []).find((i) => i.status === 'pending');
      const n = new Notification({
        title: `${APP_NAME} · 有新的待人工消息`,
        body: first ? `${first.company_name || ''} ${first.channel || ''}：${(first.question || '').slice(0, 60)}` : `当前待人工 ${pending} 条`,
        icon: iconPath('icon.png'),
      });
      n.on('click', showMain);
      n.show();
      flashTray(true);
    }
    if (pending === 0) flashTray(false);
    lastPending = pending;
    if (tray) { tray.setImage(trayImage(pending > 0)); updateTrayMenu(); }
  } catch (_) {}
}

function createTray() {
  tray = new Tray(trayImage(false));
  tray.on('click', showMain);
  tray.on('double-click', showMain);
  updateTrayMenu();
  pollTimer = setInterval(pollHandoffs, 15000);
  setTimeout(pollHandoffs, 4000);
}

// ---------- 启动流程 ----------
async function boot() {
  loadSettings();
  applyAutoLaunch();
  if (!settings.mode) { createSetupWindow('setup'); return; }
  await enterMode();
}

async function enterMode() {
  if (settings.mode === 'remote') {
    serverOrigin = normalizeUrl(settings.serverUrl);
    if (!serverOrigin) { showError('服务器地址无效，请在设置里重新填写。', settings.serverUrl); return; }
    const r = await httpGet(serverOrigin + '/api/health', {}, 5000);
    if (r.status !== 200) { showError('连不上服务器，请检查地址和网络后重试。', serverOrigin); return; }
  } else {
    createSetupWindow('loading');
    const origin = await startLocalServer();
    if (!origin) { showError('本机服务启动失败，请查看服务日志后重试。', ''); return; }
  }
  if (setupWindow) { setupWindow.close(); setupWindow = null; }
  createMainWindow(serverOrigin);
  updateTrayMenu();
}

function normalizeUrl(u) {
  if (!u) return null;
  let s = String(u).trim();
  if (!/^https?:\/\//i.test(s)) s = 'http://' + s;
  try { const url = new URL(s); return url.origin; } catch (_) { return null; }
}

function applyAutoLaunch() {
  try { app.setLoginItemSettings({ openAtLogin: !!settings.autoLaunch, path: process.execPath }); } catch (_) {}
}

// ---------- IPC ----------
ipcMain.handle('xh:get-state', () => ({
  settings, serverOrigin, version: app.getVersion(), dataDir: path.join(app.getPath('userData'), 'data'),
}));

ipcMain.handle('xh:test-remote', async (_e, url) => {
  const origin = normalizeUrl(url);
  if (!origin) return { ok: false, error: '地址格式不对，示例：https://kf.example.com 或 192.168.1.10:8765' };
  const r = await httpGet(origin + '/api/health', {}, 6000);
  if (r.status === 200) return { ok: true, origin };
  return { ok: false, error: r.status ? `服务器返回 ${r.status}，可能不是晓寒AI回复系统地址` : '连不上该地址，请检查服务器是否已启动、地址是否正确' };
});

ipcMain.handle('xh:choose-mode', async (_e, payload) => {
  settings.mode = payload.mode;
  if (payload.mode === 'remote') settings.serverUrl = normalizeUrl(payload.serverUrl) || payload.serverUrl;
  saveSettings();
  await enterMode();
  return { ok: true };
});

ipcMain.handle('xh:save-settings', async (_e, payload) => {
  const modeChanged = payload.mode && payload.mode !== settings.mode;
  const urlChanged = payload.serverUrl !== undefined && normalizeUrl(payload.serverUrl) !== normalizeUrl(settings.serverUrl);
  Object.assign(settings, payload);
  if (payload.serverUrl !== undefined) settings.serverUrl = normalizeUrl(payload.serverUrl) || payload.serverUrl;
  saveSettings();
  applyAutoLaunch();
  updateTrayMenu();
  if (modeChanged || (settings.mode === 'remote' && urlChanged)) {
    stopLocalServer(); serverOrigin = null; lastPending = 0;
    if (mainWindow) { mainWindow.close(); mainWindow = null; }
    await enterMode();
  }
  return { ok: true };
});

ipcMain.handle('xh:retry', async () => { await enterMode(); return { ok: true }; });
ipcMain.handle('xh:open-data-dir', () => shell.openPath(path.join(app.getPath('userData'), 'data')));
ipcMain.handle('xh:open-log', () => shell.openPath(path.join(app.getPath('userData'), 'server.log')));

// ---------- 下载管理 ----------
function setupDownloads() {
  session.defaultSession.on('will-download', (_e, item) => {
    const dir = app.getPath('downloads');
    let name = item.getFilename() || 'download';
    let target = path.join(dir, name);
    let n = 1;
    while (fs.existsSync(target)) { const ext = path.extname(name); target = path.join(dir, name.slice(0, name.length - ext.length) + ` (${n++})` + ext); }
    item.setSavePath(target);
    item.once('done', (_ev, state) => {
      if (state === 'completed') {
        const note = new Notification({ title: '下载完成', body: target, icon: iconPath('icon.png') });
        note.on('click', () => shell.showItemInFolder(target));
        note.show();
      }
    });
  });
}

// ---------- 应用生命周期 ----------
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', showMain);
  app.whenReady().then(() => {
    createTray();
    setupDownloads();
    boot();
  });
  app.on('window-all-closed', () => { /* 托盘常驻，不退出 */ });
  app.on('activate', showMain);
  app.on('before-quit', () => { quitting = true; saveWindowState(); stopLocalServer(); if (pollTimer) clearInterval(pollTimer); });
}
