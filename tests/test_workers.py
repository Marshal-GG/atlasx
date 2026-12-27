"""Reading files with several processes: the same comes out as with one."""

import subprocess
import sys
from pathlib import Path

import pytest

from atlasx import atlas, workers

FILES = {
    "shop/app.py": "import json\n\n\ndef refund(order): return json.dumps(order)\n",
    "src/shop.js": "export function post(order) { return order.total; }\n",
    "lib/shop.dart": "class Ledger { int total = 1; }\n",
    "lib/broken.dart": "class Ledger {\n",
    "src/half.js": 'export const names = { "\\ud800": 1, total: 2 };\n',
    "main.go": "package main\n\nfunc main() { println(1) }\n",
    "docs/guide.md": "Call `refund()` of `shop/app.py`.\n",
    "docs/größe.md": "`Ledger.total`\n",
}


@pytest.fixture
def started(monkeypatch):
    """The processes that were started, with any repository large enough for two."""
    processes = []
    start = workers._start

    def noted():
        processes.append(start())
        return processes[-1]

    monkeypatch.setattr(workers, "_start", noted)
    monkeypatch.setattr(workers, "_processes", lambda size: 2)
    monkeypatch.setattr(workers, "_PIECE", 300)
    return processes


def write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def never(root, section, name):
    raise AssertionError(f"{name} was read by this process")


def test_the_index_is_the_same_with_one_process_and_with_two(tmp_path, monkeypatch, started):
    write(tmp_path, FILES)
    two = atlas.refresh(tmp_path, atlas.Settings(), write=False)
    # One may have read all before the other would start.
    assert started
    started.clear()
    monkeypatch.setattr(workers, "_processes", lambda size: 1)
    one = atlas.refresh(tmp_path, atlas.Settings(), write=False)
    assert not started
    assert atlas.render(two.index) == atlas.render(one.index)
    assert two.read == one.read
    assert len(one.read) == len(FILES)


def test_a_small_repository_starts_no_process(tmp_path, monkeypatch):
    monkeypatch.setattr(workers, "_start", lambda: pytest.fail("a process was started"))
    monkeypatch.setattr(workers, "FOR_EACH", 300)
    write(tmp_path, {"a.py": "#" * 599})
    assert len(atlas.refresh(tmp_path, atlas.Settings(), write=False).read) == 1


def test_each_entry_comes_back_in_its_place(tmp_path, started):
    write(tmp_path, {f"{n}.py": f"def f{n}(): {'1; ' * (n * 7 % 40 + 1)}\n" for n in range(120)})
    wanted = [("python", f"{n}.py") for n in range(120)]
    found = workers.read_all(tmp_path, wanted, never)
    assert [entry["defines"][0][0] for entry in found] == [f"f{n}" for n in range(120)]
    assert None not in [process.poll() for process in started]


def test_a_file_that_is_gone_is_left_out_by_all(tmp_path, started):
    write(tmp_path, FILES)
    asked = []

    def read(root, section, name):
        asked.append(name)
        return atlas.read_one(root, section, name)

    wanted = [("python", "gone.py"), ("python", "shop/app.py")]
    found = workers.read_all(tmp_path, wanted, read)
    assert [entry is None for entry in found] == [True, False]
    assert asked == ["gone.py"]


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("ends", ["at once", "in the middle", "never starts"])
def test_what_another_process_does_not_give_is_read_here(tmp_path, monkeypatch, ends):
    def start():
        if ends == "never starts":
            raise OSError("no more processes")
        code = "" if ends == "at once" else "import sys; sys.stdin.buffer.read(9); print('x')"
        return subprocess.Popen(
            [sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )

    monkeypatch.setattr(workers, "_start", start)
    monkeypatch.setattr(workers, "_processes", lambda size: 2)
    write(tmp_path, FILES)
    done = atlas.refresh(tmp_path, atlas.Settings(), write=False)
    assert len(done.read) == len(FILES)


def test_no_process_is_waited_for_when_the_work_is_broken_off(tmp_path, monkeypatch, started):
    monkeypatch.setattr(workers, "_START", "import time; time.sleep(5)")
    waits = workers._wait_for

    def broken_off(threads):
        monkeypatch.setattr(workers, "_wait_for", waits)
        raise KeyboardInterrupt

    monkeypatch.setattr(workers, "_wait_for", broken_off)
    write(tmp_path, FILES)
    with pytest.raises(KeyboardInterrupt):
        atlas.refresh(tmp_path, atlas.Settings(), write=False)
    assert 0 not in [process.poll() for process in started]


def test_what_goes_wrong_in_a_reader_is_not_hidden(tmp_path, monkeypatch):
    def read(root, section, name):
        raise ZeroDivisionError

    with pytest.raises(ZeroDivisionError):
        workers.read_all(tmp_path, [("python", "a.py")], read)


def test_a_file_nested_too_deeply_for_one_is_so_for_all(tmp_path, started, monkeypatch):
    # Code in a text in code in a text, and so on.
    depths = range(200, 500)
    write(tmp_path, {f"{n}.dart": f"""var a = {"'${" * n}1{"}'" * n};\n""" for n in depths})
    wanted = [("dart", f"{n}.dart") for n in depths]
    others = workers.read_all(tmp_path, wanted, never)
    monkeypatch.setattr(workers, "_processes", lambda size: 1)

    def deeper(calls: int):
        return deeper(calls - 1) if calls else workers.read_all(tmp_path, wanted, atlas.read_one)

    assert deeper(0) == others
    assert deeper(200) == others
    assert {"error" in entry for entry in others} == {True, False}


def test_a_module_of_the_repository_is_not_taken_for_python_s_own(tmp_path, started, monkeypatch):
    write(tmp_path, {"json.py": "raise SystemExit\n", "pickle.py": "raise SystemExit\n"})
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    found = workers.read_all(tmp_path, [("python", "json.py"), ("python", "pickle.py")], never)
    assert [entry["defines"] for entry in found] == [[], []]


@pytest.mark.parametrize(
    ("size", "cores", "count"),
    [
        (0, 8, 0),
        (1_999_999, 8, 1),
        (2_000_000, 8, 2),
        (5_500_000, 8, 5),
        (10**9, 8, 8),
        (10**9, 64, 16),
    ],
)
def test_a_small_repository_is_read_by_one_process(monkeypatch, size, cores, count):
    monkeypatch.setattr(workers.os, "sched_getaffinity", lambda of: range(cores), raising=False)
    assert workers._processes(size) == count
    monkeypatch.setattr(workers.sys, "frozen", True, raising=False)
    assert workers._processes(10**9) == 1
