"""Odbiornik telemetrii: F1 24, ACC albo GT7.

Uruchomienie (z katalogu glownego projektu):

    python -m telemetry.receiver --game f1 --port 20777
    python -m telemetry.receiver --game acc --host 192.168.1.50 --port 9000
    python -m telemetry.receiver --game gt7 --ps4-ip 192.168.1.30

F1 24 wysyla dane sam, na wskazany w grze adres IP i port.
ACC odpowiada tylko temu, kto sie zarejestruje — ten program robi to sam.
GT7 wysyla tylko temu, kto poprosi — ten program wysyla heartbeat co 1 s.
"""

from __future__ import annotations

import argparse
import socket
import sys
import time
from datetime import datetime
from pathlib import Path

from .acc import AccAdapter, build_registration
from .f1_24 import F1UdpAdapter
from .live_delta import LiveDelta
from .gt7 import RECEIVE_PORT as GT7_RECEIVE_PORT
from .gt7 import SEND_PORT as GT7_SEND_PORT
from .gt7 import GT7Adapter
from .model import Recorder
from .sectors import TRACKS


class Reporter:
    """Podsumowanie raz na sekunde: pakiety/s, ramki/s i ostatnia ramka."""

    def __init__(self, label: str) -> None:
        self.label = label
        self._last_time = time.time()
        self._last_packets = 0
        self._last_frames = 0
        self._started = time.time()

    def tick(self, adapter, recorder) -> None:
        now = time.time()
        elapsed = now - self._last_time
        if elapsed < 1.0:
            return
        packets = getattr(adapter, "packets", 0)
        pkt_rate = (packets - self._last_packets) / elapsed
        frame_rate = (recorder.count - self._last_frames) / elapsed
        self._last_time = now
        self._last_packets = packets
        self._last_frames = recorder.count

        frame = recorder.last_frame
        if frame is None:
            print(f"[{self.label}] {pkt_rate:5.1f} pkt/s | czekam na dane...", flush=True)
            return
        speed = "-" if frame.speed_kmh is None else f"{frame.speed_kmh:6.1f}"
        temps = ""
        if frame.tyre_temp_c:
            temps = " opony " + "/".join(f"{t:.0f}" for t in frame.tyre_temp_c) + "C"
        print(
            f"[{self.label}] {pkt_rate:5.1f} pkt/s | {frame_rate:5.1f} ramek/s | "
            f"{speed} km/h | bieg {frame.gear} | okr. {frame.lap_number} | "
            f"sektor {frame.sector} | czas {frame.current_lap_ms}{temps}",
            flush=True,
        )


def _open_recorder(args, game: str) -> Recorder:
    return Recorder(args.out, game=game, echo=args.echo)


def run_f1(args) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((args.bind, args.port))
    sock.settimeout(0.2)
    print(f"[f1] nasluchuje na UDP {args.bind}:{args.port}", flush=True)

    adapter = F1UdpAdapter()
    recorder = _open_recorder(args, "f1_24")
    reporter = Reporter("f1")
    live = LiveDelta() if args.live_delta else None
    if live is not None:
        print("[f1] delta na zywo: wzorcem jest pierwsze okrazenie, potem "
              "kazde szybsze", flush=True)
    start = time.time()
    try:
        while not args.seconds or time.time() - start < args.seconds:
            try:
                data, addr = sock.recvfrom(65536)
            except socket.timeout:
                reporter.tick(adapter, recorder)
                continue
            for frame in adapter.feed(data, addr[0]):
                recorder.write(frame)
                if live is not None:
                    for message in live.feed(frame):
                        print(f"[delta] {message.text}", flush=True)
            reporter.tick(adapter, recorder)
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()
        recorder.close()
        print(
            f"[f1] pakietow: {adapter.packets}, odrzuconych: {adapter.dropped}, "
            f"ramek: {recorder.count}", flush=True)
        print(f"[f1] CSV:    {recorder.csv_path}", flush=True)
        print(f"[f1] JSONL:  {recorder.jsonl_path}", flush=True)


def run_gt7(args) -> None:
    layout = None
    if args.track:
        layout = TRACKS.get(args.track)
        if layout is None:
            print(f"[gt7] nie znam toru {args.track!r} — sektory zostana puste. "
                  f"Znane tory: {', '.join(TRACKS) or 'brak'}", flush=True)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if args.ps4_ip.endswith(".255"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind((args.bind, args.port))
    sock.settimeout(0.2)
    print(f"[gt7] nasluchuje na UDP {args.bind}:{args.port}, "
          f"heartbeat '{args.packet.upper()}' do {args.ps4_ip}:{GT7_SEND_PORT}, "
          f"co {args.heartbeat_ms} ms", flush=True)

    adapter = GT7Adapter(layout)
    recorder = _open_recorder(args, "gt7")
    reporter = Reporter("gt7")

    positions_file = None
    if args.dump_positions:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        positions_path = out_dir / f"gt7_positions_{stamp}.csv"
        positions_file = positions_path.open("w", encoding="utf-8")
        positions_file.write("t_ms,x,z,speed_kmh\n")
        print(f"[gt7] zapisuje polozenia do {positions_path}", flush=True)

    start = time.time()
    next_heartbeat = 0.0
    warned = False
    try:
        while not args.seconds or time.time() - start < args.seconds:
            now = time.time()
            if now >= next_heartbeat:
                try:
                    # Gra oczekuje wielkiej litery: 'A', 'B', 'C' (albo '~').
                    sock.sendto(args.packet.upper().encode("ascii"),
                                (args.ps4_ip, GT7_SEND_PORT))
                except OSError as exc:
                    print(f"[gt7] nie mozna wyslac heartbeatu: {exc}", flush=True)
                next_heartbeat = now + args.heartbeat_ms / 1000.0

            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                reporter.tick(adapter, recorder)
                if not warned and adapter.packets == 0 and time.time() - start > 5:
                    warned = True
                    print(
                        "[gt7] brak pakietow po 5 s. Sprawdz: IP konsoli, ten sam "
                        "router/Wi-Fi, gre na torze (nie w menu), zapora Windows "
                        f"dla UDP {args.port}.", flush=True)
                continue

            if args.ps4_ip.endswith(".255") or addr[0] == args.ps4_ip:
                pass
            else:
                continue    # pakiety z innych adresów ignorujemy

            for frame in adapter.feed(data, addr[0]):
                recorder.write(frame)
                if positions_file is not None:
                    positions_file.write(
                        f"{int(frame.received_at * 1000)},{frame.pos_x:.3f},"
                        f"{frame.pos_z:.3f},{frame.speed_kmh:.2f}\n")
                    positions_file.flush()
            reporter.tick(adapter, recorder)
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()
        recorder.close()
        if positions_file is not None:
            positions_file.close()
        print(
            f"[gt7] pakietow: {adapter.packets}, odrzuconych: {adapter.dropped}, "
            f"bledy odszyfrowania: {adapter.decode_errors}, "
            f"poprawiony koniec pakietu: {adapter.end_fixes}, "
            f"pakiet: {adapter.packet_format}, ramek: {recorder.count}", flush=True)
        print(f"[gt7] CSV:    {recorder.csv_path}", flush=True)
        print(f"[gt7] JSONL:  {recorder.jsonl_path}", flush=True)


def run_acc(args) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if args.bind == "0.0.0.0" and args.host.endswith(".255"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    # Port lokalny 0 = system wybierze wolny. ACC odpowiada na ten port.
    sock.bind((args.bind, args.local_port))
    sock.settimeout(0.5)
    local_port = sock.getsockname()[1]
    print(f"[acc] rejestracja u {args.host}:{args.port}, lokalny UDP port {local_port}",
          flush=True)

    adapter = AccAdapter()
    recorder = _open_recorder(args, "acc")
    reporter = Reporter("acc")
    start = time.time()
    last_register = 0.0
    try:
        while not args.seconds or time.time() - start < args.seconds:
            if not adapter.registered and time.time() - last_register > 3.0:
                packet = build_registration(args.name, args.password,
                                            protocol_version=args.protocol)
                sock.sendto(packet, (args.host, args.port))
                last_register = time.time()
                print(f"[acc] wyslano rejestracje (protokol {args.protocol})", flush=True)

            try:
                data, addr = sock.recvfrom(65536)
            except socket.timeout:
                reporter.tick(adapter, recorder)
                continue
            for frame in adapter.feed(data, addr[0]):
                recorder.write(frame)
            reporter.tick(adapter, recorder)
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()
        recorder.close()
        if adapter.track_name:
            print(f"[acc] tor: {adapter.track_name}", flush=True)
        print(
            f"[acc] pakietow: {adapter.packets}, odrzuconych: {adapter.dropped}, "
            f"ramek: {recorder.count}, zarejestrowany: {adapter.registered}", flush=True)
        print(f"[acc] CSV:    {recorder.csv_path}", flush=True)
        print(f"[acc] JSONL:  {recorder.jsonl_path}", flush=True)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Odbiornik telemetrii Sim Racing AI Team")
    p.add_argument("--game", choices=("f1", "acc", "gt7"), required=True)
    p.add_argument("--port", type=int, default=None,
                   help="port gry: 20777 (F1 24), 9000 (ACC), 33740 (GT7)")
    p.add_argument("--bind", default="0.0.0.0", help="adres lokalny do nasluchu")
    p.add_argument("--local-port", type=int, default=0,
                   help="(ACC) lokalny port UDP; 0 = wybierz automatycznie")
    p.add_argument("--host", default="127.0.0.1",
                   help="(ACC) IP komputera z gra")
    p.add_argument("--protocol", type=int, default=4,
                   help="(ACC) wersja protokolu rejestracji")
    p.add_argument("--password", default="", help="(ACC) connectionPassword z broadcasting.json")
    p.add_argument("--name", default="Sim Racing AI Team", help="(ACC) nazwa klienta")

    gt7 = p.add_argument_group("GT7")
    gt7.add_argument("--ps4-ip", default="255.255.255.255",
                     help="IP konsoli; domyslnie rozgloszenie (autowykrywanie)")
    gt7.add_argument("--packet", default="a", choices=("a", "b", "c", "~"),
                     help="typ pakietu: a (podstawowy) albo b (dodatkowe dane)")
    gt7.add_argument("--heartbeat-ms", type=int, default=1000,
                     help="co ile wysylac heartbeat (gra pada po ~1.6 s bez niego)")
    gt7.add_argument("--track", default=None,
                     help="nazwa toru z telemetry/sectors.py, zeby liczyc sektory")
    gt7.add_argument("--dump-positions", action="store_true",
                     help="zapisz X/Z kazdej próbki (do wyznaczenia linii sektorów)")

    p.add_argument("--out", default="data", help="katalog na CSV i JSONL")
    p.add_argument("--echo", action="store_true",
                   help="wypisuj kazda ramke (domyslnie tylko raz na sekunde)")
    p.add_argument("--live-delta", action="store_true",
                   help="(F1 24) delta na zywo co 50 m wzgledem najlepszego okrazenia")
    p.add_argument("--seconds", type=float, default=0,
                   help="zatrzymaj po N sekundach (0 = bez konca)")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.port is None:
        args.port = {"f1": 20777, "acc": 9000, "gt7": GT7_RECEIVE_PORT}[args.game]

    if args.game == "f1":
        run_f1(args)
    elif args.game == "gt7":
        run_gt7(args)
    else:
        run_acc(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
