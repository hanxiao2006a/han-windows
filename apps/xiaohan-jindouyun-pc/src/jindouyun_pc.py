# -*- coding: utf-8 -*-
"""小韩筋斗云 PC 版 v1.1.0 — 环境配置与网络工具（Windows 桌面版）
功能：环境自检（时区/时间/出口IP/DNS/系统代理）、时区一键切换、
系统代理开关、节点订阅导入与延迟测试、GitHub时刻（GitHub 实时监测自动找节点）、网络小工具。
诚实边界：本工具不内置 VPN 核心；节点连接需配合本地客户端（如 v2rayN/clash），
选中节点后可一键把系统代理指向本地客户端的本地端口。
"""
import base64
import hashlib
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
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

APP_NAME = "小韩筋斗云 PC版"
VERSION = "v1.1.0"
IS_WIN = platform.system() == "Windows"

def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

DATA_DIR = os.path.join(os.environ.get("APPDATA", app_dir()), "XiaohanJindouyunPC") if IS_WIN else os.path.join(app_dir(), "data")
os.makedirs(DATA_DIR, exist_ok=True)
NODES_FILE = os.path.join(DATA_DIR, "nodes.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
AUTO_NODES_FILE = os.path.join(DATA_DIR, "auto_nodes.json")
AUTO_LOG_FILE = os.path.join(DATA_DIR, "github_moment.log")
PENDING_FILE = os.path.join(DATA_DIR, "pending_nodes.json")
TEST_BUDGET_PER_CYCLE = 800  # 每轮最多测速节点数，其余进待测队列下轮继续

# ---------------- 通用工具 ----------------
def run_cmd(args, timeout=15):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        return -1, str(e)

def http_get(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": "XiaohanJindouyunPC/1.1"})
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

def parse_clash_yaml(text):
    """轻量解析 Clash YAML 的 proxies 列表（仅取 name/type/server/port，raw 存占位说明）"""
    nodes = []
    blocks = re.split(r"(?m)^\s*-\s+name:", text)
    for b in blocks[1:]:
        name = b.strip().splitlines()[0].strip().strip("'\"") if b.strip() else "clash节点"
        mt = re.search(r"type:\s*([\w-]+)", b)
        ms_ = re.search(r"server:\s*([^\s,}]+)", b)
        mp = re.search(r"port:\s*(\d+)", b)
        if ms_ and mp:
            host = ms_.group(1).strip("'\"")
            nodes.append({"name": name or host, "type": (mt.group(1) if mt else "clash"),
                          "host": host, "port": int(mp.group(1)),
                          "raw": f"clash://{host}:{mp.group(1)}（Clash订阅节点，请用Clash客户端导入整份订阅）"})
    return nodes

def parse_subscription_text(text):
    nodes = []
    text = text.strip()
    if "proxies:" in text[:4000] and "://" not in text[:200]:
        cn = parse_clash_yaml(text)
        if cn:
            return cn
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


# ---------------- GitHub时刻：GitHub 实时监测自动找节点 ----------------
# 内置公开源（2026-12-21 逐个实测可达且含节点；均为公开仓库 raw 文件，可增删）
AUTO_SOURCES = [
    {"name": "ermaozi/get_subscribe", "url": "https://raw.githubusercontent.com/ermaozi/get_subscribe/main/subscribe/v2ray.txt"},
    {"name": "ermaozi Clash订阅", "url": "https://raw.githubusercontent.com/ermaozi/get_subscribe/main/subscribe/clash.yml"},
    {"name": "Pawdroid/Free-servers", "url": "https://raw.githubusercontent.com/Pawdroid/Free-servers/main/sub"},
    {"name": "freefq/free", "url": "https://raw.githubusercontent.com/freefq/free/master/v2"},
    {"name": "ts-sf/fly", "url": "https://raw.githubusercontent.com/ts-sf/fly/main/v2"},
    {"name": "au1rxx/free-vpn-subscriptions", "url": "https://raw.githubusercontent.com/au1rxx/free-vpn-subscriptions/main/output/v2ray-base64.txt"},
    {"name": "MatinGhanbari/v2ray-configs", "url": "https://raw.githubusercontent.com/MatinGhanbari/v2ray-configs/main/subscriptions/v2ray/all_sub.txt"},
    {"name": "w1770946466/Auto_proxy", "url": "https://raw.githubusercontent.com/w1770946466/Auto_proxy/main/Long_term_subscription_num"},
]
GH_SEARCH_QUERIES = ["v2ray subscription free nodes", "vmess vless free subscription", "free proxy nodes subscription"]
GH_COMMON_PATHS = ["sub", "v2", "v2ray.txt", "subscribe/v2ray.txt", "output/v2ray-base64.txt",
                   "subscriptions/v2ray/all_sub.txt", "All_Configs_Sub.txt", "v2ray"]
MONITOR_INTERVALS = [15, 30, 60]
SEARCH_INTERVAL_H = 6
SWEEP_INTERVAL_H = 24
SCHED_TASK_NAME = "XiaohanJindouyunPC-GitHubMoment"

DEFAULT_SETTINGS = {
    "github_moment_enabled": True,      # GitHub时刻监测开关（默认开）
    "interval_min": 30,                  # 监测间隔（分钟）
    "sched_task_enabled": False,         # Windows 计划任务（默认关）
    "auto_delete_failed": True,          # 清扫自动删除连续失败节点（默认开）
    "last_check_ts": 0,                  # 上次检查时间
    "last_search_ts": 0,                 # 上次 Search 发现新源时间
    "last_sweep_ts": 0,                  # 上次每日全量清扫时间
    "source_state": {},                  # url -> {etag, hash}
    "discovered_sources": [],            # Search 发现的新源 [{name,url}]
    "last_stats": {},                    # 上轮统计
}

def load_settings():
    st = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            st.update(json.load(f))
    except Exception:
        pass
    if st.get("interval_min") not in MONITOR_INTERVALS:
        st["interval_min"] = 30
    return st

def save_settings(st):
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)

def is_due(last_ts, interval_hours, now=None):
    """距上次是否已超过间隔（24h 清扫 / 6h 搜索判定）"""
    now = now if now is not None else time.time()
    return (now - (last_ts or 0)) >= interval_hours * 3600

def content_hash(body):
    if isinstance(body, str):
        body = body.encode("utf-8", "ignore")
    return hashlib.sha256(body or b"").hexdigest()[:16]

def _default_opener(url, etag=None, timeout=20):
    """返回 (status, headers, body)；304 时 body 为空"""
    headers = {"User-Agent": "XiaohanJindouyunPC/1.1"}
    if etag:
        headers["If-None-Match"] = etag
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers.items()), r.read()
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return 304, dict(e.headers.items()) if e.headers else {}, b""
        raise

def fetch_source_if_changed(url, state=None, opener=None, force=False):
    """ETag 条件拉取：未变返回 changed=False 不解析；变化才解析节点。
    返回 (changed, nodes, new_state)"""
    state = state or {}
    opener = opener or _default_opener
    status, headers, body = opener(url, None if force else state.get("etag"))
    new_state = {"etag": headers.get("ETag") or headers.get("etag") or state.get("etag", ""),
                 "hash": state.get("hash", "")}
    if status == 304:
        return False, [], new_state
    h = content_hash(body)
    new_state["hash"] = h
    if not force and h and h == state.get("hash"):
        return False, [], new_state
    text = body.decode("utf-8", "ignore") if isinstance(body, (bytes, bytearray)) else str(body)
    return True, parse_subscription_text(text), new_state

def dedupe_nodes(nodes):
    """按 raw 去重，再按 (type,host,port) 去重，保序"""
    seen_raw, seen_key, out = set(), set(), []
    for n in nodes:
        raw = (n.get("raw") or "").strip()
        key = (n.get("type", ""), (n.get("host") or "").lower(), int(n.get("port") or 0))
        if raw and raw in seen_raw:
            continue
        if key in seen_key:
            continue
        seen_raw.add(raw); seen_key.add(key); out.append(n)
    return out

def test_nodes_concurrent(nodes, max_workers=24, timeout=3.0):
    """并发 TCP 测速，只保留通的并按延迟排序"""
    if not nodes:
        return []
    def one(n):
        ms = tcp_ping(n.get("host", ""), n.get("port", 0), timeout=timeout)
        if ms is None:
            return None
        m = dict(n); m["ms"] = ms
        return m
    alive = []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        for r in ex.map(one, nodes):
            if r:
                alive.append(r)
    alive.sort(key=lambda x: x["ms"])
    return alive

def node_key(n):
    return (n.get("type", ""), (n.get("host") or "").lower(), int(n.get("port") or 0))

def merge_auto_nodes(existing, new_alive, dead_keys=None):
    """合并自动节点：去掉失效的，加入新可用，按延迟排序；返回 (merged, added_count)"""
    dead = set(dead_keys or [])
    merged = {node_key(n): n for n in existing if node_key(n) not in dead}
    added = 0
    for n in new_alive:
        k = node_key(n)
        if k not in merged:
            added += 1
        merged[k] = n
    out = sorted(merged.values(), key=lambda x: x["ms"] if isinstance(x.get("ms"), int) else 999999)
    return out, added

def save_auto_nodes(nodes):
    with open(AUTO_NODES_FILE, "w", encoding="utf-8") as f:
        json.dump({"updated_ts": int(time.time()), "nodes": nodes}, f, ensure_ascii=False, indent=1)

def load_auto_nodes():
    try:
        with open(AUTO_NODES_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d.get("nodes", []) if isinstance(d, dict) else d
    except Exception:
        return []

def auto_log(msg):
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        with open(AUTO_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    return line

def parse_github_search_response(data):
    """解析 GitHub Search API（repositories）响应 → 候选仓库列表（可测）"""
    repos = []
    for it in (data or {}).get("items", []):
        full = it.get("full_name", "")
        branch = it.get("default_branch", "main")
        if full:
            repos.append({"full_name": full, "branch": branch,
                          "stars": it.get("stargazers_count", 0)})
    return repos

def candidate_raw_urls(repo):
    full, branch = repo["full_name"], repo.get("branch", "main")
    return [f"https://raw.githubusercontent.com/{full}/{branch}/{p}" for p in GH_COMMON_PATHS]

def discover_sources_via_search(opener=None, max_new=5, log_cb=None):
    """每 6 小时一次：Search API 发现新源，逐个候选 raw 验证能解析出节点才收录。
    匿名限流：搜索每小时 10 次，本函数每轮最多 3 次搜索请求。"""
    opener = opener or _default_opener
    known = {s["url"] for s in AUTO_SOURCES}
    found = []
    for q in GH_SEARCH_QUERIES[:3]:
        if len(found) >= max_new:
            break
        api = "https://api.github.com/search/repositories?q=" + urllib.parse.quote(q) + "&sort=updated&per_page=10"
        try:
            status, headers, body = opener(api, None)
            if status != 200:
                continue
            repos = parse_github_search_response(json.loads(body.decode("utf-8", "ignore")))
        except Exception as e:
            if log_cb: log_cb(f"GitHub时刻：Search 查询失败（{e}），跳过")
            continue
        for repo in repos:
            if len(found) >= max_new:
                break
            for url in candidate_raw_urls(repo):
                if url in known:
                    continue
                try:
                    st2, _h, body2 = opener(url, None)
                    if st2 != 200:
                        continue
                    nodes = parse_subscription_text(body2.decode("utf-8", "ignore"))
                    if len(nodes) >= 3:
                        found.append({"name": repo["full_name"], "url": url})
                        known.add(url)
                        if log_cb: log_cb(f"GitHub时刻：发现新源 {repo['full_name']}（{len(nodes)} 个节点）")
                        break
                except Exception:
                    continue
    return found

def save_pending(nodes):
    with open(PENDING_FILE, "w", encoding="utf-8") as f:
        json.dump(nodes, f, ensure_ascii=False, indent=1)

def load_pending():
    try:
        with open(PENDING_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []

def mark_test_results(nodes, results):
    """results: {node_key: ms或None}。写入 ms/failed/fail_count（失败累加，成功清零）"""
    for n in nodes:
        ms = results.get(node_key(n), "skip")
        if ms == "skip":
            continue
        if ms is None:
            n["ms"] = "超时"; n["failed"] = True
            n["fail_count"] = int(n.get("fail_count", 0)) + 1
        else:
            n["ms"] = ms; n["failed"] = False; n["fail_count"] = 0
    return nodes

def filter_failed(nodes):
    """返回 (保留, 失败) 两组（失败=最近测试标记 failed）"""
    keep = [n for n in nodes if not n.get("failed")]
    failed = [n for n in nodes if n.get("failed")]
    return keep, failed

def apply_sweep_results(nodes, results, auto_delete=True, fail_threshold=2):
    """清扫：按重测结果更新；连续失败>=threshold 且 auto_delete 时删除。
    返回 (保留节点, 删除节点)"""
    mark_test_results(nodes, results)
    removed, kept = [], []
    for n in nodes:
        if auto_delete and int(n.get("fail_count", 0)) >= fail_threshold:
            removed.append(n)
        else:
            kept.append(n)
    kept.sort(key=lambda x: x["ms"] if isinstance(x.get("ms"), int) else 999999)
    return kept, removed

def run_github_moment_cycle(full_sweep=False, log_cb=None, opener=None, tester=None):
    """GitHub时刻一轮监测：ETag 检查各源 → 变化的拉取解析 → 新节点进待测队列 →
    每轮测速预算内测速 → 可用合并；full_sweep 时全源强制拉取 + 全部自动节点重测，
    连续失败节点按设置自动删除。返回统计 dict。"""
    tester = tester or (lambda ns: test_nodes_concurrent(ns))
    st = load_settings()
    sources = list(AUTO_SOURCES) + list(st.get("discovered_sources", []))
    state = dict(st.get("source_state", {}))
    existing = load_auto_nodes()
    existing_keys = {node_key(n) for n in existing}
    pending = load_pending()
    pending_keys = {node_key(n) for n in pending}
    stats = {"sources": len(sources), "changed": 0, "fetched": 0,
             "new_alive": 0, "removed": 0, "alive_total": len(existing), "pending": 0}
    fresh = []
    for src in sources:
        url = src["url"]
        try:
            changed, nodes, ns = fetch_source_if_changed(url, state.get(url), opener=opener, force=full_sweep)
            state[url] = ns
            if changed:
                stats["changed"] += 1
                for n in nodes:
                    n["source"] = src["name"]
                fresh.extend(nodes)
                stats["fetched"] += len(nodes)
        except Exception as e:
            if log_cb: log_cb(f"GitHub时刻：源 {src['name']} 拉取失败（{e}），跳过")
    fresh = dedupe_nodes(fresh)
    for n in fresh:
        k = node_key(n)
        if k not in existing_keys and k not in pending_keys:
            pending.append(n); pending_keys.add(k)
    # 本轮测速预算：测 pending 前 N 个
    batch = pending[:TEST_BUDGET_PER_CYCLE]
    rest = pending[TEST_BUDGET_PER_CYCLE:]
    alive_new = tester(batch) if batch else []
    now = int(time.time())
    for n in alive_new:
        n["found_ts"] = now; n["failed"] = False; n["fail_count"] = 0
    save_pending(rest)
    stats["pending"] = len(rest)
    removed_nodes = []
    if full_sweep and existing:
        retested = tester(existing)
        results = {node_key(n): n.get("ms") for n in retested}
        for n in existing:
            if node_key(n) not in results:
                results[node_key(n)] = None
        existing, removed_nodes = apply_sweep_results(
            existing, results, auto_delete=bool(st.get("auto_delete_failed", True)))
        stats["removed"] = len(removed_nodes)
        for n in removed_nodes:
            auto_log(f"GitHub时刻清扫删除连续失败节点：{n.get('name','')}（{n.get('host','')}:{n.get('port','')}）")
    merged, added = merge_auto_nodes(existing, alive_new, [])
    save_auto_nodes(merged)
    stats["new_alive"] = added
    stats["alive_total"] = len(merged)
    st["source_state"] = state
    st["last_check_ts"] = now
    if full_sweep:
        st["last_sweep_ts"] = now
    st["last_stats"] = stats
    save_settings(st)
    msg = (f"GitHub时刻{'全量清扫' if full_sweep else '监测'}完成：源 {stats['sources']} 个，"
           f"变化 {stats['changed']} 个，拉取 {stats['fetched']} 个，新增可用 {added} 个，"
           f"清理失效 {stats['removed']} 个，待测队列 {len(rest)} 个，自动节点共 {len(merged)} 个")
    auto_log(msg)
    if log_cb: log_cb(msg)
    return stats

def github_moment_due_actions(st, now=None):
    """根据时间判断本轮该做什么：{sweep: 是否全量清扫, search: 是否发现新源}"""
    return {"sweep": is_due(st.get("last_sweep_ts", 0), SWEEP_INTERVAL_H, now),
            "search": is_due(st.get("last_search_ts", 0), SEARCH_INTERVAL_H, now)}

def sched_task_set(enabled):
    """Windows 计划任务：每天 09:00 静默运行一轮 GitHub时刻（默认关）"""
    if not IS_WIN:
        return False, "非 Windows 系统"
    if enabled:
        exe = sys.executable if getattr(sys, "frozen", False) else os.path.join(app_dir(), "XiaohanJindouyunPC.exe")
        code, out = run_cmd(["schtasks", "/Create", "/TN", SCHED_TASK_NAME,
                             "/TR", f'"{exe}" --github-moment-silent',
                             "/SC", "DAILY", "/ST", "09:00", "/F"])
        return code == 0, ("计划任务已创建（每天 09:00 静默监测）" if code == 0 else f"创建失败：{out.strip()[:200]}")
    code, out = run_cmd(["schtasks", "/Delete", "/TN", SCHED_TASK_NAME, "/F"])
    return code == 0, ("计划任务已删除" if code == 0 else "计划任务不存在或删除失败")


# ---------------- sing-box 核心：一键使用节点 ----------------
SINGBOX_VERSION = "1.14.10"
LOCAL_PROXY_ADDR = "127.0.0.1:10808"

def find_core():
    """定位内置 sing-box.exe（安装版 {app}/core/，绿色版同目录 core/）"""
    cands = [os.path.join(app_dir(), "core", "sing-box.exe"),
             os.path.join(app_dir(), "sing-box.exe"),
             os.path.join(os.path.dirname(app_dir()), "core", "sing-box.exe")]
    for c in cands:
        if os.path.isfile(c):
            return c
    return cands[0]

def parse_node_detail(raw):
    """从节点原始链接解析 sing-box 所需的完整字段"""
    raw = (raw or "").strip()
    d = {"type": "", "host": "", "port": 0, "name": ""}
    try:
        if raw.startswith("vmess://"):
            j = json.loads(b64decode_loose(raw[8:]))
            d.update(type="vmess", host=j.get("add", ""), port=int(j.get("port", 0) or 0),
                     name=j.get("ps", ""), uuid=j.get("id", ""), alter_id=int(j.get("aid", 0) or 0),
                     security=j.get("scy", "auto") or "auto", network=j.get("net", "tcp"),
                     tls=(j.get("tls") == "tls"), sni=j.get("sni", "") or j.get("host", ""),
                     ws_path=j.get("path", ""), ws_host=j.get("host", ""))
            return d
        if raw.startswith(("vless://", "trojan://", "hysteria2://", "hy2://", "tuic://")):
            u = urllib.parse.urlparse(raw)
            q = dict(urllib.parse.parse_qsl(u.query))
            scheme = u.scheme.replace("hy2", "hysteria2")
            d.update(type=scheme, host=u.hostname or "", port=u.port or 443,
                     name=urllib.parse.unquote(u.fragment or ""),
                     uuid=urllib.parse.unquote(u.username or ""),
                     password=urllib.parse.unquote(u.password or u.username or ""),
                     flow=q.get("flow", ""), security=q.get("security", ""),
                     sni=q.get("sni", ""), network=q.get("type", "tcp"),
                     ws_path=q.get("path", ""), ws_host=q.get("host", ""),
                     pbk=q.get("pbk", ""), sid=q.get("sid", ""), fp=q.get("fp", ""),
                     obfs=q.get("obfs", ""), obfs_password=q.get("obfs-password", ""),
                     congestion=q.get("congestion_control", "bbr"),
                     alpn=q.get("alpn", ""))
            d["tls"] = d["security"] in ("tls", "reality") or scheme in ("trojan", "hysteria2", "tuic")
            return d
        if raw.startswith("ss://"):
            rest = raw[5:]; name = ""
            if "#" in rest:
                rest, name = rest.split("#", 1); name = urllib.parse.unquote(name)
            if "@" in rest:
                cred, hostport = rest.rsplit("@", 1)
                try:
                    cred = b64decode_loose(cred)
                except Exception:
                    cred = urllib.parse.unquote(cred)
            else:
                dec = b64decode_loose(rest)
                cred, hostport = dec.rsplit("@", 1)
            method, _, password = cred.partition(":")
            host, _, port = hostport.rpartition(":")
            d.update(type="ss", host=host, port=int(port or 0), name=name,
                     method=method, password=password)
            return d
    except Exception:
        return d
    return d

def _tls_block(det):
    tls = {"enabled": True, "server_name": det.get("sni") or det.get("host", "")}
    if det.get("security") == "reality" and det.get("pbk"):
        tls["reality"] = {"enabled": True, "public_key": det["pbk"], "short_id": det.get("sid", "")}
        tls["utls"] = {"enabled": True, "fingerprint": det.get("fp") or "chrome"}
    if det.get("alpn"):
        tls["alpn"] = [a for a in det["alpn"].split(",") if a]
    return tls

def _transport_block(det):
    net = (det.get("network") or "tcp").lower()
    if net == "ws":
        t = {"type": "ws", "path": det.get("ws_path") or "/"}
        if det.get("ws_host"):
            t["headers"] = {"Host": det["ws_host"]}
        return t
    if net == "grpc":
        return {"type": "grpc", "service_name": det.get("ws_path") or ""}
    if net in ("httpupgrade", "http-upgrade"):
        t = {"type": "httpupgrade", "path": det.get("ws_path") or "/"}
        if det.get("ws_host"):
            t["host"] = det["ws_host"]
        return t
    return None

def build_singbox_config(node):
    """按节点类型生成 sing-box 配置（mixed 入站 127.0.0.1:10808，系统代理模式）"""
    det = parse_node_detail(node.get("raw", ""))
    if not det.get("host") or not det.get("port"):
        # 兜底：用列表里的 host/port（Clash 占位节点无完整凭据，无法一键使用）
        raise ValueError("该节点缺少完整连接凭据（可能是 Clash 订阅占位节点），请改用本地客户端导入整份订阅")
    t = det["type"]
    ob = {"type": t if t != "ss" else "shadowsocks", "tag": "proxy",
          "server": det["host"], "server_port": int(det["port"])}
    if t == "vmess":
        ob.update(uuid=det.get("uuid", ""), security=det.get("security", "auto"),
                  alter_id=int(det.get("alter_id", 0) or 0))
        if det.get("tls"): ob["tls"] = _tls_block(det)
        tr = _transport_block(det)
        if tr: ob["transport"] = tr
    elif t == "vless":
        ob.update(uuid=det.get("uuid", ""))
        if det.get("flow"): ob["flow"] = det["flow"]
        if det.get("tls"): ob["tls"] = _tls_block(det)
        tr = _transport_block(det)
        if tr: ob["transport"] = tr
    elif t == "trojan":
        ob.update(password=det.get("password", ""), tls=_tls_block(det))
        tr = _transport_block(det)
        if tr: ob["transport"] = tr
    elif t == "ss":
        ob.update(method=det.get("method", ""), password=det.get("password", ""))
    elif t == "hysteria2":
        ob.update(password=det.get("password", ""), tls=_tls_block(det))
        if det.get("obfs"):
            ob["obfs"] = {"type": det["obfs"], "password": det.get("obfs_password", "")}
    elif t == "tuic":
        ob.update(uuid=det.get("uuid", ""), password=det.get("password", ""),
                  congestion_control=det.get("congestion", "bbr"), tls=_tls_block(det))
    else:
        raise ValueError(f"暂不支持一键使用该节点类型：{t or '未知'}")
    return {
        "log": {"level": "info"},
        "inbounds": [{"type": "mixed", "tag": "in", "listen": "127.0.0.1", "listen_port": 10808}],
        "outbounds": [ob, {"type": "direct", "tag": "direct"}],
        "route": {"final": "proxy"},
    }

class CoreManager:
    """sing-box 核心状态机：idle → starting → running；失败回滚代理设置。"""
    def __init__(self, core_path=None, proxy_set_fn=None, proxy_get_fn=None,
                 spawn_fn=None, port_check_fn=None, node_ping_fn=None, config_path=None):
        self.core_path = core_path or find_core()
        self.proxy_set_fn = proxy_set_fn or proxy_set
        self.proxy_get_fn = proxy_get_fn or proxy_get
        self.spawn_fn = spawn_fn or self._spawn
        self.port_check_fn = port_check_fn or (lambda: tcp_ping("127.0.0.1", 10808, timeout=1.0) is not None)
        self.node_ping_fn = node_ping_fn or (lambda n: tcp_ping(n.get("host", ""), n.get("port", 0), timeout=3.0))
        self.config_path = config_path or os.path.join(DATA_DIR, "singbox-config.json")
        self.state = "idle"
        self.proc = None
        self.current_node = None
        self.prev_proxy = None

    def _spawn(self, args):
        return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _proc_alive(self):
        return self.proc is not None and self.proc.poll() is None

    def _restore_proxy(self):
        prev = self.prev_proxy or {}
        if prev.get("enabled") and prev.get("server"):
            self.proxy_set_fn(prev["server"])
        else:
            self.proxy_set_fn("")

    def _kill(self):
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try: self.proc.kill()
                except Exception: pass
            self.proc = None

    def start(self, node):
        """一键使用：预检节点 → 写配置 → 启核心 → 等本地端口 → 设系统代理。失败回滚。"""
        if self.state == "running" and self.current_node and node_key(self.current_node) == node_key(node):
            return True, "已在使用该节点"
        if not os.path.isfile(self.core_path):
            return False, f"未找到内置核心 sing-box.exe（{self.core_path}），请重新安装本程序"
        ms = self.node_ping_fn(node)
        if ms is None and node.get("type") not in ("hysteria2", "hy2", "tuic"):
            return False, f"节点「{node.get('name','')}」连接不上（TCP 不通），已取消，未改动代理设置"
        try:
            cfg = build_singbox_config(node)
        except ValueError as e:
            return False, str(e)
        prev_node = self.current_node
        was_running = self.state == "running"
        if self.prev_proxy is None:
            self.prev_proxy = self.proxy_get_fn()
        self.state = "starting"
        self._kill()
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=1)
            self.proc = self.spawn_fn([self.core_path, "run", "-c", self.config_path])
            ok = False
            for _ in range(25):
                if not self._proc_alive():
                    break
                if self.port_check_fn():
                    ok = True; break
                time.sleep(0.2)
            if not ok:
                raise RuntimeError("核心启动后本地端口 10808 未就绪")
            pok, pmsg = self.proxy_set_fn(LOCAL_PROXY_ADDR)
            if not pok:
                raise RuntimeError(f"系统代理设置失败：{pmsg}")
            self.state = "running"
            self.current_node = node
            return True, f"已连接：{node.get('name','')}（{node.get('type','')}，延迟 {ms if ms is not None else 'UDP类未测'}ms）"
        except Exception as e:
            self._kill()
            self.state = "idle"; self.current_node = None
            if was_running and prev_node:
                ok2, msg2 = self.start(prev_node)
                if ok2:
                    return False, f"切换失败（{e}），已自动切回原节点「{prev_node.get('name','')}」"
            self._restore_proxy()
            self.prev_proxy = None
            return False, f"启动失败：{e}。已回滚代理设置"

    def stop(self):
        """停用：停核心 + 恢复使用前的代理设置"""
        self._kill()
        self._restore_proxy()
        self.state = "idle"; self.current_node = None; self.prev_proxy = None
        return True, "已停用，系统代理已恢复"

    def status_text(self):
        if self.state == "running" and self.current_node:
            n = self.current_node
            return f"🟢 已连接：{n.get('name','')}（{n.get('type','')}）· 系统代理模式"
        if self.state == "starting":
            return "🟡 正在连接…"
        return "⚪ 未连接（选中节点点「一键使用」）"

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

    # ---- 共享：核心一键使用 + 节点测试/删除 ----
    core_mgr = CoreManager()
    conn_status = tk.StringVar(value=core_mgr.status_text())
    def conn_refresh():
        conn_status.set(core_mgr.status_text())
    def on_app_exit():
        try:
            if core_mgr.state == "running":
                core_mgr.stop()
        except Exception:
            pass
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_app_exit)

    def ui_use_node(node_list, tree):
        sel = tree.selection()
        if not sel:
            messagebox.showwarning("一键使用", "请先选中一个节点"); return
        node = node_list[int(sel[0])]
        conn_status.set("🟡 正在连接…")
        def work():
            ok, msg = core_mgr.start(node)
            def done():
                conn_refresh()
                (messagebox.showinfo if ok else messagebox.showwarning)("一键使用", msg)
                refresh_info()
            root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def ui_stop_core():
        ok, msg = core_mgr.stop()
        conn_refresh(); refresh_info()
        messagebox.showinfo("一键使用", msg)

    def ui_test_all(get_nodes, save_fn, render_fn):
        nodes = get_nodes()
        if not nodes:
            messagebox.showinfo("节点测试", "列表为空"); return
        def work():
            results = {}
            def one(n):
                return node_key(n), tcp_ping(n.get("host", ""), n.get("port", 0), timeout=3.0)
            with ThreadPoolExecutor(max_workers=24) as ex:
                for k, ms in ex.map(one, nodes):
                    results[k] = ms
            mark_test_results(nodes, results)
            save_fn(nodes)
            failed = [n for n in nodes if n.get("failed")]
            def done():
                render_fn()
                msg = f"测试完成：共 {len(nodes)} 个，失败 {len(failed)} 个（已标红）"
                if core_mgr.state == "running" and core_mgr.current_node and core_mgr.current_node.get("failed"):
                    if messagebox.askyesno("节点测试", msg + "\n\n正在使用的节点测试失败，是否停用并切换到最快的可用节点？"):
                        alive = [n for n in nodes if not n.get("failed")]
                        alive.sort(key=lambda x: x["ms"] if isinstance(x.get("ms"), int) else 999999)
                        if alive:
                            ok, m2 = core_mgr.start(alive[0]); conn_refresh()
                            messagebox.showinfo("一键使用", m2)
                        else:
                            core_mgr.stop(); conn_refresh()
                            messagebox.showwarning("一键使用", "没有可用节点，已停用")
                    return
                messagebox.showinfo("节点测试", msg)
            root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def ui_delete_failed(get_nodes, save_fn, render_fn):
        nodes = get_nodes()
        keep, failed = filter_failed(nodes)
        if not failed:
            messagebox.showinfo("删除失败节点", "没有标记为失败的节点（先点「全部测试」）"); return
        if not messagebox.askyesno("删除失败节点", f"将删除 {len(failed)} 个失败节点，保留 {len(keep)} 个，确定吗？"):
            return
        if core_mgr.state == "running" and core_mgr.current_node and core_mgr.current_node in failed:
            core_mgr.stop(); conn_refresh()
        save_fn(keep)
        render_fn()
        messagebox.showinfo("删除失败节点", f"已删除 {len(failed)} 个失败节点")

    def ui_delete_selected(get_nodes, save_fn, render_fn, tree):
        sel = tree.selection()
        if not sel:
            messagebox.showwarning("删除节点", "请先选中一个节点"); return
        nodes = get_nodes()
        node = nodes[int(sel[0])]
        if not messagebox.askyesno("删除节点", f"删除节点「{node.get('name','')}」？"):
            return
        if core_mgr.state == "running" and core_mgr.current_node and node_key(core_mgr.current_node) == node_key(node):
            core_mgr.stop(); conn_refresh()
        nodes = [n for n in nodes if node_key(n) != node_key(node)]
        save_fn(nodes); render_fn()

    def bind_node_menu(tree, get_nodes, save_fn, render_fn):
        menu = tk.Menu(root, tearoff=0)
        menu.add_command(label="一键使用", command=lambda: ui_use_node(get_nodes(), tree))
        menu.add_command(label="复制节点链接", command=lambda: (
            root.clipboard_clear(), root.clipboard_append(get_nodes()[int(tree.selection()[0])]["raw"]))
            if tree.selection() else None)
        menu.add_command(label="删除该节点", command=lambda: ui_delete_selected(get_nodes, save_fn, render_fn, tree))
        def popup(e):
            row = tree.identify_row(e.y)
            if row:
                tree.selection_set(row)
                menu.tk_popup(e.x_root, e.y_root)
        tree.bind("<Button-3>", popup)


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
    tree.tag_configure("failed", foreground="red")
    tree.tag_configure("inuse", foreground="green")
    def render():
        tree.delete(*tree.get_children())
        for i, n in enumerate(nodes):
            tags = ()
            if core_mgr.state == "running" and core_mgr.current_node and node_key(core_mgr.current_node) == node_key(n):
                tags = ("inuse",)
            elif n.get("failed"):
                tags = ("failed",)
            tree.insert("", "end", iid=str(i), values=(n["name"], n["type"], n["host"], n["port"], n.get("ms", "")), tags=tags)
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
    def get_manual():
        return nodes
    def save_manual(ns):
        nonlocal nodes
        nodes = ns; save_nodes(nodes)
    def do_copy_node():
        sel = tree.selection()
        if not sel:
            messagebox.showwarning("节点", "请先选中一个节点"); return
        root.clipboard_clear(); root.clipboard_append(nodes[int(sel[0])]["raw"])
        messagebox.showinfo("节点", "节点链接已复制到剪贴板")
    ttk.Label(f3, textvariable=conn_status, font=("", 10, "bold")).pack(anchor="w", pady=2)
    bf3 = ttk.Frame(f3); bf3.pack(anchor="w")
    ttk.Button(bf3, text="导入订阅", command=do_import).pack(side="left", padx=2)
    ttk.Button(bf3, text="⚡ 一键使用", command=lambda: ui_use_node(nodes, tree)).pack(side="left", padx=2)
    ttk.Button(bf3, text="停用", command=ui_stop_core).pack(side="left", padx=2)
    ttk.Button(bf3, text="全部测试", command=lambda: ui_test_all(get_manual, save_manual, render)).pack(side="left", padx=2)
    ttk.Button(bf3, text="删除失败节点", command=lambda: ui_delete_failed(get_manual, save_manual, render)).pack(side="left", padx=2)
    ttk.Button(bf3, text="删除选中", command=lambda: ui_delete_selected(get_manual, save_manual, render, tree)).pack(side="left", padx=2)
    ttk.Button(bf3, text="复制节点链接", command=do_copy_node).pack(side="left", padx=2)
    bind_node_menu(tree, get_manual, save_manual, render)
    ttk.Label(f3, wraplength=720, justify="left", text="一键使用：内置 sing-box 核心（v" + SINGBOX_VERSION + "），选中节点即自动连接并设置系统代理（127.0.0.1:10808）；这是系统代理模式（非 TUN 全局），部分应用不走系统代理。失败节点标红，可一键删除。").pack(anchor="w", pady=4)
    render()

    # ---- 页 GitHub时刻（实时监测自动找节点） ----
    fgm = ttk.Frame(nb); nb.add(fgm, text="GitHub时刻")
    gm_settings = load_settings()
    gm_status = tk.StringVar(value="GitHub时刻：准备中…")
    ttk.Label(fgm, textvariable=gm_status, font=("", 10, "bold")).pack(anchor="w", pady=4)
    gm_enabled = tk.BooleanVar(value=bool(gm_settings.get("github_moment_enabled", True)))
    gm_interval = tk.StringVar(value=str(gm_settings.get("interval_min", 30)))
    gm_sched = tk.BooleanVar(value=bool(gm_settings.get("sched_task_enabled", False)))
    gm_ctrl = ttk.Frame(fgm); gm_ctrl.pack(anchor="w")
    def gm_save_cfg():
        st = load_settings()
        st["github_moment_enabled"] = gm_enabled.get()
        st["interval_min"] = int(gm_interval.get())
        save_settings(st)
        gm_update_status()
    ttk.Checkbutton(gm_ctrl, text="GitHub时刻实时监测", variable=gm_enabled, command=gm_save_cfg).pack(side="left", padx=2)
    ttk.Label(gm_ctrl, text="检查间隔（分钟）：").pack(side="left", padx=(10, 2))
    gm_iv_box = ttk.Combobox(gm_ctrl, textvariable=gm_interval, values=[str(x) for x in MONITOR_INTERVALS], state="readonly", width=5)
    gm_iv_box.pack(side="left"); gm_iv_box.bind("<<ComboboxSelected>>", lambda e: gm_save_cfg())
    def gm_sched_toggle():
        ok, msg = sched_task_set(gm_sched.get())
        st = load_settings(); st["sched_task_enabled"] = gm_sched.get() if ok else False
        if not ok:
            gm_sched.set(False)
        save_settings(st)
        (messagebox.showinfo if ok else messagebox.showwarning)("GitHub时刻计划任务", msg)
    ttk.Checkbutton(gm_ctrl, text="每天09:00计划任务静默监测", variable=gm_sched, command=gm_sched_toggle).pack(side="left", padx=8)
    gm_tree = ttk.Treeview(fgm, columns=("name", "type", "host", "port", "ms", "source"), show="headings", height=11)
    for c, t, w in [("name", "节点名", 170), ("type", "类型", 70), ("host", "服务器", 180), ("port", "端口", 60), ("ms", "延迟ms", 70), ("source", "来源", 140)]:
        gm_tree.heading(c, text=t); gm_tree.column(c, width=w)
    gm_tree.pack(fill="both", expand=True, pady=4)
    gm_log_box = scrolledtext.ScrolledText(fgm, height=6, width=88)
    gm_log_box.pack(fill="x", pady=2)
    def gm_log(msg):
        root.after(0, lambda: (gm_log_box.insert("end", msg + "\n"), gm_log_box.see("end")))
    gm_tree.tag_configure("failed", foreground="red")
    gm_tree.tag_configure("inuse", foreground="green")
    def gm_render():
        auto = load_auto_nodes()
        gm_tree.delete(*gm_tree.get_children())
        for i, n in enumerate(auto):
            tags = ()
            if core_mgr.state == "running" and core_mgr.current_node and node_key(core_mgr.current_node) == node_key(n):
                tags = ("inuse",)
            elif n.get("failed"):
                tags = ("failed",)
            gm_tree.insert("", "end", iid=str(i), values=(n["name"], n["type"], n["host"], n["port"], n.get("ms", ""), n.get("source", "")), tags=tags)
        return auto
    def gm_get():
        return load_auto_nodes()
    def gm_save(ns):
        save_auto_nodes(ns)
    def gm_update_status(new_count=None):
        st = load_settings()
        last = st.get("last_check_ts", 0)
        last_txt = datetime.fromtimestamp(last).strftime("%H:%M") if last else "尚未检查"
        total = len(load_auto_nodes())
        if not gm_enabled.get():
            gm_status.set(f"GitHub时刻已暂停 · 上次检查 {last_txt} · 自动节点 {total} 个")
            nb.tab(fgm, text="GitHub时刻")
            return
        nc = new_count if new_count is not None else st.get("last_stats", {}).get("new_alive", 0)
        star = "✨ " if nc else ""
        gm_status.set(f"{star}GitHub时刻监测中 · 上次检查 {last_txt} · 新增可用节点 {nc} · 自动节点共 {total} 个")
        nb.tab(fgm, text=f"GitHub时刻 ({total})" if total else "GitHub时刻")
    gm_running = {"busy": False}
    def gm_run(full_sweep=False, manual=False):
        if gm_running["busy"]:
            if manual: messagebox.showinfo("GitHub时刻", "正在监测中，请稍候")
            return
        gm_running["busy"] = True
        gm_status.set("GitHub时刻：正在检查 GitHub 节点源…")
        def work():
            try:
                st = load_settings()
                due = github_moment_due_actions(st)
                if due["search"]:
                    new_src = discover_sources_via_search(log_cb=gm_log)
                    if new_src:
                        st2 = load_settings()
                        known = {x["url"] for x in st2.get("discovered_sources", [])}
                        st2["discovered_sources"] = list(st2.get("discovered_sources", [])) + [x for x in new_src if x["url"] not in known]
                        st2["last_search_ts"] = int(time.time()); save_settings(st2)
                stats = run_github_moment_cycle(full_sweep=full_sweep or due["sweep"], log_cb=gm_log)
                def done():
                    gm_render(); gm_update_status(stats["new_alive"])
                    if stats["new_alive"]:
                        gm_log(f"✨ GitHub时刻：新增可用节点 {stats['new_alive']} 个，已按延迟排序")
                    gm_running["busy"] = False
                root.after(0, done)
            except Exception as e:
                root.after(0, lambda: (gm_log(f"GitHub时刻监测出错：{e}"), gm_update_status(), gm_running.update(busy=False)))
        threading.Thread(target=work, daemon=True).start()
    def gm_copy():
        auto = load_auto_nodes(); sel = gm_tree.selection()
        if not sel:
            messagebox.showwarning("GitHub时刻", "请先选中一个自动节点"); return
        root.clipboard_clear(); root.clipboard_append(auto[int(sel[0])]["raw"])
        messagebox.showinfo("GitHub时刻", "节点链接已复制，可粘贴到本地客户端导入")
    ttk.Label(fgm, textvariable=conn_status, font=("", 10, "bold")).pack(anchor="w", pady=2)
    gm_bf = ttk.Frame(fgm); gm_bf.pack(anchor="w", pady=2)
    ttk.Button(gm_bf, text="⚡ 一键使用", command=lambda: ui_use_node(gm_get(), gm_tree)).pack(side="left", padx=2)
    ttk.Button(gm_bf, text="停用", command=ui_stop_core).pack(side="left", padx=2)
    ttk.Button(gm_bf, text="立即检查", command=lambda: gm_run(False, True)).pack(side="left", padx=2)
    ttk.Button(gm_bf, text="立即全量清扫", command=lambda: gm_run(True, True)).pack(side="left", padx=2)
    ttk.Button(gm_bf, text="全部测试", command=lambda: ui_test_all(gm_get, gm_save, gm_render)).pack(side="left", padx=2)
    ttk.Button(gm_bf, text="删除失败节点", command=lambda: ui_delete_failed(gm_get, gm_save, gm_render)).pack(side="left", padx=2)
    ttk.Button(gm_bf, text="删除选中", command=lambda: ui_delete_selected(gm_get, gm_save, gm_render, gm_tree)).pack(side="left", padx=2)
    ttk.Button(gm_bf, text="复制节点链接", command=gm_copy).pack(side="left", padx=2)
    bind_node_menu(gm_tree, gm_get, gm_save, gm_render)
    gm_autodel = tk.BooleanVar(value=bool(gm_settings.get("auto_delete_failed", True)))
    def gm_autodel_toggle():
        st = load_settings(); st["auto_delete_failed"] = gm_autodel.get(); save_settings(st)
    ttk.Checkbutton(fgm, text="清扫自动删除连续失败节点（连续2次失败删除，记日志）", variable=gm_autodel, command=gm_autodel_toggle).pack(anchor="w", pady=2)
    ttk.Label(fgm, wraplength=720, justify="left", text=(
        "说明：GitHub时刻在应用运行期间按间隔监测 GitHub 公开节点源（源有更新才拉取测速）；"
        "每天自动全量清扫一次（重测并清理失效节点）；每 6 小时用 GitHub Search 发现新源。"
        "免费节点来自公开仓库，稳定性差、可能随时失效，请勿用于敏感账号；选中节点点「一键使用」即可连接（内置 sing-box 核心，系统代理模式非 TUN 全局）；TCP 测速对 UDP 类节点（hysteria2/tuic）仅供参考。")).pack(anchor="w", pady=4)
    gm_render(); gm_update_status()
    def gm_monitor_loop():
        # 启动即检查一次（距上次检查超过间隔或从未检查时），之后按间隔循环
        first = True
        while True:
            try:
                st = load_settings()
                if st.get("github_moment_enabled", True):
                    interval = int(st.get("interval_min", 30)) * 60
                    if first or is_due(st.get("last_check_ts", 0), interval / 3600):
                        root.after(0, lambda: gm_run(False, False))
                first = False
            except Exception:
                pass
            time.sleep(60)
    threading.Thread(target=gm_monitor_loop, daemon=True).start()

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
        "功能：环境自检 / 时区切换 / 系统代理 / 节点订阅与延迟测试 / GitHub时刻（GitHub 实时监测自动找节点）/ 网络小工具。\n\n"
        "诚实边界：\n"
        "· v1.1.0 起内置 sing-box 核心，节点可一键使用（系统代理模式，非 TUN 全局，部分应用不走系统代理）；\n"
        "· 切换系统时区需要管理员权限（右键以管理员身份运行）；\n"
        "· 系统代理只影响走系统代理的软件，不等于全局 VPN；\n"
        "· 出口 IP 归属地来自公开接口，仅供参考；\n"
        "· GitHub时刻的免费节点来自公开仓库，稳定性差，请勿用于敏感账号。\n\n"
        "安卓版「小韩筋斗云」功能更全（模拟定位/一键 VPN），PC 版专注环境配置与网络工具。")).pack(anchor="w", padx=8, pady=8)

    refresh_info()
    root.mainloop()

if __name__ == "__main__":
    if "--github-moment-silent" in sys.argv:
        # 计划任务静默运行：跑一轮 GitHub时刻后退出（不打开界面）
        try:
            st = load_settings()
            due = github_moment_due_actions(st)
            if due["search"]:
                new_src = discover_sources_via_search()
                if new_src:
                    st2 = load_settings()
                    known = {x["url"] for x in st2.get("discovered_sources", [])}
                    st2["discovered_sources"] = list(st2.get("discovered_sources", [])) + [x for x in new_src if x["url"] not in known]
                    st2["last_search_ts"] = int(time.time()); save_settings(st2)
            stats = run_github_moment_cycle(full_sweep=due["sweep"])
            print("GitHub时刻静默监测完成：", stats)
        except Exception as e:
            print("GitHub时刻静默监测失败：", e)
        sys.exit(0)
    main()
