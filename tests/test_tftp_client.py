from pytermconnect.core.connection.tftp_client import TFTPClient


class _FakeSocket:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def settimeout(self, timeout):
        self.timeout = timeout

    def sendto(self, packet, address):
        self.sent.append((packet, address))

    def recvfrom(self, _size):
        return next(self.responses)


def test_tftp_download_writes_data(monkeypatch, tmp_path):
    server = ("server.test", 69)
    response = (b"\x00\x03\x00\x01hello", server)
    fake = _FakeSocket([response])
    monkeypatch.setattr(
        "pytermconnect.core.connection.tftp_client.socket.socket",
        lambda *_args: fake,
    )
    target = tmp_path / "download.bin"

    TFTPClient("server.test", 69).download("remote.bin", target)

    assert target.read_bytes() == b"hello"
    assert fake.sent[-1][0] == b"\x00\x04\x00\x01"


def test_tftp_upload_sends_data_and_ack(monkeypatch, tmp_path):
    server = ("server.test", 69)
    responses = [
        (b"\x00\x04\x00\x00", server),
        (b"\x00\x04\x00\x01", server),
    ]
    fake = _FakeSocket(responses)
    monkeypatch.setattr(
        "pytermconnect.core.connection.tftp_client.socket.socket",
        lambda *_args: fake,
    )
    source = tmp_path / "upload.bin"
    source.write_bytes(b"hello")

    TFTPClient("server.test", 69).upload(source, "remote.bin")

    assert fake.sent[1][0] == b"\x00\x03\x00\x01hello"
