import argparse
import json
import socket
import struct
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

UDP_PORT = 9999
MAX_HEADER = 65536
CHUNK = 65536
MAX_FILE = 1024 ** 3
HELP = "/list | /chat <tên hoặc số> | /send <đường dẫn> | /leave | /status <online|away> | /help | /quit"


def read_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise EOFError("Kết nối đã đóng")
        data.extend(chunk)
    return bytes(data)


def send_frame(sock, frame):
    data = json.dumps(frame, ensure_ascii=False).encode("utf-8")
    if len(data) > MAX_HEADER:
        raise ValueError("Thông điệp quá dài")
    sock.sendall(struct.pack("!I", len(data)) + data)


def read_frame(sock):
    size = struct.unpack("!I", read_exact(sock, 4))[0]
    if not 0 < size <= MAX_HEADER:
        raise ValueError("Độ dài thông điệp không hợp lệ")
    frame = json.loads(read_exact(sock, size))
    if not isinstance(frame, dict):
        raise ValueError("Thông điệp không hợp lệ")
    return frame


@dataclass
class Peer:
    name: str
    ip: str
    port: int
    status: str
    last_seen: float


@dataclass(eq=False)
class Chat:
    sock: socket.socket
    name: str
    outgoing: bool
    lock: threading.Lock = field(default_factory=threading.Lock)

    def send(self, frame):
        with self.lock:
            send_frame(self.sock, frame)


def disconnect(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


class App:
    def __init__(self, args):
        self.args = args
        self.id = uuid.uuid4().hex
        self.status = "online"
        self.peers = {}
        self.chats = {}
        self.pending = {}
        self.current = None
        self.lock = threading.Lock()
        self.output = threading.Lock()
        self.stop = threading.Event()

    def say(self, text):
        with self.output:
            print(text, flush=True)

    def start_thread(self, target, *args):
        threading.Thread(target=target, args=args, daemon=True).start()

    def presence(self, sender):
        while not self.stop.is_set():
            with self.lock:
                data = dict(id=self.id, name=self.args.name, port=self.port, status=self.status)
            try:
                destination = ("127.0.0.1", self.args.local_peer_port) if self.args.local_peer_port else (self.args.broadcast, self.args.udp_port)
                sender.sendto(json.dumps(data).encode(), destination)
            except OSError as error:
                if not self.stop.is_set():
                    self.say(f"Lỗi phát UDP: {error}")
            self.stop.wait(3)

    def discover(self, listener):
        while not self.stop.is_set():
            try:
                data, (ip, _) = listener.recvfrom(2048)
                payload = json.loads(data)
                peer_id, name, port, status = (
                    payload["id"], payload["name"], payload["port"], payload["status"]
                )
                if (isinstance(peer_id, str) and len(peer_id) == 32 and peer_id != self.id
                        and isinstance(name, str) and 0 < len(name) <= 40 and name.isprintable()
                        and type(port) is int and 0 < port <= 65535 and status in ("online", "away")):
                    with self.lock:
                        new = peer_id not in self.peers
                        self.peers[peer_id] = Peer(name, ip, port, status, time.monotonic())
                    if new:
                        self.say(f"[UDP] {name} vừa xuất hiện ({ip}:{port})")
            except (socket.timeout, ValueError, TypeError, KeyError):
                pass
            except OSError:
                return

            with self.lock:
                now = time.monotonic()
                expired = [
                    self.peers.pop(peer_id) for peer_id, peer in list(self.peers.items())
                    if now - peer.last_seen >= 10
                ]
            for peer in expired:
                self.say(f"[UDP] {peer.name} đã offline")

    def accept(self, listener):
        while not self.stop.is_set():
            try:
                sock, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.start_thread(self.handle, sock)

    def handle(self, sock):
        try:
            with sock:
                sock.settimeout(10)
                hello = read_frame(sock)
                name = hello["name"]
                if not isinstance(name, str) or not 0 < len(name) <= 40 or not name.isprintable():
                    raise ValueError("Tên người gửi không hợp lệ")
                if hello["type"] == "file":
                    self.receive_file(sock, hello)
                elif hello["type"] == "chat":
                    peer_id = hello["id"]
                    if not isinstance(peer_id, str) or len(peer_id) != 32 or peer_id == self.id:
                        raise ValueError("Mã người gửi không hợp lệ")
                    sock.settimeout(None)
                    self.receive_chat(peer_id, Chat(sock, name, False))
                else:
                    raise ValueError("Loại kết nối không hợp lệ")
        except (OSError, EOFError, ValueError, KeyError) as error:
            if not self.stop.is_set():
                self.say(f"[TCP] {error}")

    def register(self, peer_id, chat):
        with self.lock:
            previous = self.chats.get(peer_id)
            if previous:
                preferred = self.id < peer_id
                if previous.outgoing == preferred or chat.outgoing != preferred:
                    return False
            if self.stop.is_set():
                return False
            self.chats[peer_id] = chat
        if previous:
            disconnect(previous.sock)
        return True

    def receive_chat(self, peer_id, chat):
        if not chat.outgoing and not self.register(peer_id, chat):
            return
        try:
            while not self.stop.is_set():
                frame = read_frame(chat.sock)
                if frame.get("type") == "bye":
                    break
                message = frame.get("text")
                if frame.get("type") != "msg" or not isinstance(message, str) or not message.isprintable():
                    raise ValueError("Tin nhắn không hợp lệ")
                with self.lock:
                    active = self.current == peer_id
                    if not active:
                        unread = self.pending.setdefault(peer_id, [])
                        unread.append(message)
                        count = len(unread)
                self.say(f"[{chat.name}] {message}" if active else f"Tin từ {chat.name} ({count} chưa đọc)")
        except (OSError, EOFError, ValueError):
            pass
        finally:
            with self.lock:
                removed = self.chats.get(peer_id) is chat
                if removed:
                    del self.chats[peer_id]
                    if self.current == peer_id:
                        self.current = None
            disconnect(chat.sock)
            if removed and not self.stop.is_set():
                self.say(f"[TCP] Đã đóng chat với {chat.name}")

    def list_peers(self):
        with self.lock:
            return sorted(self.peers.items(), key=lambda entry: (entry[1].name.casefold(), entry[0]))

    def select(self, selector):
        peers = self.list_peers()
        if selector.isdecimal() and 0 < int(selector) <= len(peers):
            peer_id, peer = peers[int(selector) - 1]
        else:
            matches = [entry for entry in peers if entry[1].name.casefold() == selector.casefold()]
            if len(matches) != 1:
                self.say("Hãy dùng /list rồi chọn số của một người đang online.")
                return
            peer_id, peer = matches[0]

        with self.lock:
            chat = self.chats.get(peer_id)
        if chat is None:
            sock = socket.create_connection((peer.ip, peer.port), timeout=5)
            try:
                send_frame(sock, dict(type="chat", id=self.id, name=self.args.name))
                sock.settimeout(None)
            except (OSError, ValueError):
                sock.close()
                raise
            chat = Chat(sock, peer.name, True)
            if self.register(peer_id, chat):
                self.start_thread(self.receive_chat, peer_id, chat)
            else:
                sock.close()

        with self.lock:
            if peer_id not in self.chats:
                self.say("Kết nối vừa đóng. Hãy thử /chat lại.")
                return
            self.current = peer_id
            unread = self.pending.pop(peer_id, [])
        self.say(f"Đang chat với {peer.name}")
        for message in unread:
            self.say(f"[{peer.name}] {message}")

    def leave(self):
        with self.lock:
            chat = self.chats.get(self.current)
            self.current = None
        if chat:
            try:
                chat.send(dict(type="bye"))
            finally:
                disconnect(chat.sock)

    def file_progress(self, label, done, size, previous):
        percent = 100 * done // size if size else 100
        if percent == 100 or percent // 10 != previous // 10:
            self.say(f"{label}: {percent}%")
        return percent

    def send_file(self, path, peer):
        try:
            with path.open("rb") as source:
                size = path.stat().st_size
                if size > MAX_FILE:
                    raise ValueError("Tệp vượt giới hạn 1 GiB")
                with socket.create_connection((peer.ip, peer.port), timeout=10) as sock:
                    send_frame(sock, dict(type="file", name=self.args.name, filename=path.name, size=size))
                    done, percent = 0, -10
                    while done < size:
                        chunk = source.read(min(CHUNK, size - done))
                        if not chunk:
                            raise EOFError("Tệp đã thay đổi trong lúc gửi")
                        sock.sendall(chunk)
                        done += len(chunk)
                        percent = self.file_progress(f"Gửi {path.name}", done, size, percent)
                    if size == 0:
                        self.file_progress(f"Gửi {path.name}", 0, 0, -10)
                    if read_frame(sock).get("type") != "saved":
                        raise ValueError("Bên nhận chưa xác nhận lưu tệp")
            self.say(f"Đã gửi xong {path.name} cho {peer.name}")
        except (OSError, EOFError, ValueError) as error:
            self.say(f"Gửi tệp thất bại: {error}")

    def receive_file(self, sock, frame):
        filename, size = frame["filename"], frame["size"]
        if (not isinstance(filename, str) or filename in ("", ".", "..")
                or any(char in filename for char in '/\\:*?"<>|')
                or not filename.isprintable() or type(size) is not int or not 0 <= size <= MAX_FILE):
            raise ValueError("Tên hoặc kích thước tệp không hợp lệ")

        directory = self.args.downloads
        directory.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as target:
                temporary = Path(target.name)
                done, percent = 0, -10
                while done < size:
                    chunk = read_exact(sock, min(CHUNK, size - done))
                    target.write(chunk)
                    done += len(chunk)
                    percent = self.file_progress(f"Nhận {filename}", done, size, percent)
                if size == 0:
                    self.file_progress(f"Nhận {filename}", 0, 0, -10)
            with self.lock:
                safe_name = Path(filename)
                path = directory / safe_name
                index = 1
                while path.exists():
                    path = directory / f"{safe_name.stem}-{index}{safe_name.suffix}"
                    index += 1
                temporary.rename(path)
            self.say(f"Đã lưu {path}")
            send_frame(sock, dict(type="saved"))
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def command(self, text):
        command, _, argument = text.partition(" ")
        argument = argument.strip()
        if command == "/list" and not argument:
            peers = self.list_peers()
            for index, (_, peer) in enumerate(peers, 1):
                self.say(f"{index}. {peer.name} | {peer.ip}:{peer.port} | {peer.status}")
            if not peers:
                self.say("Chưa thấy ai trong LAN.")
        elif command == "/chat" and argument:
            self.select(argument)
        elif command == "/leave" and not argument:
            self.leave()
        elif command == "/status" and argument in ("online", "away"):
            with self.lock:
                self.status = argument
            self.say(f"Trạng thái: {argument}")
        elif command == "/send" and argument:
            with self.lock:
                peer = self.peers.get(self.current)
            if peer is None:
                self.say("Chọn một người đang online bằng /chat trước.")
            else:
                self.start_thread(self.send_file, Path(argument.strip('"')), peer)
        elif text and not text.startswith("/"):
            with self.lock:
                chat = self.chats.get(self.current)
            if chat is None:
                self.say("Dùng /chat để chọn người nhắn trước.")
            else:
                chat.send(dict(type="msg", text=text.expandtabs()))
        else:
            self.say(HELP)

    def run(self, prompt):
        with (
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
        ):
            tcp.bind(("", self.args.port))
            tcp.listen()
            tcp.settimeout(0.5)
            self.port = tcp.getsockname()[1]
            udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            udp.bind(("", self.args.udp_port))
            udp.settimeout(0.5)
            sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

            self.start_thread(self.accept, tcp)
            self.start_thread(self.discover, udp)
            self.start_thread(self.presence, sender)

            try:
                self.say(f"{self.args.name} | TCP {self.port} | UDP {self.args.udp_port}")
                self.say(HELP)
                while True:
                    text = prompt("> ").strip()
                    if text == "/quit":
                        return
                    if text:
                        try:
                            self.command(text)
                        except (OSError, ValueError) as error:
                            self.say(f"Lỗi: {error}")
            except (KeyboardInterrupt, EOFError):
                pass
            finally:
                self.stop.set()
                with self.lock:
                    chats = list(self.chats.values())
                for chat in chats:
                    disconnect(chat.sock)


def main():
    parser = argparse.ArgumentParser(description="LAN Chat & File Sharing")
    parser.add_argument("--name", required=True)
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--udp-port", type=int, default=UDP_PORT)
    parser.add_argument("--broadcast", default="255.255.255.255")
    parser.add_argument("--local-peer-port", type=int, help="Cổng UDP của phiên còn lại khi thử trên một máy")
    parser.add_argument("--downloads", type=Path, default=Path("downloads"))
    args = parser.parse_args()
    if not 0 < len(args.name) <= 40 or not args.name.isprintable():
        parser.error("Tên phải có từ 1 đến 40 ký tự hiển thị.")
    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.patch_stdout import patch_stdout
    except ImportError:
        parser.exit(1, "Chạy python -m pip install -r requirements.txt trước.\n")

    try:
        session = PromptSession()
        with patch_stdout():
            App(args).run(session.prompt)
    except OSError as error:
        parser.exit(1, f"Lỗi mạng: {error}\n")


if __name__ == "__main__":
    main()


