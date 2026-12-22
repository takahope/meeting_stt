"""驗證 pyproject.toml 的 Windows／CUDA 選用依賴群組與套件中繼資料解析。"""
from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT_PATH = ROOT / "pyproject.toml"


def _load_pyproject() -> dict:
    with PYPROJECT_PATH.open("rb") as f:
        return tomllib.load(f)


def test_pyproject_defines_cuda_and_win_cloud_extras() -> None:
    data = _load_pyproject()
    extras = data["project"]["optional-dependencies"]

    expected_cuda = {
        "transformers>=5.27",
        "accelerate>=0.30",
        "soundfile>=0.12",
        "pyannote.audio>=4.2.0",
        "onnxruntime",
        "kaldi-native-fbank",
        "huggingface_hub>=2.6.0",
        "psutil",
    }
    expected_win_cloud = {
        "fastapi>=0.110",
        "uvicorn>=0.29",
        "python-multipart>=0.0.9",
        "google-genai>=1.0",
        "httpx>=0.27",
        "pypandoc_binary>=1.13",
        "psutil",
    }

    assert "cuda" in extras
    assert "win-cloud" in extras
    assert set(extras["cuda"]) == expected_cuda
    assert set(extras["win-cloud"]) == expected_win_cloud
    # PyTorch CUDA wheel 需依使用者本機 CUDA 版本另裝，不可寫死在 cuda extra 內
    assert not any(dep.lower().startswith(("torch", "torchaudio")) for dep in extras["cuda"])
    # win-cloud 必須保持零 PyTorch / CUDA 依賴
    assert not any(dep.lower().startswith(("torch", "torchaudio", "mlx")) for dep in extras["win-cloud"])


def test_pyproject_preserves_existing_extras() -> None:
    data = _load_pyproject()
    extras = data["project"]["optional-dependencies"]

    assert extras["mac"] == [
        "mlx>=0.32.5",
        "mlx-whisper>=0.4.3",
        "mlx-audio>=0.6.10",
        "qwen3-asr-mlx>=0.3.0",
        "torch>=2.15.0",
        "torchaudio>=2.11.0",
        "transformers>=5.27.0",
        "huggingface_hub>=2.6.0",
        "pyannote.audio>=4.2.0",
        "accelerate",
        "soundfile",
        "onnxruntime",
        "kaldi-native-fbank",
    ]
    assert extras["colab"] == [
        "transformers>=5.27",
        "accelerate>=0.30",
        "soundfile>=0.12",
        "fastapi>=0.110",
        "uvicorn>=0.29",
        "python-multipart>=0.0.9",
        "pyannote.audio>=4.0",
        "numpy<2.5",
    ]
    assert extras["serve"] == [
        "fastapi>=0.110",
        "uvicorn>=0.29",
        "python-multipart>=0.0.9",
    ]
    assert extras["dev"] == [
        "pytest>=8",
        "fastapi>=0.110",
        "httpx>=0.27",
        "python-multipart>=0.0.9",
        "pyyaml>=6.0",
    ]


def test_pyproject_metadata_requirements_parseable() -> None:
    from packaging.requirements import Requirement

    data = _load_pyproject()
    extras = data["project"]["optional-dependencies"]
    for group in ("cuda", "win-cloud"):
        for spec in extras[group]:
            req = Requirement(spec)
            assert req.name


def test_windows_setup_guide_exists_and_covers_key_sections() -> None:
    guide = ROOT / "docs" / "notes" / "windows-setup.md"
    assert guide.is_file()
    text = guide.read_text(encoding="utf-8")
    for keyword in (
        "winget install Gyan.FFmpeg",
        "apt install -y ffmpeg",
        "cu124",
        "cu126",
        "cu128",
        "llama-server.exe",
        'correction_reasoning_effort = "none"',
        "correction_thinking = false",
        "~/.config/meeting-stt",
        "~/.local/share/meeting-stt",
        "sqlite:///C:/",
        "secrets.toml",
        "icacls",
        "meeting_pipeline.py",
        "meeting serve",
        "/studio/system",
    ):
        assert keyword in text, f"缺少關鍵內容：{keyword}"
