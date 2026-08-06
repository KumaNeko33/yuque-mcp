"""
真实凭证验证：用配置里的 YUQUE_COOKIE 走一遍完整链路。
用法: python verify.py
"""

import json
import os
import subprocess
import sys

SERVER = os.path.join(os.path.dirname(__file__), "server.py")

# 从配置文件读取 cookie（不在命令行/聊天里暴露）
cfg = json.load(open(r"C:/Users/kjy/.zcode/cli/config.json", encoding="utf-8"))
cookie = cfg["mcp"]["servers"]["yuque"]["env"]["YUQUE_COOKIE"]
if not cookie:
    print("配置文件里还没有 YUQUE_COOKIE，先填上再跑")
    sys.exit(1)

# ========== 1. MCP 协议级验证：get_user ==========
proc = subprocess.Popen(
    [sys.executable, SERVER],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    stderr=subprocess.PIPE, text=True, encoding="utf-8",
    env=dict(os.environ, YUQUE_COOKIE=cookie),
)
_id = 0

def send(msg: dict) -> dict:
    global _id
    _id += 1
    msg["id"] = _id
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()
    return json.loads(proc.stdout.readline())

send({"jsonrpc": "2.0", "method": "initialize",
      "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                 "clientInfo": {"name": "verify", "version": "1.0"}}})
proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized",
                             "params": {}}) + "\n")
proc.stdin.flush()

resp = send({"jsonrpc": "2.0", "method": "tools/call",
             "params": {"name": "get_user", "arguments": {}}})
text = resp["result"]["content"][0]["text"]
print("== get_user (MCP 协议) ==")
print(text[:600])
assert "Error executing tool" not in text, f"调用失败: {text[:200]}"

proc.stdin.close()
proc.wait(timeout=10)

# ========== 2. 直接调用 list_repos 看知识库 ==========
sys.path.insert(0, os.path.dirname(__file__))
os.environ["YUQUE_COOKIE"] = cookie
import server as srv
mode = srv._resolve_mode()
books = srv._books(mode)
print("\n== list_repos: 你的知识库 ==")
for b in books:
    print(f"  id={b['id']}  name={b['name']!r}  slug={b['slug']!r}  type={b['type']}")
