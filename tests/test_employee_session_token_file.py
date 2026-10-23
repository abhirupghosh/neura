from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="requires POSIX named pipes")
def test_token_file_fifo_without_writer_is_rejected_promptly(tmp_path: Path) -> None:
    token_file = tmp_path / "api-token"
    os.mkfifo(token_file, 0o600)
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from pathlib import Path\n"
                "import sys\n"
                "from neura.sessions import client\n"
                "client.TOKEN_FILE = Path(sys.argv[1])\n"
                "try:\n"
                "    client._token_file_value()\n"
                "except client.SessionClientError as error:\n"
                "    print(error.code)\n",
                str(token_file),
            ],
            cwd=tmp_path,
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        assert result.stdout.strip() == "insecure_token_file"
    finally:
        token_file.unlink()
