# 晓寒AI回复系统 · Windows 桌面版

Electron 壳 + 内置 Python 服务（PyInstaller sidecar），双模式：

- **本机服务**：exe 内置服务端，启动时自动拉起（127.0.0.1:8765，端口被占自动顺延），数据存 `%APPDATA%\晓寒AI回复\data`。单机完整使用，含知识库与晓寒词典。
- **连接服务器**：填远程服务器地址，窗口加载远程后台，适合多员工。

功能：首次启动选模式、系统托盘（关闭最小化到托盘）、待人工新消息桌面通知+托盘闪烁、开机自启开关、窗口大小位置记忆、单实例锁、下载自动存「下载」文件夹、服务崩溃自动重启（最多 2 次）。

## 目录
- `main.js` / `preload.js`：Electron 主进程与预加载桥
- `renderer/setup.html`：首次启动选模式 / 设置 / 错误页（深空指挥舱风）
- `assets/`：icon.ico（多尺寸）、icon.png、tray.png、tray-alert.png
- `server/`：晓寒AI回复系统服务端源码（v1.4，纯标准库；OCR 需另装 Tesseract，缺失时界面有提示）
- `server-dist/`、`build-py/`、`dist/`、`node_modules/`：CI 构建产物，不进仓库

## 构建（GitHub Actions）
仓库根目录 `.github/workflows/xiaohan-ai-reply-windows.yml`：
1. PyInstaller 把 `server/app.py` 打成 onedir sidecar（admin.html、dict、docs 随包；含 pypdf/openpyxl/xlrd/Pillow 增强解析）
2. sidecar 冒烟：启动后检查 `/api/health` 与后台首页
3. electron-builder 出 NSIS 安装包 + 便携版，上传 Artifacts
4. 推 tag `aireply-win-v*` 自动发 Release

本地开发：`npm install && npm start`（开发模式自动用本机 python 跑 server/app.py）。

## 使用
- 初始账号 admin / xiaohan2026，首次登录强制改密。
- 卸载不删数据；备份 = 复制 `%APPDATA%\晓寒AI回复\data` 整个目录。
- 本机服务模式下，如需局域网其他电脑访问后台，把设置切到「连接服务器」并填本机局域网地址前，需先在服务端侧放行（当前 sidecar 只监听 127.0.0.1，多员工场景请部署服务器版）。
