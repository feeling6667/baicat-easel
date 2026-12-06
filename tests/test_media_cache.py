"""产物图片的缓存语义：重新生成后必须能拿到新图。

背景（2026-10-30 用户报障）：同一页重画后，对话里内联的图和内容库里的缩略图都还是老图。
原因有两个，任一都会让用户看到旧图：
1. /api/media 只对 HTML 设了 no-cache，图片完全没设 Cache-Control → 浏览器按启发式
   新鲜期直接用本地副本，根本不回源；
2. 前端 <img src> 用固定路径，文件变了 URL 没变 → 即使回源也会命中同一条缓存。

这里锁住服务端那一半：每次回源校验 + 内容变了就返回新字节 + 没变回 304 不重传。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "web"))

import app as web  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "OUTPUTS_DIR", tmp_path)
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "page_1.png").write_bytes(b"AAAA")
    with TestClient(web.app, base_url="http://127.0.0.1:7860") as c:
        yield c, tmp_path / "demo" / "page_1.png"


def test_media_is_revalidated_not_heuristically_cached(client):
    c, _ = client
    res = c.get("/api/media/demo/page_1.png")
    assert res.status_code == 200
    assert "no-cache" in res.headers["cache-control"]
    assert res.headers.get("etag")


def test_unchanged_media_returns_304_without_body(client):
    c, _ = client
    etag = c.get("/api/media/demo/page_1.png").headers["etag"]
    res = c.get("/api/media/demo/page_1.png", headers={"If-None-Match": etag})
    assert res.status_code == 304
    assert res.content == b""


def test_regenerated_media_returns_new_bytes(client):
    """核心回归：同一个 URL，文件重写后必须给新内容，而不是 304。"""
    c, path = client
    etag = c.get("/api/media/demo/page_1.png").headers["etag"]
    path.write_bytes(b"BBBBBBBB")          # 模拟重画这一页
    res = c.get("/api/media/demo/page_1.png", headers={"If-None-Match": etag})
    assert res.status_code == 200
    assert res.content == b"BBBBBBBB"
    assert res.headers["etag"] != etag
