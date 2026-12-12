"""Контрольный пример ошибки в предложенном локальной моделью исправлении T18."""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "results" / "recorded"


def local_first(x, out=None):
    out = out if out is None else out
    out.append(x)
    return out


def local_repeat(x, out=None):
    out = out if out is not None else []
    out.append(x)
    return out


def cloud_proposal(x, out=None):
    if out is None:
        out = []
    out.append(x)
    return out


def verify():
    results = []
    for name, function, expected_error in [
        ("T18/local/1", local_first, "AttributeError"),
        ("T18/local/2,3", local_repeat, None),
        ("T18/cloud/1,2,3", cloud_proposal, None),
    ]:
        error, returned = None, None
        try:
            returned = [function(1), function(2)]
        except AttributeError as exception:
            error = type(exception).__name__
        assert error == expected_error
        if error is None:
            assert returned == [[1], [2]]
        results.append({"case": name, "returned": returned, "error": error,
                        "expected_fixed_results": [[1], [2]]})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "code_check.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Три реализации проверены на двух последовательных вызовах.")


if __name__ == "__main__":
    verify()
