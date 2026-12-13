from pytermconnect.core.localshell import conpty


def test_local_shell_resize_uses_rows_then_columns(monkeypatch):
    class FakePty:
        def __init__(self):
            self.size = None

        def isalive(self):
            return False

        def read(self, _size):
            return ""

        def setwinsize(self, rows, cols):
            self.size = (rows, cols)

        def terminate(self, force=False):
            pass

    fake = FakePty()

    class FakePtyProcess:
        @staticmethod
        def spawn(_shell):
            return fake

    monkeypatch.setattr(conpty, "PtyProcess", FakePtyProcess)
    process = conpty.LocalShellProcess("powershell.exe")

    process.resize(40, 120)

    assert fake.size == (40, 120)
