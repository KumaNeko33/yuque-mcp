"""
通过 MCP 协议把复盘文档写入语雀 wp 知识库。
用法: python publish_doc.py
"""

import json
import os
import subprocess
import sys

BASE = os.path.dirname(__file__)
SERVER = os.path.join(BASE, "server.py")

# 从 ZCode 配置读取 cookie
cfg = json.load(open(r"C:/Users/kjy/.zcode/cli/config.json", encoding="utf-8"))
cookie = cfg["mcp"]["servers"]["yuque"]["env"]["YUQUE_COOKIE"]
assert cookie, "配置里没有 YUQUE_COOKIE"

# 读取本地复盘文档
body_md = open(os.path.join(BASE, "review_ssrfme.md"), encoding="utf-8").read()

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
                 "clientInfo": {"name": "publish", "version": "1.0"}}})
proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized",
                             "params": {}}) + "\n")
proc.stdin.flush()

resp = send({"jsonrpc": "2.0", "method": "tools/call",
             "params": {"name": "create_doc",
                        "arguments": {"book": "wp",
                                      "title": "【复盘】网鼎杯2020玄武组 SSRFMe：SSRF + Redis 主从复制 RCE 组合拳",
                                      "body_md": body_md}}})
text = resp["result"]["content"][0]["text"]
print(text[:800])
assert "Error executing" not in text, "创建失败"

proc.stdin.close()
proc.wait(timeout=10)
print("\n✅ 文档创建完成")
