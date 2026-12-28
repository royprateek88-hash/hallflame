"""Entry script for the hallflame.exe build."""

import sys


def selftest(path: str) -> None:
    """hallflame.exe --selftest out.txt: check the parts that can break only in a packaged build (COM
    interfaces generated at run time, bundled data). Reads only: changes, opens and presses nothing."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    from hallflame.agent.core import _init_com
    from hallflame.executor import startapps, system
    from hallflame.perception import screen, uia

    def shot():
        s = screen.capture(uia.capture().hwnd)
        return f"{len(s.jpeg)} bytes" if s else "no window"

    checks = {
        "volume": lambda: system.BY_NAME["volume_get"]["fn"](),
        "brightness": lambda: system.BY_NAME["brightness_get"]["fn"](),
        "start menu apps": lambda: f"{len(startapps.all_apps(30))} apps",
        "screen reading": lambda: f"{len(uia.capture().elements)} elements",
        "screenshot": shot,
    }
    # the same single worker thread the agent uses
    with ThreadPoolExecutor(1, initializer=_init_com) as pool, open(path, "w", encoding="utf-8") as out:
        for name, check in checks.items():
            start = time.perf_counter()
            try:
                result = pool.submit(check).result(30)
            except Exception as exc:  # noqa: BLE001 - report every check
                result = f"FAILED {type(exc).__name__}: {exc}"
            out.write(f"{name}: {result} ({(time.perf_counter() - start) * 1000:.0f} ms)\n")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--cursor-guard":  # (first: it needs none of the big imports)
        from hallflame.executor.syscursor import guard

        guard(int(sys.argv[2]))
    elif len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        selftest(sys.argv[2])
    else:
        from hallflame.__main__ import main

        main()
