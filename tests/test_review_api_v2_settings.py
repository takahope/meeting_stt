"""審閱 API v2 — Ticket 28：設定 API 與測試連線端點測試。

模式：
- create_app(..., config_path=tmp_toml, secrets_path=tmp_secrets) 注入路徑，不碰使用者家目錄。
- POST /api/v1/settings/llm/test 用本機假的 OpenAI 相容 HTTP server（http.server + thread）。
"""

from __future__ import annotations

import json
import os
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest


# ── Helpers ──────────────────────────────────────────────────────────────────


def _make_client(tmp_path: Path, config_toml: str = "", *, extra_secrets: str = ""):
    """建立隔離的 TestClient。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()

    cfg = tmp_path / "config.toml"
    cfg.write_text(config_toml, encoding="utf-8")

    sec = tmp_path / "secrets.toml"
    if extra_secrets:
        sec.write_text(extra_secrets, encoding="utf-8")

    app = create_app(
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=sec,
        job_executor=lambda f: f(),
    )
    return TestClient(app), cfg, sec


# ── GET /api/v1/settings/llm ─────────────────────────────────────────────────


def test_get_settings_llm_empty_config(tmp_path: Path) -> None:
    """空設定檔回傳合理預設值與 presets 清單。"""
    client, _, _ = _make_client(tmp_path)
    resp = client.get("/api/v1/settings/llm")
    assert resp.status_code == 200
    data = resp.json()

    # 必要欄位存在
    assert "privacy" in data
    assert "llm" in data
    assert "correction_llm" in data
    assert "summary_llm" in data
    assert "providers" in data
    assert "config_path" in data
    assert "presets" in data

    # 空設定時 providers 為空列表
    assert data["providers"] == []

    # 預設 presets 四個（lmstudio / vllm / litellm / ollama）
    preset_ids = {p["id"] for p in data["presets"]}
    assert {"lmstudio", "vllm", "litellm", "ollama"} == preset_ids

    # presets 包含 label 與 base_url
    for p in data["presets"]:
        assert "label" in p
        assert "base_url" in p


def test_get_settings_llm_with_provider(tmp_path: Path) -> None:
    """設定檔含 Provider 時，回傳正確的 locality 與 api_key_set/api_key_masked。"""
    config_toml = """\
privacy = "allow-cloud"
llm = "profile:lmstudio"

[providers.lmstudio]
kind = "openai-compat"
base_url = "http://localhost:1234/v1"
model = "qwen3-14b"
"""
    secrets_toml = """\
[providers.lmstudio]
api_key = "sk-test-1234567890"
"""
    client, _, _ = _make_client(tmp_path, config_toml, extra_secrets=secrets_toml)
    resp = client.get("/api/v1/settings/llm")
    assert resp.status_code == 200
    data = resp.json()

    assert data["privacy"] == "allow-cloud"
    assert data["llm"] == "profile:lmstudio"

    provs = {p["name"]: p for p in data["providers"]}
    assert "lmstudio" in provs
    p = provs["lmstudio"]

    assert p["kind"] == "openai-compat"
    assert p["base_url"] == "http://localhost:1234/v1"
    assert p["model"] == "qwen3-14b"
    assert p["locality"] is None  # 未覆寫
    assert p["effective_locality"] == "local"  # localhost → local
    assert p["api_key_set"] is True
    assert p["api_key_masked"] is not None
    # 明文金鑰不得出現
    assert "sk-test-1234567890" not in json.dumps(data)
    # 遮罩格式
    assert "sk-te" in p["api_key_masked"]


def test_get_settings_llm_cloud_provider_locality(tmp_path: Path) -> None:
    """雲端 base_url 的 Provider locality 為 cloud。"""
    config_toml = """\
[providers.openai]
kind = "openai-compat"
base_url = "https://api.openai.com/v1"
"""
    client, _, _ = _make_client(tmp_path, config_toml)
    resp = client.get("/api/v1/settings/llm")
    data = resp.json()
    provs = {p["name"]: p for p in data["providers"]}
    assert provs["openai"]["locality"] is None
    assert provs["openai"]["effective_locality"] == "cloud"
    assert provs["openai"]["api_key_set"] is False
    assert provs["openai"]["api_key_masked"] is None


def test_get_settings_llm_locality_override(tmp_path: Path) -> None:
    """locality 覆寫欄位應優先於 base_url 判定。"""
    config_toml = """\
[providers.custom]
kind = "openai-compat"
base_url = "https://my-remote.server.com/v1"
locality = "local"
"""
    client, _, _ = _make_client(tmp_path, config_toml)
    resp = client.get("/api/v1/settings/llm")
    data = resp.json()
    provs = {p["name"]: p for p in data["providers"]}
    assert provs["custom"]["locality"] == "local"
    assert provs["custom"]["effective_locality"] == "local"


def test_get_settings_llm_api_key_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """api_key_env 環境變數存在時，api_key_set=True 且 api_key_masked 有值。"""
    config_toml = """\
[providers.lmstudio]
kind = "openai-compat"
base_url = "http://localhost:1234/v1"
api_key_env = "MY_LMSTUDIO_KEY"
"""
    monkeypatch.setenv("MY_LMSTUDIO_KEY", "env-key-abcdefg")
    client, _, _ = _make_client(tmp_path, config_toml)
    resp = client.get("/api/v1/settings/llm")
    data = resp.json()
    p = {p["name"]: p for p in data["providers"]}["lmstudio"]
    assert p["api_key_set"] is True
    assert p["api_key_masked"] is not None
    assert "env-key-abcdefg" not in json.dumps(data)


# ── PUT /api/v1/settings/llm ─────────────────────────────────────────────────


def test_put_settings_llm_writes_config(tmp_path: Path) -> None:
    """PUT 成功後設定檔應被原子寫入，且 GET 回傳更新後的值。"""
    client, cfg_path, _ = _make_client(tmp_path)

    body = {
        "privacy": "allow-cloud",
        "llm": None,
        "correction_llm": None,
        "summary_llm": None,
        "providers": [
            {
                "name": "lmstudio",
                "kind": "openai-compat",
                "base_url": "http://localhost:1234/v1",
                "model": "qwen3-8b",
            }
        ],
    }
    resp = client.put("/api/v1/settings/llm", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()

    # 回傳形狀與 GET 相同
    assert "providers" in data
    provs = {p["name"]: p for p in data["providers"]}
    assert "lmstudio" in provs
    assert provs["lmstudio"]["model"] == "qwen3-8b"

    # 設定檔確實被寫入
    assert cfg_path.is_file()
    with open(cfg_path, "rb") as f:
        saved = tomllib.load(f)
    assert "lmstudio" in saved.get("providers", {})
    assert saved["providers"]["lmstudio"]["base_url"] == "http://localhost:1234/v1"


def test_put_settings_llm_api_key_set_update_delete(tmp_path: Path) -> None:
    """PUT providers[].api_key：省略=不變、空字串=刪除、值=更新。"""
    client, _, secrets_path = _make_client(tmp_path)

    # 1. 寫入金鑰
    body = {
        "providers": [
            {
                "name": "lmstudio",
                "kind": "openai-compat",
                "base_url": "http://localhost:1234/v1",
                "api_key": "initial-key-12345678",
            }
        ]
    }
    resp = client.put("/api/v1/settings/llm", json=body)
    assert resp.status_code == 200
    prov = {p["name"]: p for p in resp.json()["providers"]}["lmstudio"]
    assert prov["api_key_set"] is True

    # secrets 檔不含明文金鑰（測試 side effect：只有 masked 存在）
    sec_text = secrets_path.read_text(encoding="utf-8")
    assert "initial-key-12345678" in sec_text  # secrets 檔可儲存原文

    # 2. 省略 api_key → 不變
    body2 = {
        "providers": [
            {
                "name": "lmstudio",
                "kind": "openai-compat",
                "base_url": "http://localhost:1234/v1",
                # api_key 省略
            }
        ]
    }
    resp2 = client.put("/api/v1/settings/llm", json=body2)
    assert resp2.status_code == 200
    prov2 = {p["name"]: p for p in resp2.json()["providers"]}["lmstudio"]
    assert prov2["api_key_set"] is True  # 金鑰仍然存在

    # 3. 空字串 → 刪除
    body3 = {
        "providers": [
            {
                "name": "lmstudio",
                "kind": "openai-compat",
                "base_url": "http://localhost:1234/v1",
                "api_key": "",
            }
        ]
    }
    resp3 = client.put("/api/v1/settings/llm", json=body3)
    assert resp3.status_code == 200
    prov3 = {p["name"]: p for p in resp3.json()["providers"]}["lmstudio"]
    assert prov3["api_key_set"] is False


def test_put_settings_llm_removes_provider(tmp_path: Path) -> None:
    """Provider 從列表移除時應從設定檔刪除。"""
    config_toml = """\
[providers.lmstudio]
kind = "openai-compat"
base_url = "http://localhost:1234/v1"

[providers.vllm]
kind = "openai-compat"
base_url = "http://localhost:8000/v1"
"""
    client, cfg_path, _ = _make_client(tmp_path, config_toml)

    # 只保留 vllm，移除 lmstudio
    body = {
        "providers": [
            {
                "name": "vllm",
                "kind": "openai-compat",
                "base_url": "http://localhost:8000/v1",
            }
        ]
    }
    resp = client.put("/api/v1/settings/llm", json=body)
    assert resp.status_code == 200
    provs = {p["name"]: p for p in resp.json()["providers"]}
    assert "lmstudio" not in provs
    assert "vllm" in provs

    with open(cfg_path, "rb") as f:
        saved = tomllib.load(f)
    assert "lmstudio" not in saved.get("providers", {})


def test_put_settings_llm_preserves_unknown_keys(tmp_path: Path) -> None:
    """PUT 後未知頂層鍵（如 user）應被保留。"""
    config_toml = """\
user = "alice"
glossary_url = "sqlite:///test.db"
"""
    client, cfg_path, _ = _make_client(tmp_path, config_toml)

    body = {"privacy": "allow-cloud", "providers": []}
    resp = client.put("/api/v1/settings/llm", json=body)
    assert resp.status_code == 200

    with open(cfg_path, "rb") as f:
        saved = tomllib.load(f)
    assert saved.get("user") == "alice"
    assert saved.get("glossary_url") == "sqlite:///test.db"
    assert saved.get("privacy") == "allow-cloud"


def test_put_settings_llm_local_only_rejects_cloud_provider(tmp_path: Path) -> None:
    """local-only 時若預設 LLM 指向雲端連線 → 400。"""
    client, _, _ = _make_client(tmp_path)

    body = {
        "privacy": "local-only",
        "llm": "profile:openai",
        "providers": [
            {
                "name": "openai",
                "kind": "openai-compat",
                "base_url": "https://api.openai.com/v1",
            }
        ],
    }
    resp = client.put("/api/v1/settings/llm", json=body)
    assert resp.status_code == 400
    assert "local" in resp.json()["detail"].lower() or "雲端" in resp.json()["detail"]


def test_put_settings_llm_invalid_provider_name(tmp_path: Path) -> None:
    """無效的 Provider 名稱（含大寫）→ 400。"""
    client, _, _ = _make_client(tmp_path)

    body = {
        "providers": [
            {
                "name": "Invalid-NAME",  # 含大寫
                "kind": "openai-compat",
                "base_url": "http://localhost:1234/v1",
            }
        ]
    }
    resp = client.put("/api/v1/settings/llm", json=body)
    assert resp.status_code == 400


def test_put_settings_llm_invalid_spec_reference(tmp_path: Path) -> None:
    """llm 引用不存在的 profile → 400。"""
    client, _, _ = _make_client(tmp_path)

    body = {
        "llm": "profile:nonexistent",
        "providers": [],
    }
    resp = client.put("/api/v1/settings/llm", json=body)
    assert resp.status_code == 400


def test_put_settings_llm_atomic_write(tmp_path: Path) -> None:
    """PUT 後設定檔不存在 .tmp 殘留。"""
    client, cfg_path, _ = _make_client(tmp_path)
    body = {"providers": []}
    resp = client.put("/api/v1/settings/llm", json=body)
    assert resp.status_code == 200
    assert not cfg_path.with_suffix(".toml.tmp").exists()


# ── POST /api/v1/settings/llm/test ───────────────────────────────────────────


class _FakeOpenAIHandler(BaseHTTPRequestHandler):
    """假 OpenAI 相容 HTTP server 處理器。"""

    MODELS_RESPONSE = json.dumps(
        {"data": [{"id": "fake-model-1"}, {"id": "fake-model-2"}]}
    ).encode()
    CHAT_RESPONSE = json.dumps(
        {
            "id": "chatcmpl-fake",
            "choices": [
                {
                    "message": {"role": "assistant", "content": "ok"},
                    "finish_reason": "stop",
                    "index": 0,
                }
            ],
        }
    ).encode()

    def do_GET(self) -> None:
        if self.path == "/v1/models":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(self.MODELS_RESPONSE)
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        if self.path == "/v1/chat/completions":
            # 讀掉 request body
            length = int(self.headers.get("Content-Length", 0))
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(self.CHAT_RESPONSE)
        else:
            self.send_error(404)

    def log_message(self, fmt: str, *args: object) -> None:  # 靜音測試日誌
        pass


def _start_fake_server() -> tuple[HTTPServer, int]:
    """啟動假 OpenAI 相容 server，回傳 (server, port)。"""
    server = HTTPServer(("127.0.0.1", 0), _FakeOpenAIHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, port


def test_post_settings_llm_test_draft_base_url(tmp_path: Path) -> None:
    """POST /test：草稿模式直接打 chat/completions，回傳 ok=True、model、latency_ms 且 models=[]。"""
    server, port = _start_fake_server()
    try:
        client, _, _ = _make_client(tmp_path)
        resp = client.post(
            "/api/v1/settings/llm/test",
            json={"base_url": f"http://127.0.0.1:{port}/v1", "model": "fake-model-1"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True
        assert data["model"] == "fake-model-1"
        assert data["models"] == []
        assert data["latency_ms"] >= 0
        assert data["locality"] == "local"
        assert data["error"] is None
    finally:
        server.shutdown()


def test_post_settings_llm_test_saved_profile(tmp_path: Path) -> None:
    """POST /test：name 模式（已存的設定檔）→ ok=True 且回傳受測模型。"""
    server, port = _start_fake_server()
    try:
        config_toml = f"""\
[providers.fake]
kind = "openai-compat"
base_url = "http://127.0.0.1:{port}/v1"
model = "fake-model-1"
"""
        client, _, _ = _make_client(tmp_path, config_toml)
        resp = client.post("/api/v1/settings/llm/test", json={"name": "fake"})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True
        assert data["model"] == "fake-model-1"
        assert data["models"] == []
    finally:
        server.shutdown()


def test_post_settings_llm_models_and_decoupled_test(tmp_path: Path) -> None:
    """POST /models 獨立載入模型清單；/test 不相依 GET /models、缺 model 拒絕且修正金鑰覆寫。"""
    captured_auth: list[str | None] = []
    captured_models: list[str | None] = []
    get_models_calls = 0

    class _NoModelsHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            nonlocal get_models_calls
            get_models_calls += 1
            self.send_error(404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            captured_auth.append(self.headers.get("Authorization"))
            captured_models.append(body.get("model"))
            payload = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt: str, *args: object) -> None:
            pass

    server, port = _start_fake_server()
    no_models_server = HTTPServer(("127.0.0.1", 0), _NoModelsHandler)
    no_models_port = no_models_server.server_address[1]
    t = threading.Thread(target=no_models_server.serve_forever, daemon=True)
    t.start()
    try:
        config_toml = f"""\
[providers.fake]
kind = "openai-compat"
base_url = "http://127.0.0.1:{port}/v1"
model = "fake-model-1"

[providers.no_models]
kind = "openai-compat"
base_url = "http://127.0.0.1:{no_models_port}/v1"
model = "old-model"

[providers.llama_local]
kind = "llama-server"
model_path = "/models/local.gguf"
"""
        secrets_toml = '[providers.no_models]\napi_key = "stored-llm-secret"\n'
        client, _, _ = _make_client(tmp_path, config_toml, extra_secrets=secrets_toml)

        # 1) /models 獨立查詢（已存與草稿）
        m_saved = client.post("/api/v1/settings/llm/models", json={"name": "fake"})
        assert m_saved.status_code == 200 and m_saved.json()["ok"] is True
        assert m_saved.json()["models"] == ["fake-model-1", "fake-model-2"]

        m_draft = client.post(
            "/api/v1/settings/llm/models",
            json={"base_url": f"http://127.0.0.1:{port}/v1"},
        )
        assert m_draft.status_code == 200 and m_draft.json()["ok"] is True
        assert m_draft.json()["models"] == ["fake-model-1", "fake-model-2"]

        # 2) llama-server 呼叫 /models 回友善錯誤
        m_llama = client.post("/api/v1/settings/llm/models", json={"name": "llama_local"})
        assert m_llama.status_code == 200 and m_llama.json()["ok"] is False
        assert "llama-server" in m_llama.json()["error"]

        # 3) /models 回 404 時，/test 仍可成功且完全不打 GET /models
        t_ok = client.post(
            "/api/v1/settings/llm/test",
            json={"name": "no_models", "model": "new-model"},
        )
        assert t_ok.status_code == 200 and t_ok.json()["ok"] is True
        assert t_ok.json()["model"] == "new-model"
        assert get_models_calls == 0
        assert captured_models[0] == "new-model"
        assert captured_auth[0] == "Bearer stored-llm-secret"

        # 4) 明確傳 api_key="" 時不得偷用 stored-llm-secret
        t_clear = client.post(
            "/api/v1/settings/llm/test",
            json={"name": "no_models", "model": "new-model", "api_key": ""},
        )
        assert t_clear.status_code == 200 and t_clear.json()["ok"] is True
        assert captured_auth[1] is None

        # 5) /models 404 錯誤訊息含手動輸入提示
        m_404 = client.post("/api/v1/settings/llm/models", json={"name": "no_models"})
        assert m_404.status_code == 200 and m_404.json()["ok"] is False
        assert "HTTP 404" in m_404.json()["error"]
    finally:
        server.shutdown()
        no_models_server.shutdown()
        no_models_server.server_close()


def test_post_settings_llm_test_unreachable_server(tmp_path: Path) -> None:
    """無法連線的 server 回傳 ok=False 而非 5xx。"""
    client, _, _ = _make_client(tmp_path)
    # 使用不可達的埠（測試環境不太可能有服務在此）
    resp = client.post(
        "/api/v1/settings/llm/test",
        json={"base_url": "http://127.0.0.1:19999/v1", "model": "default"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert data["error"] is not None


def test_post_settings_llm_test_unknown_profile(tmp_path: Path) -> None:
    """name 指向不存在的設定檔 → ok=False。"""
    client, _, _ = _make_client(tmp_path)
    resp = client.post("/api/v1/settings/llm/test", json={"name": "nonexistent"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert data["error"] is not None


def test_post_settings_llm_test_requires_model_when_omitted(tmp_path: Path) -> None:
    """model 省略時 /test 回傳 ok=False 與明確提示，引導先載入或輸入模型名稱。"""
    server, port = _start_fake_server()
    try:
        client, _, _ = _make_client(tmp_path)
        resp = client.post(
            "/api/v1/settings/llm/test",
            json={"base_url": f"http://127.0.0.1:{port}/v1"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False
        assert "模型" in data["error"]
    finally:
        server.shutdown()


# ── Bearer Auth ───────────────────────────────────────────────────────────────


def test_settings_endpoints_require_bearer_when_api_key_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """設定 SERVICE_API_KEY 後，三個 settings 端點無 token 均回傳 401。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.review_api import create_app

    monkeypatch.setenv("SERVICE_API_KEY", "settings-secret-key")

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()
    cfg = tmp_path / "config.toml"
    cfg.write_text("", encoding="utf-8")
    sec = tmp_path / "secrets.toml"

    client = TestClient(
        create_app(
            jobs_db_url=j_url,
            config_path=cfg,
            jobs_base_dir=tmp_path / "jobs",
            secrets_path=sec,
            job_executor=lambda f: f(),
        )
    )

    for method, path, kwargs in [
        ("GET", "/api/v1/settings/llm", {}),
        ("PUT", "/api/v1/settings/llm", {"json": {"providers": []}}),
        ("POST", "/api/v1/settings/llm/models", {"json": {"base_url": "http://localhost:1234/v1"}}),
        ("POST", "/api/v1/settings/llm/test", {"json": {"base_url": "http://localhost:1234/v1", "model": "default"}}),
    ]:
        resp = client.request(method, path, **kwargs)
        assert resp.status_code == 401, f"{method} {path} 應回傳 401，實際 {resp.status_code}"


def _roundtrip_body(data: dict) -> dict:
    """模擬前端：把 GET 回應原樣組成 PUT body。"""
    body = {k: data[k] for k in ("privacy", "llm", "correction_llm", "summary_llm")}
    body["providers"] = [
        {k: p[k] for k in ("name", "kind", "base_url", "model", "api_key_env", "locality")}
        for p in data["providers"]
    ]
    return body


def test_put_settings_llm_roundtrip_does_not_pin_derived_locality(tmp_path: Path) -> None:
    """GET→PUT 原樣回寫不可把推算的 locality 固化為覆寫值（否則改成遠端 URL 仍被視為本機）。"""
    config_toml = """\
[providers.lmstudio]
kind = "openai-compat"
base_url = "http://localhost:1234/v1"
"""
    client, cfg, _ = _make_client(tmp_path, config_toml)
    body = _roundtrip_body(client.get("/api/v1/settings/llm").json())
    assert client.put("/api/v1/settings/llm", json=body).status_code == 200
    assert "locality" not in tomllib.loads(cfg.read_text(encoding="utf-8"))["providers"]["lmstudio"]

    body["providers"][0]["base_url"] = "https://remote.example.com/v1"
    resp = client.put("/api/v1/settings/llm", json=body)
    assert resp.status_code == 200
    provs = {p["name"]: p for p in resp.json()["providers"]}
    assert provs["lmstudio"]["effective_locality"] == "cloud"


def test_put_settings_llm_preserves_nested_unknown_tables(tmp_path: Path) -> None:
    """同時含純量與子表的未知表、多層巢狀表都必須完整保留。"""
    config_toml = """\
domain = "資安"

[server]
port = 9000
hosts = ["a", "b"]

[server.tls]
enabled = true

[a.b.c]
x = 1.5
"""
    client, cfg, _ = _make_client(tmp_path, config_toml)
    before = tomllib.loads(config_toml)
    body = _roundtrip_body(client.get("/api/v1/settings/llm").json())
    assert client.put("/api/v1/settings/llm", json=body).status_code == 200
    after = tomllib.loads(cfg.read_text(encoding="utf-8"))
    for key in ("domain", "server", "a"):
        assert after[key] == before[key]


def test_put_settings_llm_refuses_to_overwrite_unparseable_config(tmp_path: Path) -> None:
    """現有設定檔解析失敗時回 409，且檔案內容保持不變。"""
    broken = 'domain = "資安"\n[server\nport = 9000\n'
    client, cfg, _ = _make_client(tmp_path, "")
    cfg.write_text(broken, encoding="utf-8")
    resp = client.put("/api/v1/settings/llm", json={"privacy": "allow-cloud", "providers": []})
    assert resp.status_code == 409
    assert cfg.read_text(encoding="utf-8") == broken


# ── Ticket 55：llama-server 六項推論與上下文參數 API 與預熱／測試接線 ──────────


def test_get_settings_llm_llama_server_defaults_and_openai_compat_nulls(tmp_path: Path) -> None:
    """舊 llama-server 設定自動補齊六項新預設；openai-compat 六欄維持 None。"""
    config_toml = """\
[providers.qwen4]
kind = "llama-server"
model_path = "/models/qwen4.gguf"

[providers.lmstudio]
kind = "openai-compat"
base_url = "http://localhost:1234/v1"
"""
    client, _, _ = _make_client(tmp_path, config_toml)
    resp = client.get("/api/v1/settings/llm")
    assert resp.status_code == 200
    provs = {p["name"]: p for p in resp.json()["providers"]}

    q = provs["qwen4"]
    assert q["temperature"] == 1.0
    assert q["top_p"] == 0.95
    assert q["top_k"] == 20
    assert q["min_p"] == 0.0
    assert q["max_tokens"] is None
    assert q["context_size"] == 128000

    o = provs["lmstudio"]
    for fld in ("temperature", "top_p", "top_k", "min_p", "max_tokens", "context_size"):
        assert o[fld] is None


def test_put_settings_llm_llama_server_six_params_roundtrip_and_max_tokens_omit(tmp_path: Path) -> None:
    """PUT 寫入 llama-server 六項參數至 TOML，max_tokens=None 省略不寫且可清除舊值。"""
    client, cfg, _ = _make_client(tmp_path)
    resp = client.put(
        "/api/v1/settings/llm",
        json={
            "providers": [
                {
                    "name": "qwen4",
                    "kind": "llama-server",
                    "model_path": "/models/qwen4.gguf",
                    "temperature": 0.7,
                    "top_p": 0.9,
                    "top_k": 40,
                    "min_p": 0.05,
                    "max_tokens": 4096,
                    "context_size": 65536,
                }
            ]
        },
    )
    assert resp.status_code == 200, resp.text
    saved = tomllib.loads(cfg.read_text(encoding="utf-8"))["providers"]["qwen4"]
    assert saved["temperature"] == 0.7
    assert saved["top_p"] == 0.9
    assert saved["top_k"] == 40
    assert saved["min_p"] == 0.05
    assert saved["max_tokens"] == 4096
    assert saved["context_size"] == 65536

    # 清除 max_tokens（送 None）→ TOML 中必須移除 max_tokens，GET 回傳 None
    resp2 = client.put(
        "/api/v1/settings/llm",
        json={
            "providers": [
                {
                    "name": "qwen4",
                    "kind": "llama-server",
                    "model_path": "/models/qwen4.gguf",
                    "temperature": 1.0,
                    "top_p": 0.95,
                    "top_k": 20,
                    "min_p": 0.0,
                    "max_tokens": None,
                    "context_size": 128000,
                }
            ]
        },
    )
    assert resp2.status_code == 200, resp2.text
    saved2 = tomllib.loads(cfg.read_text(encoding="utf-8"))["providers"]["qwen4"]
    assert "max_tokens" not in saved2
    assert resp2.json()["providers"][0]["max_tokens"] is None


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"temperature": True},
        {"temperature": -0.1},
        {"top_p": True},
        {"top_p": 0.0},
        {"top_p": 1.01},
        {"top_k": False},
        {"top_k": -1},
        {"top_k": 1.5},
        {"min_p": False},
        {"min_p": -0.01},
        {"min_p": 1.01},
        {"max_tokens": True},
        {"max_tokens": 0},
        {"max_tokens": 2.5},
        {"context_size": False},
        {"context_size": -1},
        {"context_size": 32768.5},
    ],
)
def test_put_settings_llm_rejects_invalid_llama_params(tmp_path: Path, bad_fields: dict) -> None:
    """PUT /api/v1/settings/llm 對布林值、型別錯誤與越界數值回傳 400 或 422。"""
    client, _, _ = _make_client(tmp_path)
    prov = {
        "name": "qwen4",
        "kind": "llama-server",
        "model_path": "/models/qwen4.gguf",
        **bad_fields,
    }
    resp = client.put("/api/v1/settings/llm", json={"providers": [prov]})
    assert resp.status_code in (400, 422), f"expected 400/422 for {bad_fields}, got {resp.status_code}"


def test_warmup_and_test_connection_pass_context_size_args(tmp_path: Path) -> None:
    """warmup 與 test_llm_connection 均須透過 build_llama_server_args 傳入 --ctx-size（且手動 extra_args 優先）。"""
    import time
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_job_repo
    from pipeline.llm.llama_server_manager import ServerStatus
    from pipeline.review_api import create_app

    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_job_repo(j_url).close()
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[providers.auto_ctx]\n'
        'kind = "llama-server"\n'
        'model_path = "/models/auto.gguf"\n'
        'context_size = 65536\n'
        'extra_args = ["--flash-attn"]\n\n'
        '[providers.manual_ctx]\n'
        'kind = "llama-server"\n'
        'model_path = "/models/manual.gguf"\n'
        'context_size = 128000\n'
        'extra_args = ["-c", "8192"]\n',
        encoding="utf-8",
    )

    recorded_calls: list[tuple[str, int, list[str]]] = []

    class _FakeInst:
        def __init__(self) -> None:
            self._lock = threading.Lock()
            self._state = "stopped"
            self._port = 18080

        def _start_locked(self) -> None:
            self._state = "loading"

        def ensure_ready(self) -> None:
            self._state = "ready"

    class _FakeMgr:
        def __init__(self) -> None:
            self._global_lock = threading.Lock()
            self._instances: dict[str, _FakeInst] = {}

        def _get_or_create_instance(self, model_path, idle_timeout_min=10, extra_args=None):
            recorded_calls.append((model_path, idle_timeout_min, list(extra_args or [])))
            inst = self._instances.setdefault(model_path, _FakeInst())
            return inst

        def status(self, model_path: str) -> ServerStatus:
            return ServerStatus(
                state="stopped",
                model="m.gguf",
                port=None,
                rss_mb=None,
                loading_started_at=None,
                idle_remaining_sec=None,
            )

    mgr = _FakeMgr()
    app = create_app(
        jobs_db_url=j_url,
        config_path=cfg,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        job_executor=lambda f: f(),
        llama_manager=mgr,
    )
    client = TestClient(app)

    assert client.post("/api/v1/settings/llm/test", json={"name": "auto_ctx"}).json()["ok"] is True
    assert client.post("/api/v1/settings/llm/test", json={"name": "manual_ctx"}).json()["ok"] is True

    assert client.post("/api/v1/system/llm/auto_ctx/warmup").status_code == 202
    assert client.post("/api/v1/system/llm/manual_ctx/warmup").status_code == 202
    # 等待背景 warmup thread 執行
    deadline = time.monotonic() + 2.0
    while len(recorded_calls) < 4 and time.monotonic() < deadline:
        time.sleep(0.01)

    assert len(recorded_calls) == 4
    assert recorded_calls[0] == ("/models/auto.gguf", 10, ["--ctx-size", "65536", "--flash-attn"])
    assert recorded_calls[1] == ("/models/manual.gguf", 10, ["-c", "8192"])
    assert recorded_calls[2] == ("/models/auto.gguf", 10, ["--ctx-size", "65536", "--flash-attn"])
    assert recorded_calls[3] == ("/models/manual.gguf", 10, ["-c", "8192"])


def test_pipeline_and_voiceprint_settings_bidirectional_sync(tmp_path: Path) -> None:
    """/settings/pipeline 的 voiceprint_enabled 與 [voiceprint].enabled 雙向讀寫同步。"""
    client, cfg, _ = _make_client(tmp_path)

    # 1. 空設定檔：voiceprint_enabled=None，effective_voiceprint_enabled=True
    p0 = client.get("/api/v1/settings/pipeline").json()
    assert p0["voiceprint_enabled"] is None
    assert p0["effective_voiceprint_enabled"] is True

    # 2. 從 /settings/pipeline 關閉 voiceprint_enabled → [voiceprint].enabled 同步為 False
    p1 = client.put("/api/v1/settings/pipeline", json={"voiceprint_enabled": False})
    assert p1.status_code == 200, p1.text
    assert p1.json()["voiceprint_enabled"] is False
    assert p1.json()["effective_voiceprint_enabled"] is False
    assert tomllib.loads(cfg.read_text(encoding="utf-8"))["voiceprint"]["enabled"] is False
    assert client.get("/api/v1/voiceprints/settings").json()["enabled"] is False

    # 3. 從 /voiceprints/settings 開啟 enabled=True → /settings/pipeline 同步為 True
    v2 = client.put("/api/v1/voiceprints/settings", json={"enabled": True})
    assert v2.status_code == 200, v2.text
    p2 = client.get("/api/v1/settings/pipeline").json()
    assert p2["voiceprint_enabled"] is True
    assert p2["effective_voiceprint_enabled"] is True

    # 4. 更新其他 pipeline 欄位時不影響既有的 [voiceprint].enabled
    p3 = client.put("/api/v1/settings/pipeline", json={"language": "en"})
    assert p3.status_code == 200, p3.text
    assert p3.json()["voiceprint_enabled"] is True

    # 5. 傳入 voiceprint_enabled=None 清除覆寫 → 退回預設 effective=True
    p4 = client.put("/api/v1/settings/pipeline", json={"voiceprint_enabled": None})
    assert p4.status_code == 200, p4.text
    assert p4.json()["voiceprint_enabled"] is None
    assert p4.json()["effective_voiceprint_enabled"] is True
    assert "enabled" not in tomllib.loads(cfg.read_text(encoding="utf-8")).get("voiceprint", {})


def test_settings_llm_openai_compat_reasoning_effort_roundtrip_and_clear(tmp_path: Path) -> None:
    """openai-compat 的 correction/summary_reasoning_effort 支援讀寫、清除、非法值 400；llama-server 維持 null。"""
    client, cfg, _ = _make_client(tmp_path)

    resp = client.put(
        "/api/v1/settings/llm",
        json={
            "privacy": "allow-cloud",
            "providers": [
                {
                    "name": "nchc",
                    "kind": "openai-compat",
                    "base_url": "https://api.example.com/v1",
                    "model": "Kimi-K3.1-Pro",
                    "correction_reasoning_effort": "none",
                    "summary_reasoning_effort": "medium",
                },
                {
                    "name": "qwen4",
                    "kind": "llama-server",
                    "model_path": "/models/qwen4.gguf",
                },
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    provs = {p["name"]: p for p in resp.json()["providers"]}
    assert provs["nchc"]["correction_reasoning_effort"] == "none"
    assert provs["nchc"]["summary_reasoning_effort"] == "medium"
    assert provs["qwen4"]["correction_reasoning_effort"] is None
    assert provs["qwen4"]["summary_reasoning_effort"] is None

    toml_data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert toml_data["providers"]["nchc"]["correction_reasoning_effort"] == "none"
    assert toml_data["providers"]["nchc"]["summary_reasoning_effort"] == "medium"

    # 空字串／null 清除舊鍵
    resp2 = client.put(
        "/api/v1/settings/llm",
        json={
            "privacy": "allow-cloud",
            "providers": [
                {
                    "name": "nchc",
                    "kind": "openai-compat",
                    "base_url": "https://api.example.com/v1",
                    "model": "Kimi-K3.1-Pro",
                    "correction_reasoning_effort": "",
                    "summary_reasoning_effort": None,
                },
            ],
        },
    )
    assert resp2.status_code == 200, resp2.text
    nchc2 = resp2.json()["providers"][0]
    assert nchc2["correction_reasoning_effort"] is None
    assert nchc2["summary_reasoning_effort"] is None
    toml_data2 = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert "correction_reasoning_effort" not in toml_data2["providers"]["nchc"]
    assert "summary_reasoning_effort" not in toml_data2["providers"]["nchc"]

    # 非法值回 400
    bad = client.put(
        "/api/v1/settings/llm",
        json={
            "privacy": "allow-cloud",
            "providers": [
                {
                    "name": "nchc",
                    "kind": "openai-compat",
                    "base_url": "https://api.example.com/v1",
                    "correction_reasoning_effort": "ultra",
                }
            ],
        },
    )
    assert bad.status_code == 400


def test_post_settings_llm_test_passes_reasoning_effort_when_configured(tmp_path: Path) -> None:
    """POST /api/v1/settings/llm/test 在已存或草稿設有 reasoning_effort 時會帶入請求；未設定時不帶。"""
    captured_payloads: list[dict] = []

    class _CaptureHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path.endswith("/models"):
                body = json.dumps({"data": [{"id": "kimi"}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            captured_payloads.append(json.loads(raw.decode("utf-8")))
            body = json.dumps({"choices": [{"message": {"content": "hi"}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), _CaptureHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        config_toml = f"""\
[providers.with_effort]
kind = "openai-compat"
base_url = "http://127.0.0.1:{port}/v1"
model = "kimi"
correction_reasoning_effort = "none"

[providers.no_effort]
kind = "openai-compat"
base_url = "http://127.0.0.1:{port}/v1"
model = "kimi"
"""
        client, _, _ = _make_client(tmp_path, config_toml)

        r1 = client.post("/api/v1/settings/llm/test", json={"name": "with_effort"})
        assert r1.status_code == 200 and r1.json()["ok"] is True

        r2 = client.post("/api/v1/settings/llm/test", json={"name": "no_effort"})
        assert r2.status_code == 200 and r2.json()["ok"] is True

        r3 = client.post(
            "/api/v1/settings/llm/test",
            json={
                "base_url": f"http://127.0.0.1:{port}/v1",
                "model": "kimi",
                "reasoning_effort": "low",
            },
        )
        assert r3.status_code == 200 and r3.json()["ok"] is True

        r4 = client.post(
            "/api/v1/settings/llm/test",
            json={
                "base_url": f"http://127.0.0.1:{port}/v1",
                "model": "kimi",
                "reasoning_effort": "invalid",
            },
        )
        assert r4.status_code == 200 and r4.json()["ok"] is False
    finally:
        server.shutdown()
        server.server_close()

    assert captured_payloads[0]["reasoning_effort"] == "none"
    assert "reasoning_effort" not in captured_payloads[1]
    assert captured_payloads[2]["reasoning_effort"] == "low"


@pytest.mark.parametrize("mode", ["qwen4-checked", "qwen4-calibrated"])
def test_qwen_summary_modes_are_local_and_summary_only(tmp_path, mode):
    client, _, _ = _make_client(tmp_path)
    config = {"privacy": "local-only", "providers": [
        {"name":"qwen4", "kind":"llama-server", "model_path":"/tmp/test.gguf"}]}
    url = "/api/v1/settings/llm"
    for key in ("llm", "correction_llm"):
        assert client.put(url, json={**config, key:mode}).status_code == 400
    saved = client.put(url, json={**config, "summary_llm": mode})
    assert saved.status_code == 200, saved.text
    assert client.get(url).json()["summary_llm"] == mode
    pipeline = "/api/v1/settings/pipeline"
    assert client.put(pipeline, json={"correction_llm":mode}).status_code == 400
    assert client.put(pipeline, json={"summary_llm":mode}).status_code == 200
    assert client.get(pipeline).json()["summary_llm"] == mode
    status = client.get("/api/v1/system/status").json()
    entry = next(p for p in status["llm"] if p["spec"] == mode)
    assert entry["kind"] == "llama-server"


def test_web_resummarize_records_actual_mode_and_replaces_review(tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock
    from pipeline.glossary.repo import open_job_repo

    client, _, _ = _make_client(tmp_path, """
privacy = "local-only"
summary_llm = "profile:qwen4"
[providers.qwen4]
kind = "llama-server"
model_path = "test.gguf"
""")
    folder = tmp_path / "jobs" / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    transcript = folder / "demo_transcript.md"
    transcript.write_text("**[00:00:01] 甲**　展示流程。")
    repo = open_job_repo(f"sqlite:///{tmp_path / 'jobs.db'}")
    repo.create_job("demo", audio_uri="demo.m4a", domain_tag="測試", job_status="llm_done",
                    raw_asr_path=str(folder / "raw.json"), transcript_path=str(transcript))
    repo.close()
    responses = {
        "segment": {"evidence":[dict(turn=1, topic="流程", kind="討論", quote="展示流程。")]},
        "topics": {"groups":[]}, "assess": {"items":[]},
        "compose": dict(highlights=[dict(text="展示流程", ids=[1])],discussion=[],decisions=[],tasks=[]),
        "summary_critic": dict(violations=[],ratings=[dict(score=5,note="符合",instruction="保留")]*8),
    }
    def complete(**kwargs):
        schema = kwargs.get("json_schema")
        return json.dumps(responses[schema["name"]]) if schema else "一般總結"
    monkeypatch.setattr("pipeline.llm.providers.local.LocalProvider.complete", Mock(side_effect=complete))
    url = "/api/v1/jobs/demo"
    for mode in ("qwen4-checked", "qwen4-calibrated", "profile:qwen4"):
        res = client.post(url + "/summarize", json={"summary_llm":mode, "force":True})
        assert res.status_code == 202, res.text
        data = client.get(url).json()
        review = data["summary_review"]
        settings = data["summary_settings"]
        assert settings["model"] == "test.gguf"
        assert settings["low_temperature"] == (mode == "qwen4-calibrated")
        assert settings["method"] == ("standard" if mode == "profile:qwen4" else "checked")
        if mode == "profile:qwen4":
            assert review is None
        else:
            assert review["provider_spec"] == mode
            assert review["rounds"][0]["passed"]
    assert len(list(folder.glob("*summary*.md"))) == 3
    request = {"summary_llm":"profile:qwen4", "force":True,
               "summary_options":{"method":"checked", "low_temperature":True}}
    assert client.post(url + "/summarize", json=request).status_code == 202
    result = client.get(url).json()
    assert result["summary_settings"]["assessment"]["temperature"] == 0.1
    assert result["summary_settings"]["base"]["temperature"] == 0.3
    assert result["summary_review"]["rounds"][0]["passed"]
    assert len(list(folder.glob("*summary*_settings.json"))) == 4
    request["summary_llm"] = "agy"
    assert client.post(url + "/summarize", json=request).status_code == 400
    assert client.get(url).json()["summary_settings"] == result["summary_settings"]


def test_summary_settings_layered_profiles_and_capabilities(tmp_path):
    from pipeline.summary_method import LOW
    client, _, _ = _make_client(tmp_path)
    url = "/api/v1/settings/llm"
    pipeline = "/api/v1/settings/pipeline"
    config = dict(privacy="local-only", summary_llm="profile:other", providers=[
        dict(name="other", kind="llama-server", model_path="other.gguf"),
        dict(name="endpoint", kind="openai-compat", base_url="http://localhost:8081/v1",
             supports_summary_json=True, supports_sampling=False)],
        summary_options=dict(method="checked", low_temperature=True, sampling=LOW))
    saved = client.put(url, json=config)
    assert saved.status_code == 200, saved.text
    assert client.get(url).json()["summary_options"] == config["summary_options"]
    assert client.put(pipeline, json={"summary_llm":"profile:endpoint"}).status_code == 400
    override = dict(low_temperature=False, sampling={})
    res = client.put(pipeline, json={"summary_llm":"profile:endpoint", "summary_options":override})
    assert res.status_code == 200, res.text
    assert client.get(pipeline).json()["summary_options"] == override
    config["providers"][1]["supports_summary_json"] = False
    assert client.put(url, json=config).status_code == 400
    assert client.put(pipeline, json={"summary_options":{"sampling":{"temperature":-1}}}).status_code == 400
