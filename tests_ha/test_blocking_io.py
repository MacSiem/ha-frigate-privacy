"""No blocking file, network or sleep call runs directly inside an async function."""

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "custom_components" / "ha_frigate_privacy"
BLOCKING_METHODS = {
    "open", "glob", "rglob", "listdir", "scandir", "walk", "isfile", "isdir", "islink", "realpath", "stat",
    "makedirs", "mkdir", "remove", "unlink", "rmtree", "copy", "copyfile", "read_bytes", "read_text",
    "write_text", "write_bytes", "exists", "is_file", "is_dir", "urlopen", "getaddrinfo", "gethostbyname",
    "create_connection", "check_output", "check_call", "Popen", "sleep",
}
BLOCKING_ROOTS = {"requests", "urllib", "urllib3", "socket", "subprocess", "httpx"}


def _blocking_calls(path: Path) -> list[str]:
    found = []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for func in ast.walk(tree):
        if not isinstance(func, ast.AsyncFunctionDef):
            continue
        for node in ast.walk(func):
            if not isinstance(node, ast.Call):
                continue
            target = node.func
            name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
            root = target
            while isinstance(root, ast.Attribute):
                root = root.value
            root_name = getattr(root, "id", "")
            is_asyncio_sleep = name == "sleep" and root_name == "asyncio"
            is_os_replace = name == "replace" and root_name == "os"
            if (name in BLOCKING_METHODS and not is_asyncio_sleep) or is_os_replace or root_name in BLOCKING_ROOTS:
                found.append(f"{path.name}:{node.lineno} {name}")
    return found


def test_no_blocking_call_runs_directly_inside_an_async_function():
    blocking = []
    for path in sorted(PACKAGE.glob("*.py")):
        blocking += _blocking_calls(path)
    assert blocking == []


def test_detector_flags_a_blocking_call(tmp_path):
    sample = tmp_path / "sample.py"
    sample.write_text("async def f():\n    open('x').read()\n    import time\n    time.sleep(1)\n")
    assert sorted(item.split(" ")[1] for item in _blocking_calls(sample)) == ["open", "sleep"]
