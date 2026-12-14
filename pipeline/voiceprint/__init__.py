"""說話者聲紋資料庫與雙向量比對引擎。"""

from pipeline.voiceprint.clips import (
    InsufficientCleanSpeechError,
    extract_clean_clip_for_speaker,
    extract_clean_clip_from_upload,
)
from pipeline.voiceprint.extractor import (
    CAMPPLUS_EMBEDDING_DIM,
    CAMPPLUS_HF_REPO_ID,
    CAMPPLUS_MODEL_NAME,
    CAMPPLUS_ONNX_FILENAME,
    PYANNOTE_MODEL_NAME,
    CampplusOnnxExtractor,
    VoiceprintExtractor,
    cosine_similarity,
    l2_normalize,
)
from pipeline.voiceprint.matcher import (
    VoiceprintCandidate,
    VoiceprintMatchResult,
    match_speaker_voiceprint,
)
from pipeline.voiceprint.repo import (
    JobSpeakerVoiceprint,
    VoiceprintProfile,
    VoiceprintPrototype,
    VoiceprintRepo,
    VoiceprintSample,
    default_voiceprints_clips_dir,
    default_voiceprints_db_path,
    open_voiceprint_repo,
    validate_safe_identifier,
)

__all__ = [
    "CAMPPLUS_EMBEDDING_DIM",
    "CAMPPLUS_HF_REPO_ID",
    "CAMPPLUS_MODEL_NAME",
    "CAMPPLUS_ONNX_FILENAME",
    "PYANNOTE_MODEL_NAME",
    "CampplusOnnxExtractor",
    "InsufficientCleanSpeechError",
    "JobSpeakerVoiceprint",
    "VoiceprintCandidate",
    "VoiceprintExtractor",
    "VoiceprintMatchResult",
    "VoiceprintProfile",
    "VoiceprintPrototype",
    "VoiceprintRepo",
    "VoiceprintSample",
    "cosine_similarity",
    "default_voiceprints_clips_dir",
    "default_voiceprints_db_path",
    "extract_clean_clip_for_speaker",
    "extract_clean_clip_from_upload",
    "l2_normalize",
    "match_speaker_voiceprint",
    "open_voiceprint_repo",
    "validate_safe_identifier",
]
