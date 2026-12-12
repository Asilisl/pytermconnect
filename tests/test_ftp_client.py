from pytermconnect.core.connection.ftp_client import FTPClient, FTPEntry


class _FakeFTP:
    def __init__(self):
        self.connected = None
        self.logged_in = None
        self.passive = None
        self.storbinary_args = None
        self.retrbinary_args = None

    def connect(self, host, port, timeout):
        self.connected = (host, port, timeout)

    def login(self, username, password):
        self.logged_in = (username, password)

    def set_pasv(self, passive):
        self.passive = passive

    def pwd(self):
        return "/srv"

    def mlsd(self, path):
        assert path == "."
        return iter([
            (".", {"type": "dir"}),
            ("folder", {"type": "dir", "size": "0"}),
            ("file.txt", {"type": "file", "size": "12"}),
        ])

    def size(self, name):
        return {"file.txt": 12}.get(name)

    def storbinary(self, command, file_obj, callback, rest):
        self.storbinary_args = (command, file_obj.read(), callback, rest)

    def retrbinary(self, command, callback, rest):
        self.retrbinary_args = (command, rest)
        callback(b"tail")


def test_ftp_client_connects_and_lists(monkeypatch):
    fake = _FakeFTP()
    monkeypatch.setattr("pytermconnect.core.connection.ftp_client.ftplib.FTP", lambda: fake)
    client = FTPClient(
        "server.test",
        21,
        "alice",
        "secret",
        tls=False,
        passive=False,
    )

    client.connect()
    entries = client.list_directory()

    assert fake.connected == ("server.test", 21, 15)
    assert fake.logged_in == ("alice", "secret")
    assert fake.passive is False
    assert entries == [
        FTPEntry("folder", True, 0),
        FTPEntry("file.txt", False, 12),
    ]


def test_ftp_upload_resumes_from_remote_size(monkeypatch, tmp_path):
    fake = _FakeFTP()
    monkeypatch.setattr("pytermconnect.core.connection.ftp_client.ftplib.FTP", lambda: fake)
    client = FTPClient(
        "server.test",
        21,
        "alice",
        "secret",
        tls=False,
        passive=True,
    )
    client.connect()
    local = tmp_path / "upload.bin"
    local.write_bytes(b"abcdef")
    fake.size = lambda _name: 2

    client.upload(local, "remote.bin", resume=True)

    assert fake.storbinary_args[0] == "STOR remote.bin"
    assert fake.storbinary_args[1] == b"cdef"
    assert fake.storbinary_args[3] == 2


def test_ftp_download_resumes_from_local_size(monkeypatch, tmp_path):
    fake = _FakeFTP()
    monkeypatch.setattr("pytermconnect.core.connection.ftp_client.ftplib.FTP", lambda: fake)
    client = FTPClient(
        "server.test",
        21,
        "alice",
        "secret",
        tls=False,
        passive=True,
    )
    client.connect()
    local = tmp_path / "download.bin"
    local.write_bytes(b"head")
    fake.size = lambda _name: 8

    client.download(
        "remote.bin",
        local,
        resume=True,
    )

    assert fake.retrbinary_args == ("RETR remote.bin", 4)
    assert local.read_bytes() == b"headtail"
