# -*- coding: utf-8 -*-
"""小韩筋斗云 PC 版 v1.0.0 — 环境配置与网络工具（Windows 桌面版）
功能：环境自检（时区/时间/出口IP/DNS/系统代理）、时区一键切换、
系统代理开关、节点订阅导入与延迟测试、网络小工具。
诚实边界：本工具不内置 VPN 核心；节点连接需配合本地客户端（如 v2rayN/clash），
选中节点后可一键把系统代理指向本地客户端的本地端口。
"""
import base64
import json
import os
import platform
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import urllib.parse
from datetime import datetime

APP_NAME = "小韩筋斗云 PC版"
VERSION = "v1.0.0"
IS_WIN = platform.system() == "Windows"

def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

DATA_DIR = os.path.join(os.environ.get("APPDATA", app_dir()), "XiaohanJindouyunPC") if IS_WIN else os.path.join(app_dir(), "data")
os.makedirs(DATA_DIR, exist_ok=True)
NODES_FILE = os.path.join(DATA_DIR, "nodes.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")

# ---------------- 通用工具 ----------------
def run_cmd(args, timeout=15):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        return -1, str(e)

def http_get(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": "XiaohanJindouyunPC/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

# ---------------- 环境自检 ----------------
def get_timezone():
    if IS_WIN:
        code, out = run_cmd(["tzutil", "/g"])
        return out.strip() if code == 0 else "未知"
    return time.tzname[0]

def get_local_time():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def get_exit_ip():
    """出口 IP 与归属地（公开接口，多路兜底）"""
    for url, kind in [("https://ipapi.co/json/", "ipapi"),
                      ("http://ip-api.com/json/?lang=zh-CN", "ipapi2"),
                      ("https://api.ipify.org?format=json", "ipify")]:
        try:
            d = json.loads(http_get(url, 8).decode("utf-8", "ignore"))
            if kind == "ipapi":
                return d.get("ip", "?"), f"{d.get('country_name','')} {d.get('region','')} {d.get('city','')} {d.get('org','')}".strip()
            if kind == "ipapi2":
                return d.get("query", "?"), f"{d.get('country','')} {d.get('regionName','')} {d.get('city','')} {d.get('isp','')}".strip()
            return d.get("ip", "?"), "归属地接口不可用"
        except Exception:
            continue
    return "获取失败", "网络不通或接口不可用"

def get_dns_servers():
    if IS_WIN:
        code, out = run_cmd(["ipconfig", "/all"])
        dns = re.findall(r"DNS 服务器[^\n:]*:\s*([0-9a-fA-F.:]+)", out) or \
              re.findall(r"DNS Servers[^\n:]*:\s*([0-9a-fA-F.:]+)", out)
        return dns[:4] if dns else ["未解析到"]
    try:
        with open("/etc/resolv.conf") as f:
            return re.findall(r"nameserver\s+(\S+)", f.read())[:4] or ["未知"]
    except Exception:
        return ["未知"]

def get_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "未知"

# ---------------- 系统代理（Windows 注册表） ----------------
REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"

def proxy_get():
    if not IS_WIN:
        return {"enabled": False, "server": "", "note": "非 Windows 系统"}
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH) as k:
            en = winreg.QueryValueEx(k, "ProxyEnable")[0]
            try:
                srv = winreg.QueryValueEx(k, "ProxyServer")[0]
            except FileNotFoundError:
                srv = ""
        return {"enabled": bool(en), "server": srv or ""}
    except Exception as e:
        return {"enabled": False, "server": "", "note": str(e)}

def proxy_set(server):
    """server 形如 127.0.0.1:10808；空字符串=关闭"""
    if not IS_WIN:
        return False, "非 Windows 系统，无法设置"
    try:
        import winreg, ctypes
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 1 if server else 0)
            if server:
                winreg.SetValueEx(k, "ProxyServer", 0, winreg.REG_SZ, server)
        # 通知系统刷新代理设置
        ctypes.windll.Wininet.InternetSetOptionW(0, 39, 0, 0)  # SETTINGS_CHANGED
        ctypes.windll.Wininet.InternetSetOptionW(0, 37, 0, 0)  # REFRESH
        return True, "系统代理已开启：" + server if server else "系统代理已关闭"
    except Exception as e:
        return False, f"设置失败：{e}"

# ---------------- 时区切换 ----------------
TIMEZONES = [
    ("中国标准时间（北京）", "China Standard Time"),
    ("中国香港", "China Standard Time"),
    ("日本（东京）", "Tokyo Standard Time"),
    ("韩国（首尔）", "Korea Standard Time"),
    ("新加坡", "Singapore Standard Time"),
    ("美国东部（纽约）", "Eastern Standard Time"),
    ("美国中部（芝加哥）", "Central Standard Time"),
    ("美国西部（洛杉矶）", "Pacific Standard Time"),
    ("英国（伦敦）", "GMT Standard Time"),
    ("德国/法国（柏林/巴黎）", "W. Europe Standard Time"),
    ("澳大利亚（悉尼）", "AUS Eastern Standard Time"),
    ("印度（新德里）", "India Standard Time"),
]

def timezone_set(tz_id):
    if not IS_WIN:
        return False, "非 Windows 系统，无法切换"
    code, out = run_cmd(["tzutil", "/s", tz_id])
    if code == 0:
        return True, f"时区已切换为 {tz_id}"
    if "1314" in out or "privilege" in out.lower() or "权限" in out:
        return False, "切换失败：需要管理员权限。请右键本程序「以管理员身份运行」后重试。"
    return False, f"切换失败（代码 {code}）：{out.strip()[:200]}"

# ---------------- 节点订阅解析 ----------------
def b64decode_loose(s):
    s = s.strip().replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s).decode("utf-8", "ignore")

def parse_node_line(line):
    line = line.strip()
    if not line:
        return None
    try:
        if line.startswith("vmess://"):
            d = json.loads(b64decode_loose(line[8:]))
            return {"name": d.get("ps", "vmess节点"), "type": "vmess",
                    "host": d.get("add", ""), "port": int(d.get("port", 0) or 0), "raw": line}
        if line.startswith("vless://") or line.startswith("trojan://"):
            u = urllib.parse.urlparse(line)
            name = urllib.parse.unquote(u.fragment or u.hostname or "节点")
            return {"name": name, "type": u.scheme, "host": u.hostname or "",
                    "port": u.port or 443, "raw": line}
        if line.startswith("ss://"):
            rest = line[5:]
            name = ""
            if "#" in rest:
                rest, name = rest.split("#", 1)
                name = urllib.parse.unquote(name)
            if "@" in rest:
                hostport = rest.rsplit("@", 1)[1]
            else:
                hostport = b64decode_loose(rest).rsplit("@", 1)[-1]
            host, _, port = hostport.rpartition(":")
            return {"name": name or host or "ss节点", "type": "ss",
                    "host": host, "port": int(port or 0), "raw": line}
        if line.startswith("hysteria2://") or line.startswith("hy2://") or line.startswith("tuic://"):
            u = urllib.parse.urlparse(line)
            return {"name": urllib.parse.unquote(u.fragment or u.hostname or "节点"),
                    "type": u.scheme, "host": u.hostname or "", "port": u.port or 443, "raw": line}
    except Exception:
        return None
    return None

def parse_subscription_text(text):
    nodes = []
    text = text.strip()
    if "://" not in text[:200]:
        try:
            text = b64decode_loose(text)
        except Exception:
            pass
    for line in text.splitlines():
        n = parse_node_line(line)
        if n and n["host"]:
            nodes.append(n)
    return nodes

def fetch_subscription(url):
    raw = http_get(url, 15).decode("utf-8", "ignore")
    return parse_subscription_text(raw)

def tcp_ping(host, port, timeout=3.0):
    if not host or not port:
        return None
    try:
        t0 = time.time()
        with socket.create_connection((host, int(port)), timeout=timeout):
            return int((time.time() - t0) * 1000)
    except Exception:
        return None

def save_nodes(nodes):
    with open(NODES_FILE, "w", encoding="utf-8") as f:
        json.dump(nodes, f, ensure_ascii=False, indent=1)

def load_nodes():
    try:
        with open(NODES_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []

# ---------------- 网络小工具 ----------------
def flush_dns():
    if IS_WIN:
        code, out = run_cmd(["ipconfig", "/flushdns"])
        return code == 0, out.strip().splitlines()[-1] if out.strip() else "已刷新"
    return False, "非 Windows 系统"

def port_check(port):
    """查询端口占用（netstat）"""
    if not IS_WIN:
        return "非 Windows 系统"
    code, out = run_cmd(["netstat", "-ano"])
    lines = [l for l in out.splitlines() if f":{port} " in l or f":{port}\t" in l]
    return "\n".join(lines[:20]) if lines else f"端口 {port} 未被占用"

def is_admin():
    if not IS_WIN:
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False

# ================= 界面 =================
def main():
    import tkinter as tk
    from tkinter import ttk, messagebox, simpledialog, scrolledtext

    root = tk.Tk()
    root.title(f"{APP_NAME} {VERSION}")
    root.geometry("760x600")
    root.minsize(680, 520)
    try:
        root.iconbitmap(os.path.join(app_dir(), "icon.ico"))
    except Exception:
        pass

    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True, padx=8, pady=8)

    # ---- 页1 环境自检 ----
    f1 = ttk.Frame(nb); nb.add(f1, text="环境自检")
    info_vars = {k: tk.StringVar(value="—") for k in
                 ["tz", "time", "exitip", "exitloc", "lanip", "dns", "proxy", "admin"]}
    rows = [("系统时区", "tz"), ("系统时间", "time"), ("出口 IP", "exitip"),
            ("IP 归属地", "exitloc"), ("内网 IP", "lanip"), ("DNS 服务器", "dns"),
            ("系统代理", "proxy"), ("管理员权限", "admin")]
    for i, (label, key) in enumerate(rows):
        ttk.Label(f1, text=label + "：", width=14).grid(row=i, column=0, sticky="e", pady=3)
        ttk.Label(f1, textvariable=info_vars[key]).grid(row=i, column=1, sticky="w")

    def refresh_info():
        info_vars["tz"].set(get_timezone())
        info_vars["time"].set(get_local_time())
        info_vars["lanip"].set(get_lan_ip())
        info_vars["dns"].set("，".join(get_dns_servers()))
        p = proxy_get()
        info_vars["proxy"].set(("已开启 " + p["server"]) if p["enabled"] else "未开启")
        info_vars["admin"].set("是" if is_admin() else "否（切换时区需管理员运行）")
        def work():
            ip, loc = get_exit_ip()
            root.after(0, lambda: (info_vars["exitip"].set(ip), info_vars["exitloc"].set(loc)))
        info_vars["exitip"].set("查询中…")
        threading.Thread(target=work, daemon=True).start()
    ttk.Button(f1, text="一键刷新自检", command=refresh_info).grid(row=len(rows)+1, column=1, sticky="w", pady=10)
    ttk.Label(f1, text="说明：出口 IP 显示的是你当前网络对外地址；开代理后刷新可验证是否已切换。").grid(row=len(rows)+2, column=0, columnspan=2, sticky="w")

    # ---- 页2 时区与代理 ----
    f2 = ttk.Frame(nb); nb.add(f2, text="时区与代理")
    ttk.Label(f2, text="时区一键切换（切换系统时区，可能需要管理员权限）").pack(anchor="w", pady=(6, 2))
    tz_box = ttk.Combobox(f2, values=[n for n, _ in TIMEZONES], state="readonly", width=34)
    tz_box.current(0); tz_box.pack(anchor="w")
    def do_tz():
        name = tz_box.get()
        tz_id = dict(TIMEZONES)[name]
        ok, msg = timezone_set(tz_id)
        (messagebox.showinfo if ok else messagebox.showwarning)("时区切换", msg)
        refresh_info()
    ttk.Button(f2, text="切换到所选时区", command=do_tz).pack(anchor="w", pady=4)
    ttk.Button(f2, text="一键恢复中国时区", command=lambda: (timezone_set("China Standard Time"), refresh_info())).pack(anchor="w")

    ttk.Separator(f2).pack(fill="x", pady=10)
    ttk.Label(f2, text="Windows 系统代理（影响浏览器等走系统代理的软件）").pack(anchor="w")
    proxy_var = tk.StringVar(value=proxy_get().get("server") or "127.0.0.1:10808")
    ttk.Entry(f2, textvariable=proxy_var, width=30).pack(anchor="w", pady=4)
    def do_proxy(on):
        ok, msg = proxy_set(proxy_var.get().strip() if on else "")
        (messagebox.showinfo if ok else messagebox.showwarning)("系统代理", msg)
        refresh_info()
    bf = ttk.Frame(f2); bf.pack(anchor="w")
    ttk.Button(bf, text="启用代理", command=lambda: do_proxy(True)).pack(side="left", padx=2)
    ttk.Button(bf, text="关闭代理", command=lambda: do_proxy(False)).pack(side="left", padx=2)
    ttk.Label(f2, text="常用本地端口：v2rayN 10808 / Clash 7890 / sing-box 2080（以你的本地客户端为准）").pack(anchor="w", pady=4)

    # ---- 页3 节点订阅 ----
    f3 = ttk.Frame(nb); nb.add(f3, text="节点订阅")
    ttk.Label(f3, text="订阅链接：").pack(anchor="w")
    sub_var = tk.StringVar()
    ttk.Entry(f3, textvariable=sub_var, width=72).pack(anchor="w", pady=2)
    tree = ttk.Treeview(f3, columns=("name", "type", "host", "port", "ms"), show="headings", height=12)
    for c, t, w in [("name", "节点名", 200), ("type", "类型", 80), ("host", "服务器", 200), ("port", "端口", 70), ("ms", "延迟ms", 80)]:
        tree.heading(c, text=t); tree.column(c, width=w)
    tree.pack(fill="both", expand=True, pady=4)
    nodes = load_nodes()
    def render():
        tree.delete(*tree.get_children())
        for i, n in enumerate(nodes):
            tree.insert("", "end", iid=str(i), values=(n["name"], n["type"], n["host"], n["port"], n.get("ms", "")))
    def do_import():
        url = sub_var.get().strip()
        if not url:
            messagebox.showwarning("订阅", "请先填写订阅链接"); return
        def work():
            try:
                got = fetch_subscription(url)
                root.after(0, lambda: finish(got, None))
            except Exception as e:
                root.after(0, lambda: finish(None, str(e)))
        def finish(got, err):
            nonlocal nodes
            if err:
                messagebox.showwarning("订阅导入", f"导入失败：{err}"); return
            nodes = got; save_nodes(nodes); render()
            messagebox.showinfo("订阅导入", f"成功导入 {len(got)} 个节点")
        threading.Thread(target=work, daemon=True).start()
    def do_ping_all():
        def work():
            for i, n in enumerate(nodes):
                ms = tcp_ping(n["host"], n["port"])
                n["ms"] = ms if ms is not None else "超时"
                root.after(0, render)
            save_nodes(nodes)
        threading.Thread(target=work, daemon=True).start()
    def do_use_node():
        sel = tree.selection()
        if not sel:
            messagebox.showwarning("节点", "请先选中一个节点"); return
        n = nodes[int(sel[0])]
        messagebox.showinfo("使用节点",
            f"节点「{n['name']}」（{n['type']}）已选中。\n\n"
            "诚实说明：PC 版不内置 VPN 核心，节点连接需要本地客户端（如 v2rayN / Clash / sing-box）：\n"
            "1) 把该节点导入本地客户端并连接（节点原始链接已保存在本地列表）；\n"
            "2) 回到本工具「时区与代理」页，把系统代理设为本地客户端的本地端口（如 127.0.0.1:10808）。\n\n"
            "点「复制节点链接」可把原始链接复制到剪贴板，粘贴到本地客户端导入。")
    def do_copy_node():
        sel = tree.selection()
        if not sel:
            messagebox.showwarning("节点", "请先选中一个节点"); return
        root.clipboard_clear(); root.clipboard_append(nodes[int(sel[0])]["raw"])
        messagebox.showinfo("节点", "节点链接已复制到剪贴板")
    bf3 = ttk.Frame(f3); bf3.pack(anchor="w")
    ttk.Button(bf3, text="导入订阅", command=do_import).pack(side="left", padx=2)
    ttk.Button(bf3, text="全部测延迟", command=do_ping_all).pack(side="left", padx=2)
    ttk.Button(bf3, text="使用选中节点", command=do_use_node).pack(side="left", padx=2)
    ttk.Button(bf3, text="复制节点链接", command=do_copy_node).pack(side="left", padx=2)
    ttk.Label(f3, text="本地核心入口：本版不内置 VPN 核心（避免杀软误报与体积膨胀），请配合 v2rayN/Clash 使用；后续版本评估内置 sing-box。").pack(anchor="w", pady=4)
    render()

    # ---- 页4 网络工具 ----
    f4 = ttk.Frame(nb); nb.add(f4, text="网络工具")
    out = scrolledtext.ScrolledText(f4, height=16, width=88)
    out.pack(fill="both", expand=True, pady=4)
    def log(s):
        out.insert("end", s + "\n"); out.see("end")
    def tool_ip():
        log(f"内网 IP：{get_lan_ip()}")
        def work():
            ip, loc = get_exit_ip(); root.after(0, lambda: log(f"出口 IP：{ip}（{loc}）"))
        threading.Thread(target=work, daemon=True).start()
    def tool_port():
        p = simpledialog.askstring("端口查询", "输入端口号（如 8866）")
        if p and p.isdigit():
            log(port_check(int(p)))
    def tool_dns():
        ok, msg = flush_dns(); log(("✅ " if ok else "⚠️ ") + "刷新 DNS 缓存：" + msg)
    bf4 = ttk.Frame(f4); bf4.pack(anchor="w")
    ttk.Button(bf4, text="查本机 IP", command=tool_ip).pack(side="left", padx=2)
    ttk.Button(bf4, text="端口占用查询", command=tool_port).pack(side="left", padx=2)
    ttk.Button(bf4, text="刷新 DNS 缓存（一键修复）", command=tool_dns).pack(side="left", padx=2)

    # ---- 页5 关于 ----
    f5 = ttk.Frame(nb); nb.add(f5, text="关于")
    ttk.Label(f5, justify="left", text=(
        f"{APP_NAME} {VERSION}\n作者：韩晓寒 QQ：710013903\n\n"
        "功能：环境自检 / 时区切换 / 系统代理 / 节点订阅与延迟测试 / 网络小工具。\n\n"
        "诚实边界：\n"
        "· 本工具不内置 VPN 核心，节点连接需配合本地客户端（v2rayN/Clash/sing-box）；\n"
        "· 切换系统时区需要管理员权限（右键以管理员身份运行）；\n"
        "· 系统代理只影响走系统代理的软件，不等于全局 VPN；\n"
        "· 出口 IP 归属地来自公开接口，仅供参考。\n\n"
        "安卓版「小韩筋斗云」功能更全（模拟定位/一键 VPN），PC 版专注环境配置与网络工具。")).pack(anchor="w", padx=8, pady=8)

    refresh_info()
    root.mainloop()

if __name__ == "__main__":
    main()
