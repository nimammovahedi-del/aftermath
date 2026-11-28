import json

from netfake import FakeNet
from pipeline import probe
from pipeline.fetch import Fetcher


def test_probe_follow_robots_and_save_flag(tmp_path):
    net = FakeNet({
        "https://a.example/robots.txt": (200, b"User-agent: *\nDisallow: /private\n", {}),
        "https://a.example/list.json": (200, json.dumps({"results": [{"u": "https://a.example/doc.txt"}]}).encode(),
                                        {"Content-Type": "application/json"}),
        "https://a.example/doc.txt": (200, b"hello", {"Content-Type": "text/plain"}),
        "https://a.example/page": (200, b"<html>theirs</html>", {"Content-Type": "text/html"}),
    })
    f = Fetcher(cache_dir=str(tmp_path / "c"), opener=net, sleep=lambda s: None, log=lambda *a: None)
    items = [{"name": "list", "url": "https://a.example/list.json"},
             {"name": "doc", "follow": {"from": "list", "path": "results.0.u"}},
             {"name": "missing", "follow": {"from": "list", "path": "results.5.u"}},
             {"name": "secret", "url": "https://a.example/private/x"},
             {"name": "page", "url": "https://a.example/page", "save": False}]
    probe.run(f, "t", items, str(tmp_path), log=lambda *a: None)
    s = json.load(open(tmp_path / "t" / "summary.json"))
    by = {i["name"]: i for i in s["items"]}
    assert (tmp_path / "t" / "doc.body").read_bytes() == b"hello"
    assert by["missing"]["error"] == "follow found no url"
    assert by["secret"]["robots"] == "disallowed" and "https://a.example/private/x" not in net.calls
    assert by["page"]["status"] == 200 and not (tmp_path / "t" / "page.body").exists()
    assert probe.dig({"a": [1, {"b": 2}]}, "a.1.b") == 2 and probe.dig({"a": []}, "a.0") is None
