"""A conversion's listener must never become a host listener."""

import json
import os
import select
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which("pasta"), reason="Linux pasta runtime required")
def test_conversion_network_has_no_incoming_port_forwarding():
    script = """import socket,json,os,sys
s=socket.socket()
s.bind(("0.0.0.0",0))
s.listen()
print(json.dumps({"port":s.getsockname()[1],"namespace":os.readlink("/proc/self/ns/net")}),flush=True)
sys.stdin.readline()
"""
    args = [
        "pasta",
        "--quiet",
        "--foreground",
        "--config-net",
        "-t",
        "none",
        "-u",
        "none",
        "-T",
        "none",
        "-U",
        "none",
        "--no-map-gw",
        "--",
        "/usr/bin/python3",
        "-c",
        script,
    ]
    process = subprocess.Popen(
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert select.select([process.stdout], [], [], 10)[
            0
        ], "Namespace startup timed out"
        message = process.stdout.readline()
        assert message, process.stderr.read()
        server = json.loads(message)
        assert server["namespace"] != os.readlink("/proc/self/ns/net")
        import socket

        with socket.socket() as connection:
            connection.settimeout(1)
            assert connection.connect_ex(("127.0.0.1", server["port"])) != 0
    finally:
        process.communicate("exit\n", timeout=10)
