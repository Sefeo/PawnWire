# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Two persistent workers using the recorder's Windows admission code."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
import struct
import zlib


def pair(exe, limit):
    with TemporaryDirectory() as root:
        workers = []
        try:
            def send(p, cmd):
                print(cmd, file=p.stdin, flush=True)

            def receive(p):
                line = p.stdout.readline()
                if not line:
                    raise RuntimeError("worker exited")
                return line.strip()

            for _ in range(2):
                workers.append(subprocess.Popen([exe, root], stdin=subprocess.PIPE,
                                                stdout=subprocess.PIPE, text=True))
            assert [receive(w) for w in workers] == ["ready", "ready"]
            if isinstance(limit, str):
                a, b = workers

                def check(worker, command, expected="0"):
                    send(worker, command)
                    actual = receive(worker)
                    assert actual == expected, (limit, command, actual, expected)

                def ceiling(worker, of):
                    """What one worker reads as the other's ceiling. The program then wants the scan it was made for."""
                    send(worker, f"probe {of.pid}")
                    found = receive(worker)
                    send(worker, "scan")
                    receive(worker)
                    return int(found)

                if limit == "lower":
                    # A ring with one slot. Its scan-free release must leave others a count of exactly its files.
                    store, journal, slot = 1 << 31, 4152, 4096
                    check(a, "history")
                    check(b, "history")
                    check(a, f"reserve {journal} {store}")
                    check(a, f"fill {journal}", str(journal))
                    check(a, f"reserve {journal + slot} {store}")
                    assert ceiling(b, a) == journal + slot
                    (Path(root) / str(a.pid) / "slot").write_bytes(bytes(slot))
                    check(b, "guard", "guarded")
                    check(a, f"lower {journal}", "4")       # Busy. The higher ceiling stays.
                    check(b, "unguard", "free")
                    assert ceiling(b, a) == journal + slot
                    check(a, f"lower {journal}")
                    assert ceiling(b, a) == journal
                    check(b, "safety", str(journal + slot))
                    check(b, "guard", "guarded")
                    check(a, f"lower {journal}")            # Nothing to change, so nobody is waited for.
                    check(b, "unguard", "free")
                    cap = 32 << 20
                    check(b, f"reserve {cap - journal - slot + 1} {store}", "1")
                    check(b, f"reserve {cap - journal - slot} {store}")
                    print(limit, "PASS")
                    return
                if limit == "step":
                    mib = 1 << 20
                    full = 5 * mib
                    for need, expected in ((100, 100 + 65536), (131072, 196608), (400000, 600000)):
                        check(a, f"reserve {need} {full}")
                        assert ceiling(b, a) == expected, (need, ceiling(b, a), expected)
                    check(a, f"reserve {3 * mib} {full}")
                    assert ceiling(b, a) == 4 * mib          # Never more than 1 MiB ahead.
                    check(b, f"reserve {mib + 1} {full}", "1")
                    check(b, f"reserve {mib} {full}")
                    check(a, f"reserve {4 * mib} {full}")
                    check(a, f"reserve {4 * mib + 1} {full}", "1")
                    send(b, "exit")
                    assert b.wait(5) == 0
                    left = full - 56                         # The dead worker leaves its header.
                    check(a, f"reserve {left + 1} {full}", "1")
                    check(a, f"reserve {left} {full}")
                    print(limit, "PASS")
                    return
                if limit == "history":
                    check(a, "history")
                    check(b, "history")
                    cap = 32 << 20
                    check(a, f"reserve 4152 {1 << 31}")
                    (Path(root) / str(a.pid) / "slot").write_bytes(bytes(4096))
                    check(b, f"reserve {cap - 4152} {1 << 31}")
                    check(a, f"reserve 4152 {1 << 31}", "1")
                    send(a, "exit")
                    assert a.wait(5) == 0
                    check(b, f"reserve {cap - 4151} {1 << 31}", "1")
                    print(limit, "PASS")
                    return
                folder = Path(root) / "dead"
                folder.mkdir()
                journal = folder / "journal.bin"
                source = folder / "blocks.bin.part"
                source.write_bytes(bytes(100))
                generation = bytes([42]) + bytes(15)
                raw = struct.pack("<II16s16sqI", 0x31525750, 1, generation, generation, 200000, 32)
                original = raw + struct.pack("<I", zlib.crc32(raw) if limit == "high" else 0) + b"tail"
                journal.write_bytes(original)
                check(a, "inspect")
                check(b, "inspect")
                check(a, "deny" if limit == "deny" else "reader", "held")
                check(b, "live")
                if limit == "fallback":
                    check(b, "claim")
                    check(b, "permission", "6")
                    check(a, "live", "56")
                    check(b, "unsupported")
                    send(a, "exit")
                    assert a.wait(5) == 0
                    assert not journal.exists()
                    journal.write_bytes(b"new")
                    check(b, "retire")
                    assert journal.read_bytes() == b"new"
                elif limit == "death":
                    check(b, "claim")
                    # Worker exits with the claim still held. No explicit Release.
                    send(b, "exit")
                    assert b.wait(5) == 0
                    check(a, "claim")
                    check(a, "retire")
                    assert not journal.exists()
                elif limit in ("high", "deny", "torn"):
                    check(b, "reserve 100 260")
                    if limit == "deny":
                        check(b, "claim", "4")
                    assert journal.read_bytes() == original
                else:
                    check(b, "foreign", "5")
                    source.rename(folder / "other")
                    source.write_bytes(bytes(100))
                    check(b, "claim", "5")
                    assert journal.read_bytes() == original
                    source.unlink()
                    (folder / "other").rename(source)
                    send(a, "claim")
                    send(b, "claim")
                    results = [receive(w) for w in workers]
                    assert sorted(results) == ["0", "4"], results
                    owner, other = (workers[results.index(i)] for i in ("0", "4"))
                    check(other, "live", "56")
                    check(owner, "release", "released")
                    check(other, "claim")
                    owner, other = other, owner
                    check(owner, "grow")
                    check(other, "live", "200")
                    check(other, "reserve 100 299", "1")
                    check(owner, "retire")
                    assert not journal.exists()
                    journal.write_bytes(b"replacement")
                    check(owner, "retire")
                    assert journal.read_bytes() == b"replacement"
                print(limit, "reader and claim PASS")
                return
            if limit == 5000:
                a, b = workers
                (Path(root) / str(a.pid) / "rival").write_bytes(bytes(1000))
                send(a, "reserve 4096 5000")
                assert receive(a) == "1"
                send(a, "reserve 4000 5000")
                assert receive(a) == "0"
                send(b, "reserve 100 5000")
                assert receive(b) == "1"
                send(b, f"probe {a.pid}")
                assert receive(b) == "5000"
                send(a, "exit")
                assert a.wait(5) == 0
                send(b, "scan")
                assert receive(b) == "1056"
                print("foreign bytes and owner exit under guard PASS")
                return
            for w in workers:
                send(w, f"reserve 4096 {limit}")
            results = [receive(w) for w in workers]
            assert sorted(results) == (["0", "0"] if limit == 200000 else ["0", "1"]), results
            if limit == 4096:
                owner = workers[results.index("0")]
                other = workers[results.index("1")]
                send(owner, "torn")
                assert receive(owner) == "torn"
                send(owner, "reserve 4096 4096")
                assert receive(owner) == "0"
                send(owner, "reserve 4097 200000")
                assert receive(owner) == "3"
                send(other, "reserve 200 200000")
                assert receive(other) == "3"
                send(owner, "exit")
                assert owner.wait(5) == 0
                assert (Path(root) / str(owner.pid) / "journal.bin").stat().st_size == 56
                send(other, "reserve 4096 4096")
                assert receive(other) == "1"
                send(other, "reserve 4040 4096")
                assert receive(other) == "0"
            print(limit, results, "PASS")
        finally:
            for w in workers:
                if w.poll() is None:
                    send(w, "exit")
                    w.wait(5)
                w.stdin.close()
                w.stdout.close()


if __name__ == "__main__":
    pair(sys.argv[1], 200000)
    pair(sys.argv[1], 4096)
    pair(sys.argv[1], 5000)
    for scenario in ("history", "lower", "step", "high", "deny", "torn", "compete", "fallback", "death"):
        pair(sys.argv[1], scenario)
