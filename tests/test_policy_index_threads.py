"""The web UI builds the index in the main thread and searches it from ticket threads."""

import threading

from northwind_agent.policy.index import PolicyIndex


def test_search_works_from_worker_threads() -> None:
    index = PolicyIndex([])
    results: list[object] = []
    errors: list[BaseException] = []

    def work() -> None:
        try:
            results.append(index.search("platform access"))
        except Exception as exc:  # the failure under test is any exception at all
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert len(results) == 4
