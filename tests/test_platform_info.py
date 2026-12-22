"""跨平台能力偵測模組（pipeline/platform_info.py）單元測試。"""
from __future__ import annotations

import builtins
import ctypes
import importlib.util
import sys
import types
from typing import Any

import pytest


def test_import_platform_info_does_not_import_heavy_ml_packages() -> None:
    """匯入 pipeline.platform_info 時絕不可在模組頂層載入重型機器學習套件。"""
    import subprocess  # noqa: PLC0415

    script = (
        "import sys; "
        "import pipeline.platform_info; "
        "heavy = ('mlx', 'mlx_audio', 'mlx_whisper', 'qwen3_asr_mlx', 'torch', 'torchaudio', 'transformers', 'pyannote'); "
        "loaded = [name for name in heavy if name in sys.modules]; "
        "assert not loaded, f'unexpected heavy imports: {loaded}'"
    )
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_detect_accelerator_and_runtime_label(monkeypatch: pytest.MonkeyPatch) -> None:
    """正確判別 darwin/arm64→mac、win32/linux CUDA→cuda、其餘→cpu 並回傳 runtime_label。"""
    from pipeline import platform_info

    # 1. Apple Silicon macOS
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("platform.machine", lambda: "arm64")
    snap = platform_info.get_platform_snapshot()
    assert snap.os_platform == "darwin"
    assert snap.accelerator == "mac"
    assert platform_info.detect_accelerator() == "mac"
    assert platform_info.runtime_label(snap) == "mlx (mac)"

    # 2. Windows CUDA
    fake_torch_cuda = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("platform.machine", lambda: "AMD64")
    monkeypatch.setitem(sys.modules, "torch", fake_torch_cuda)
    snap = platform_info.get_platform_snapshot()
    assert snap.os_platform == "win32"
    assert snap.accelerator == "cuda"
    assert platform_info.runtime_label(snap) == "cuda (win32)"

    # 3. Linux CUDA
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    snap = platform_info.get_platform_snapshot()
    assert snap.os_platform == "linux"
    assert snap.accelerator == "cuda"
    assert platform_info.runtime_label(snap) == "cuda (linux)"

    # 4. Windows CPU（CUDA 不可用）
    fake_torch_cpu = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "torch", fake_torch_cpu)
    snap = platform_info.get_platform_snapshot()
    assert snap.os_platform == "win32"
    assert snap.accelerator == "cpu"
    assert platform_info.runtime_label(snap) == "cpu (win32)"

    # 5. 未安裝 torch → 安全退回 cpu
    real_import = builtins.__import__

    def _no_torch(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "torch":
            raise ImportError("no torch")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "torch", raising=False)
    monkeypatch.setattr(builtins, "__import__", _no_torch)
    monkeypatch.setattr(sys, "platform", "win32")
    snap = platform_info.get_platform_snapshot()
    assert snap.accelerator == "cpu"
    assert platform_info.runtime_label(snap) == "cpu (win32)"


def test_pure_cloud_passes_on_every_platform_without_checking_ml_packages() -> None:
    """純雲端組合（全為 asr:* 且 diarization=none）於任何平台皆放行且不檢查 ML 套件。"""
    from pipeline import platform_info
    from pipeline.platform_info import PlatformSnapshot

    def _fail_find_spec(name: str) -> Any:
        raise AssertionError(f"純雲端組合不應檢查套件：{name}")

    for snap in (
        PlatformSnapshot(os_platform="win32", accelerator="cpu"),
        PlatformSnapshot(os_platform="win32", accelerator="cuda"),
        PlatformSnapshot(os_platform="linux", accelerator="cuda"),
        PlatformSnapshot(os_platform="darwin", accelerator="mac"),
    ):
        assert platform_info.is_pure_cloud_selection(["asr:gemini", "asr:openai"], "none") is True
        ok, missing = platform_info.check_transcription_env(
            ["asr:gemini", "asr:openai"],
            "none",
            snapshot=snap,
            find_spec_fn=_fail_find_spec,
        )
        assert (ok, missing) == (True, [])


def test_check_transcription_env_mac_rules() -> None:
    """mac 路徑維持既有 MLX / torch / transformers / pyannote.audio 檢查規則。"""
    from pipeline import platform_info
    from pipeline.platform_info import PlatformSnapshot

    mac = PlatformSnapshot(os_platform="darwin", accelerator="mac")
    checked: list[str] = []

    def _all_present(name: str) -> object:
        checked.append(name)
        return object()

    # 單選 cohere + none → 只檢查 mlx_audio
    assert platform_info.check_transcription_env(["cohere", "asr:remote"], "none", snapshot=mac, find_spec_fn=_all_present) == (True, [])
    assert checked == ["mlx_audio"]

    # 零參數相容完整檢查
    checked.clear()
    ok, missing = platform_info.check_transcription_env(None, None, snapshot=mac, find_spec_fn=_all_present)
    assert (ok, missing) == (True, [])
    assert set(checked) >= {"mlx", "mlx_audio", "mlx_whisper", "torch", "torchaudio", "pyannote.audio", "qwen3_asr_mlx", "transformers"}

    # 缺套件回報正確套件名
    ok, missing = platform_info.check_transcription_env(
        ["breeze"],
        "pyannote-community-1",
        snapshot=mac,
        find_spec_fn=lambda name: None if name in {"mlx_whisper", "pyannote.audio"} else object(),
    )
    assert ok is False
    assert "mlx-whisper" in missing
    assert "pyannote.audio>=4.2" in missing


def test_check_transcription_env_cuda_rules_and_whisper_rejection() -> None:
    """CUDA 路徑檢查 CUDA 依賴套件，且明確拒絕僅支援 Mac MLX 的 whisper。"""
    from pipeline import platform_info
    from pipeline.platform_info import PlatformSnapshot

    for snap in (
        PlatformSnapshot(os_platform="win32", accelerator="cuda"),
        PlatformSnapshot(os_platform="linux", accelerator="cuda"),
    ):
        checked: list[str] = []

        def _present(name: str) -> object:
            checked.append(name)
            return object()

        # 本機引擎：torch, transformers, accelerate, soundfile
        assert platform_info.check_transcription_env(["cohere", "breeze", "qwen3"], "none", snapshot=snap, find_spec_fn=_present) == (True, [])
        assert checked == ["torch", "transformers", "accelerate", "soundfile"]

        # 缺失加速套件時正確回報
        ok, missing = platform_info.check_transcription_env(
            ["qwen3"],
            "nemotron3",
            snapshot=snap,
            find_spec_fn=lambda name: None if name in {"accelerate", "torchaudio"} else object(),
        )
        assert ok is False
        assert "accelerate" in missing
        assert "torchaudio" in missing

        # pyannote-community-1
        checked.clear()
        assert platform_info.check_transcription_env(["asr:remote"], "pyannote-community-1", snapshot=snap, find_spec_fn=_present) == (True, [])
        assert checked == ["torch", "torchaudio", "pyannote.audio"]

        # whisper 僅支援 macOS MLX → 明確拒絕
        ok, missing = platform_info.check_transcription_env(["whisper"], "none", snapshot=snap, find_spec_fn=_present)
        assert ok is False
        assert any("whisper" in item and "macOS" in item for item in missing)


def test_check_transcription_env_cpu_rejects_local_components() -> None:
    """無 GPU（cpu）平台選用本機引擎或說話者辨識時回傳未就緒與雲端指引。"""
    from pipeline import platform_info
    from pipeline.platform_info import PlatformSnapshot

    cpu = PlatformSnapshot(os_platform="win32", accelerator="cpu")

    ok, missing = platform_info.check_transcription_env(["cohere"], "none", snapshot=cpu, find_spec_fn=lambda _: object())
    assert ok is False
    assert any("Apple Silicon" in m or "CUDA" in m for m in missing)
    assert any("雲端" in m for m in missing)

    ok2, missing2 = platform_info.check_transcription_env(["asr:remote"], "nemotron3", snapshot=cpu, find_spec_fn=lambda _: object())
    assert ok2 is False
    assert any("CUDA" in m for m in missing2)

    ok3, missing3 = platform_info.check_transcription_env(["whisper"], "none", snapshot=cpu, find_spec_fn=lambda _: object())
    assert ok3 is False
    assert any("whisper" in m for m in missing3)


def test_runtime_modules_model_ids_and_builtin_capabilities() -> None:
    """依加速器回傳對應的執行期檢查模組、HF 模型 ID 與內建引擎能力中繼資料。"""
    from pipeline import platform_info

    mac_mods = platform_info.engine_runtime_modules("mac")
    assert mac_mods == {
        "cohere": "mlx_audio",
        "breeze": "mlx_whisper",
        "qwen3": "qwen3_asr_mlx",
        "whisper": "mlx_whisper",
    }

    cuda_mods = platform_info.engine_runtime_modules("cuda")
    assert cuda_mods == {"cohere": "transformers", "breeze": "transformers", "qwen3": "transformers"}

    assert platform_info.engine_runtime_modules("cpu") == {}

    mac_ids = platform_info.status_model_ids("mac")
    cuda_ids = platform_info.status_model_ids("cuda")
    assert mac_ids["cohere"] != cuda_ids["cohere"]
    assert mac_ids["breeze"] != cuda_ids["breeze"]
    assert mac_ids["qwen3"] != cuda_ids["qwen3"]
    assert mac_ids["nemotron3"] == cuda_ids["nemotron3"]
    assert mac_ids["pyannote-community-1"] == cuda_ids["pyannote-community-1"]
    assert platform_info.status_model_ids("cpu") == {}

    mac_caps = {item["name"]: item for item in platform_info.builtin_engine_capabilities("mac")}
    assert mac_caps["cohere"]["supports_word_timestamps"] is True
    assert mac_caps["breeze"]["supports_word_timestamps"] is True
    assert mac_caps["qwen3"]["supports_word_timestamps"] is False

    cuda_caps = {item["name"]: item for item in platform_info.builtin_engine_capabilities("cuda")}
    assert cuda_caps["cohere"]["supports_word_timestamps"] is False
    assert cuda_caps["breeze"]["supports_word_timestamps"] is False
    assert cuda_caps["qwen3"]["supports_word_timestamps"] is False

    cpu_caps = {item["name"]: item for item in platform_info.builtin_engine_capabilities("cpu")}
    assert set(cpu_caps) == {"cohere", "breeze", "qwen3"}
    assert cpu_caps["cohere"]["supports_word_timestamps"] is False
    assert cpu_caps["breeze"]["supports_word_timestamps"] is False
    assert cpu_caps["qwen3"]["supports_word_timestamps"] is False


def test_get_system_memory_prefers_psutil_and_falls_back_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """get_system_memory 優先用 psutil；Windows 無 psutil 時退回 GlobalMemoryStatusEx。"""
    from pipeline import platform_info

    # 1. psutil 可用
    fake_psutil = types.SimpleNamespace(
        virtual_memory=lambda: types.SimpleNamespace(total=32 * 1024**3, used=12 * 1024**3),
    )
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    assert platform_info.get_system_memory() == (32 * 1024**3, 12 * 1024**3)

    # 2. Windows 無 psutil → kernel32.GlobalMemoryStatusEx
    real_import = builtins.__import__

    def _no_psutil(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "psutil":
            raise ImportError("no psutil")
        return real_import(name, *args, **kwargs)

    class _FakeGlobalMemoryStatusEx:
        def __init__(self) -> None:
            self.argtypes: Any = None
            self.restype: Any = None

        def __call__(self, ptr: Any) -> int:
            status = ptr._obj
            status.ullTotalPhys = 64 * 1024**3
            status.ullAvailPhys = 24 * 1024**3
            return 1

    fake_fn = _FakeGlobalMemoryStatusEx()
    windll_calls: list[tuple[str, bool]] = []

    def _fake_win_dll(name: str, *, use_last_error: bool = False) -> Any:
        windll_calls.append((name, use_last_error))
        return types.SimpleNamespace(GlobalMemoryStatusEx=fake_fn)

    monkeypatch.delitem(sys.modules, "psutil", raising=False)
    monkeypatch.setattr(builtins, "__import__", _no_psutil)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", _fake_win_dll, raising=False)
    assert platform_info.get_system_memory() == (64 * 1024**3, 40 * 1024**3)
    assert windll_calls == [("kernel32", True)]
    assert fake_fn.argtypes == [ctypes.POINTER(platform_info._MemoryStatusEx)]
    assert fake_fn.restype is ctypes.c_int
