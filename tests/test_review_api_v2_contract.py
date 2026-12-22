"""審閱 API v2 工單 06：OpenAPI 3.1 契約同步、全端點 Bearer 認證與 Schema 完整性測試。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest


_REPO_ROOT = Path(__file__).resolve().parent.parent
_OPENAPI_CONTRACT_PATH = _REPO_ROOT / "docs" / "api" / "openapi.json"

_EXPECTED_ENDPOINTS: set[tuple[str, str]] = {
    ("GET", "/health"),
    ("POST", "/api/v1/jobs"),
    # Ticket 41：音訊上傳
    ("POST", "/api/v1/recordings"),
    ("DELETE", "/api/v1/jobs/{job_id}/audio"),
    # Ticket 65：逐段審閱錄音串流與短效存取票券
    ("GET", "/api/v1/jobs/{job_id}/audio"),
    ("POST", "/api/v1/jobs/{job_id}/audio-token"),
    ("GET", "/api/v1/jobs"),
    ("GET", "/api/v1/jobs/{job_id}"),
    ("DELETE", "/api/v1/jobs/{job_id}"),
    ("POST", "/api/v1/jobs/batch-delete"),
    ("POST", "/api/v1/jobs/{job_id}/rerun"),
    ("POST", "/api/v1/jobs/{job_id}/cancel"),
    ("POST", "/api/v1/jobs/{job_id}/summarize"),
    ("POST", "/api/v1/jobs/{job_id}/summarize/cancel"),
    ("GET", "/api/v1/jobs/{job_id}/files/{kind}"),
    ("GET", "/api/v1/jobs/{job_id}/segments"),
    ("PUT", "/api/v1/jobs/{job_id}/final"),
    ("POST", "/api/v1/jobs/{job_id}/eval"),
    ("POST", "/api/v1/jobs/{job_id}/learn-reference"),
    # Ticket 43：說話者重新命名
    ("PUT", "/api/v1/jobs/{job_id}/speakers"),
    ("GET", "/api/v1/glossary/terms"),
    ("POST", "/api/v1/glossary/terms"),
    ("POST", "/api/v1/glossary/terms/{term_id}/aliases"),
    ("GET", "/api/v1/glossary/stats"),
    ("GET", "/api/v1/glossary/domains"),
    ("POST", "/api/v1/glossary/domains"),
    ("PATCH", "/api/v1/glossary/domains/{name}"),
    ("DELETE", "/api/v1/glossary/domains/{name}"),
    ("POST", "/api/v1/glossary/terms/{term_id}/aliases/verify"),
    ("POST", "/api/v1/glossary/terms/{term_id}/aliases/unverify"),
    ("DELETE", "/api/v1/glossary/aliases/{alias_id}"),
    ("PATCH", "/api/v1/glossary/terms/{term_id}/status"),
    ("POST", "/api/v1/glossary/revoke"),
    # Ticket 28：LLM 設定 API
    ("GET", "/api/v1/settings/llm"),
    ("PUT", "/api/v1/settings/llm"),
    ("POST", "/api/v1/settings/llm/models"),
    ("POST", "/api/v1/settings/llm/test"),
    # Ticket 71：ASR 設定 API
    ("GET", "/api/v1/settings/asr"),
    ("PUT", "/api/v1/settings/asr"),
    ("POST", "/api/v1/settings/asr/models"),
    ("POST", "/api/v1/settings/asr/test"),
    # Ticket 39：pipeline 設定 API
    ("GET", "/api/v1/settings/pipeline"),
    ("PUT", "/api/v1/settings/pipeline"),
    # Ticket 44：系統狀態
    ("GET", "/api/v1/system/status"),
    ("POST", "/api/v1/system/llm/{name}/stop"),
    ("POST", "/api/v1/system/llm/{name}/warmup"),
    # Ticket 62：說話者聲紋管理與確認 API
    ("GET", "/api/v1/voiceprints/profiles"),
    ("GET", "/api/v1/voiceprints/profiles/{profile_id}"),
    ("POST", "/api/v1/voiceprints/profiles"),
    ("PATCH", "/api/v1/voiceprints/profiles/{profile_id}"),
    ("DELETE", "/api/v1/voiceprints/profiles/{profile_id}"),
    ("POST", "/api/v1/voiceprints/profiles/{profile_id}/samples"),
    ("POST", "/api/v1/voiceprints/profiles/{profile_id}/samples/from-job"),
    ("GET", "/api/v1/voiceprints/samples/{sample_id}/audio"),
    ("DELETE", "/api/v1/voiceprints/samples/{sample_id}"),
    ("GET", "/api/v1/voiceprints/settings"),
    ("PUT", "/api/v1/voiceprints/settings"),
    ("POST", "/api/v1/voiceprints/test-match"),
    ("POST", "/api/v1/voiceprints/recompute"),
    ("GET", "/api/v1/jobs/{job_id}/speakers/voiceprints"),
    ("GET", "/api/v1/jobs/{job_id}/speakers/{speaker_label}/audio"),
    ("POST", "/api/v1/jobs/{job_id}/speakers/confirm"),
}


@pytest.fixture
def isolated_app(tmp_path: Path):
    """建立完全隔離的 FastAPI 審閱應用實例。"""
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()

    empty_cfg = tmp_path / "empty_config.toml"
    empty_cfg.write_text("", encoding="utf-8")

    return create_app(
        glossary_url=g_url,
        jobs_db_url=j_url,
        config_path=empty_cfg,
        jobs_base_dir=tmp_path / "jobs",
        secrets_path=tmp_path / "secrets.toml",
        voiceprints_db_url=f"sqlite:///{tmp_path / 'voiceprints.db'}",
        voiceprints_clips_dir=tmp_path / "voiceprints" / "clips",
    )


def test_all_json_endpoints_expose_named_openapi_schemas(isolated_app) -> None:
    """所有 JSON 端點（含早期端點 /health、/segments、/final）皆須有具名 Pydantic Schema。"""
    openapi = isolated_app.openapi()
    schemas = openapi["components"]["schemas"]
    paths = openapi["paths"]

    # 1. /health 應有具名回應模型
    health_ref = paths["/health"]["get"]["responses"]["200"]["content"]["application/json"]["schema"].get("$ref")
    assert health_ref == "#/components/schemas/HealthResponse"
    assert "HealthResponse" in schemas

    # 2. GET /api/v1/jobs/{job_id}/segments 應有具名回應模型
    seg_ref = paths["/api/v1/jobs/{job_id}/segments"]["get"]["responses"]["200"]["content"]["application/json"]["schema"].get("$ref")
    assert seg_ref == "#/components/schemas/JobSegmentsResponse"
    assert {"JobSegmentsResponse", "JobSegmentOut", "AppliedCorrectionOut"}.issubset(schemas.keys())

    # 3. PUT /api/v1/jobs/{job_id}/final 應有具名請求與回應模型
    final_op = paths["/api/v1/jobs/{job_id}/final"]["put"]
    final_req_ref = final_op["requestBody"]["content"]["application/json"]["schema"].get("$ref")
    final_res_ref = final_op["responses"]["200"]["content"]["application/json"]["schema"].get("$ref")
    assert final_req_ref == "#/components/schemas/PutJobFinalRequest"
    assert final_res_ref == "#/components/schemas/PutJobFinalResponse"
    assert {"PutJobFinalRequest", "PutJobFinalResponse"}.issubset(schemas.keys())

    # 4. POST /api/v1/jobs/{job_id}/summarize 應有具名請求與回應模型，且 JobOut 含補產欄位
    sum_op = paths["/api/v1/jobs/{job_id}/summarize"]["post"]
    sum_req_schema = sum_op["requestBody"]["content"]["application/json"]["schema"]
    sum_req_ref = sum_req_schema.get("$ref") or next(
        (item.get("$ref") for item in sum_req_schema.get("anyOf", []) if isinstance(item, dict) and "$ref" in item),
        None,
    )
    sum_res_ref = sum_op["responses"]["202"]["content"]["application/json"]["schema"].get("$ref")
    assert sum_req_ref == "#/components/schemas/SummarizeJobRequest"
    assert sum_res_ref == "#/components/schemas/SummarizeJobAcceptedResponse"
    assert {"SummarizeJobRequest", "SummarizeJobAcceptedResponse"}.issubset(schemas.keys())

    job_props = schemas["JobOut"]["properties"]
    assert {
        "summary_status",
        "summary_error",
        "summary_updated_at",
        "summary_queue_position",
        "summary_retry_info",
        "retry_info",
        "can_summarize",
        "summarize_disabled_reason",
    }.issubset(job_props.keys())
    assert {"RetryInfoOut", "CancelSummarizeResponse", "CancelJobResponse"}.issubset(schemas.keys())
    cancel_sum_ref = paths["/api/v1/jobs/{job_id}/summarize/cancel"]["post"]["responses"]["202"]["content"]["application/json"]["schema"].get("$ref")
    assert cancel_sum_ref == "#/components/schemas/CancelSummarizeResponse"
    cancel_job_ref = paths["/api/v1/jobs/{job_id}/cancel"]["post"]["responses"]["202"]["content"]["application/json"]["schema"].get("$ref")
    assert cancel_job_ref == "#/components/schemas/CancelJobResponse"

    # 5. Ticket 53：單筆與批次刪除任務應有具名請求與回應模型
    del_res_ref = paths["/api/v1/jobs/{job_id}"]["delete"]["responses"]["200"]["content"]["application/json"]["schema"].get("$ref")
    assert del_res_ref == "#/components/schemas/DeleteJobResponse"
    batch_op = paths["/api/v1/jobs/batch-delete"]["post"]
    batch_req_ref = batch_op["requestBody"]["content"]["application/json"]["schema"].get("$ref")
    batch_res_ref = batch_op["responses"]["200"]["content"]["application/json"]["schema"].get("$ref")
    assert batch_req_ref == "#/components/schemas/BatchDeleteJobsRequest"
    assert batch_res_ref == "#/components/schemas/BatchDeleteJobsResponse"
    assert {
        "DeleteJobResponse",
        "BatchDeleteJobsRequest",
        "BatchDeleteSkippedItem",
        "BatchDeleteJobsResponse",
    }.issubset(schemas.keys())

    # 6. Ticket 55：ProviderOut 與 PutProviderIn 須包含 llama-server 六項推論與上下文參數
    expected_llama_fields = {
        "temperature",
        "top_p",
        "top_k",
        "min_p",
        "max_tokens",
        "context_size",
    }
    assert expected_llama_fields.issubset(schemas["ProviderOut"]["properties"].keys())
    assert expected_llama_fields.issubset(schemas["PutProviderIn"]["properties"].keys())

    # 7. Ticket 56：PipelineSettingsOut 與 PutPipelineSettingsRequest 含 engine_languages 欄位
    ps_out_props = schemas["PipelineSettingsOut"]["properties"]
    assert {"engine_languages", "effective_engine_languages"}.issubset(ps_out_props.keys())
    ps_put_props = schemas["PutPipelineSettingsRequest"]["properties"]
    assert "engine_languages" in ps_put_props

    # 8. Ticket 57：領域生命週期模型與 PipelineSettingsOut.effective_domain
    assert "effective_domain" in ps_out_props
    assert {
        "GlossaryDomainOut",
        "GlossaryDomainsResponse",
        "CreateGlossaryDomainRequest",
        "UpdateGlossaryDomainRequest",
        "DeleteGlossaryDomainResponse",
    }.issubset(schemas.keys())

    # 9. Ticket 59：三階段任務重跑模型與總結重產欄位
    rerun_op = paths["/api/v1/jobs/{job_id}/rerun"]["post"]
    rerun_req_schema = rerun_op["requestBody"]["content"]["application/json"]["schema"]
    rerun_req_ref = rerun_req_schema.get("$ref") or next(
        (item.get("$ref") for item in rerun_req_schema.get("anyOf", []) if isinstance(item, dict) and "$ref" in item),
        None,
    )
    assert rerun_req_ref == "#/components/schemas/RerunJobRequest"
    assert "RerunJobRequest" in schemas
    assert {"stage", "engines", "timing_engine", "domain", "correction_llm", "summary_llm"}.issubset(
        schemas["RerunJobRequest"]["properties"].keys()
    )
    assert "force" in schemas["SummarizeJobRequest"]["properties"]
    assert {"can_resummarize", "resummarize_disabled_reason"}.issubset(job_props.keys())

    # 10. Ticket 62：聲紋設定與端點具名 Schema + PipelineSettings 同步欄位
    assert {"voiceprint_enabled", "effective_voiceprint_enabled"}.issubset(ps_out_props.keys())
    assert "voiceprint_enabled" in ps_put_props
    assert {
        "VoiceprintSettingsOut",
        "PutVoiceprintSettingsRequest",
        "VoiceprintProfileOut",
        "VoiceprintProfilesResponse",
        "VoiceprintProfileDetailOut",
        "VoiceprintSampleOut",
        "VoiceprintPrototypeSummaryOut",
        "CreateVoiceprintProfileRequest",
        "UpdateVoiceprintProfileRequest",
        "DeleteVoiceprintProfileResponse",
        "UploadVoiceprintSampleResponse",
        "DeleteVoiceprintSampleResponse",
        "ImportJobSampleRequest",
        "VoiceprintCandidateOut",
        "VoiceprintTestMatchResponse",
        "RecomputeVoiceprintsResponse",
        "JobSpeakerVoiceprintOut",
        "JobSpeakersVoiceprintsResponse",
        "ConfirmJobSpeakerItem",
        "ConfirmJobSpeakersRequest",
        "ConfirmJobSpeakersResponse",
    }.issubset(schemas.keys())

    # 11. Ticket 65：JobOut.has_playable_audio 與 AudioTokenResponse 具名 Schema
    assert "has_playable_audio" in job_props
    audio_tok_res_ref = (
        paths["/api/v1/jobs/{job_id}/audio-token"]["post"]["responses"]["200"]["content"]["application/json"]["schema"].get("$ref")
    )
    assert audio_tok_res_ref == "#/components/schemas/AudioTokenResponse"
    assert "AudioTokenResponse" in schemas

    # 12. Ticket 67：說話者代表試聽段落、可入庫資格與可播放錄音狀態欄位
    assert "SpeakerPreviewSegmentOut" in schemas
    assert {"segment_id", "start", "end", "text"}.issubset(
        schemas["SpeakerPreviewSegmentOut"]["properties"].keys()
    )
    assert {"preview_segments", "can_enroll_voiceprint"}.issubset(
        schemas["JobSpeakerVoiceprintOut"]["properties"].keys()
    )
    assert "has_playable_audio" in schemas["JobSpeakersVoiceprintsResponse"]["properties"]

    # 13. Ticket 71 + 雙按鈕改造：LLM／ASR 模型清單與測試端點均使用具名、無明文金鑰的 Schema
    asr_get_ref = paths["/api/v1/settings/asr"]["get"]["responses"]["200"]["content"]["application/json"]["schema"].get("$ref")
    asr_put = paths["/api/v1/settings/asr"]["put"]
    asr_put_req_ref = asr_put["requestBody"]["content"]["application/json"]["schema"].get("$ref")
    asr_models_ref = paths["/api/v1/settings/asr/models"]["post"]["responses"]["200"]["content"]["application/json"]["schema"].get("$ref")
    asr_test_ref = paths["/api/v1/settings/asr/test"]["post"]["responses"]["200"]["content"]["application/json"]["schema"].get("$ref")
    llm_models_ref = paths["/api/v1/settings/llm/models"]["post"]["responses"]["200"]["content"]["application/json"]["schema"].get("$ref")
    assert asr_get_ref == "#/components/schemas/SettingsAsrResponse"
    assert asr_put_req_ref == "#/components/schemas/PutSettingsAsrRequest"
    assert asr_models_ref == "#/components/schemas/ListAsrModelsResponse"
    assert asr_test_ref == "#/components/schemas/TestAsrConnectionResponse"
    assert llm_models_ref == "#/components/schemas/ListLlmModelsResponse"
    assert {
        "SettingsAsrResponse", "PutSettingsAsrRequest", "AsrProviderOut",
        "PutAsrProviderIn", "ListAsrModelsRequest", "ListAsrModelsResponse",
        "TestAsrConnectionRequest", "TestAsrConnectionResponse",
        "ListLlmModelsRequest", "ListLlmModelsResponse",
        "BuiltinAsrEngineOut", "AsrPresetOut",
    }.issubset(schemas.keys())
    assert "api_key" not in schemas["AsrProviderOut"]["properties"]
    assert {"has_api_key", "api_key_masked", "effective_locality"}.issubset(
        schemas["AsrProviderOut"]["properties"].keys()
    )

    # 14. Ticket 07：QueueStatusOut 含 cancelling 計數欄位
    assert {"queued", "running_job_id", "cancelling"}.issubset(
        schemas["QueueStatusOut"]["properties"].keys()
    )


def test_openapi_contract_matches_live_app_and_format(isolated_app) -> None:
    """docs/api/openapi.json 須存在、採決定性排序格式，且與即時 create_app().openapi() 完全一致。"""
    assert _OPENAPI_CONTRACT_PATH.is_file(), f"缺少靜態 OpenAPI 契約檔：{_OPENAPI_CONTRACT_PATH}"

    raw_text = _OPENAPI_CONTRACT_PATH.read_text(encoding="utf-8")
    parsed = json.loads(raw_text)
    live = isolated_app.openapi()

    assert parsed == live
    expected_text = json.dumps(live, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    assert raw_text == expected_text


def test_openapi_contract_contains_all_expected_endpoints(isolated_app) -> None:
    """OpenAPI 規格必須完整涵蓋 61 個 /api/v1 端點與 /health。"""
    live = isolated_app.openapi()
    actual_endpoints: set[tuple[str, str]] = {
        (method.upper(), path)
        for path, methods in live["paths"].items()
        for method in methods
        if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}
    }
    assert actual_endpoints == _EXPECTED_ENDPOINTS


def test_openapi_contract_contains_no_local_machine_paths() -> None:
    """靜態 OpenAPI 契約不可夾帶執行期本機路徑（如 $HOME）。"""
    assert _OPENAPI_CONTRACT_PATH.is_file()
    raw_text = _OPENAPI_CONTRACT_PATH.read_text(encoding="utf-8")
    home_dir = os.path.expanduser("~")
    if home_dir and home_dir != "~":
        assert home_dir not in raw_text
    assert "/Users/" not in raw_text
    assert "/home/" not in raw_text


_API_V1_AUTH_CASES: list[tuple[str, str, str, dict]] = [
    ("POST", "/api/v1/jobs", "/api/v1/jobs", {"files": {"raw_asr": ("raw.json", b"{}", "application/json")}}),
    # Ticket 41：音訊上傳
    ("POST", "/api/v1/recordings", "/api/v1/recordings", {"files": {"audio": ("a.m4a", b"", "audio/mp4")}}),
    ("DELETE", "/api/v1/jobs/{job_id}/audio", "/api/v1/jobs/test-job-id/audio", {}),
    # Ticket 65：逐段審閱錄音串流與短效存取票券
    ("GET", "/api/v1/jobs/{job_id}/audio", "/api/v1/jobs/test-job-id/audio", {}),
    ("POST", "/api/v1/jobs/{job_id}/audio-token", "/api/v1/jobs/test-job-id/audio-token", {}),
    ("GET", "/api/v1/jobs", "/api/v1/jobs", {}),
    ("GET", "/api/v1/jobs/{job_id}", "/api/v1/jobs/test-job-id", {}),
    ("DELETE", "/api/v1/jobs/{job_id}", "/api/v1/jobs/test-job-id", {}),
    ("POST", "/api/v1/jobs/batch-delete", "/api/v1/jobs/batch-delete", {"json": {"job_ids": ["test-job-id"]}}),
    ("POST", "/api/v1/jobs/{job_id}/rerun", "/api/v1/jobs/test-job-id/rerun", {}),
    ("POST", "/api/v1/jobs/{job_id}/cancel", "/api/v1/jobs/test-job-id/cancel", {}),
    ("POST", "/api/v1/jobs/{job_id}/summarize", "/api/v1/jobs/test-job-id/summarize", {}),
    ("POST", "/api/v1/jobs/{job_id}/summarize/cancel", "/api/v1/jobs/test-job-id/summarize/cancel", {}),
    ("GET", "/api/v1/jobs/{job_id}/files/{kind}", "/api/v1/jobs/test-job-id/files/transcript", {}),
    ("GET", "/api/v1/jobs/{job_id}/segments", "/api/v1/jobs/test-job-id/segments", {}),
    ("PUT", "/api/v1/jobs/{job_id}/final", "/api/v1/jobs/test-job-id/final", {"json": {"transcript": "測試文字"}}),
    ("POST", "/api/v1/jobs/{job_id}/eval", "/api/v1/jobs/test-job-id/eval", {"json": {"reference_text": "測試正確稿"}}),
    ("POST", "/api/v1/jobs/{job_id}/learn-reference", "/api/v1/jobs/test-job-id/learn-reference", {"json": {"reference_text": "測試正確稿"}}),
    ("GET", "/api/v1/glossary/terms", "/api/v1/glossary/terms", {}),
    ("POST", "/api/v1/glossary/terms", "/api/v1/glossary/terms", {"json": {"canonical_term": "零信任"}}),
    ("POST", "/api/v1/glossary/terms/{term_id}/aliases", "/api/v1/glossary/terms/1/aliases", {"json": {"alias_text": "靈信任"}}),
    ("GET", "/api/v1/glossary/stats", "/api/v1/glossary/stats", {}),
    ("GET", "/api/v1/glossary/domains", "/api/v1/glossary/domains", {}),
    ("POST", "/api/v1/glossary/domains", "/api/v1/glossary/domains", {"json": {"name": "資安"}}),
    ("PATCH", "/api/v1/glossary/domains/{name}", "/api/v1/glossary/domains/資安", {"json": {"description": "說明"}}),
    ("DELETE", "/api/v1/glossary/domains/{name}", "/api/v1/glossary/domains/資安", {}),
    ("POST", "/api/v1/glossary/terms/{term_id}/aliases/verify", "/api/v1/glossary/terms/1/aliases/verify", {"json": {"alias_text": "靈信任"}}),
    ("POST", "/api/v1/glossary/terms/{term_id}/aliases/unverify", "/api/v1/glossary/terms/1/aliases/unverify", {"json": {"alias_text": "靈信任"}}),
    ("DELETE", "/api/v1/glossary/aliases/{alias_id}", "/api/v1/glossary/aliases/1", {}),
    ("PATCH", "/api/v1/glossary/terms/{term_id}/status", "/api/v1/glossary/terms/1/status", {"json": {"status": "active"}}),
    ("POST", "/api/v1/glossary/revoke", "/api/v1/glossary/revoke", {"json": {"created_by": "tester", "dry_run": True}}),
    # Ticket 28：LLM 設定 API
    ("GET", "/api/v1/settings/llm", "/api/v1/settings/llm", {}),
    ("PUT", "/api/v1/settings/llm", "/api/v1/settings/llm", {"json": {"providers": []}}),
    ("POST", "/api/v1/settings/llm/models", "/api/v1/settings/llm/models", {"json": {"base_url": "http://localhost:1234/v1"}}),
    ("POST", "/api/v1/settings/llm/test", "/api/v1/settings/llm/test", {"json": {"base_url": "http://localhost:1234/v1", "model": "default"}}),
    # Ticket 71：ASR 設定 API
    ("GET", "/api/v1/settings/asr", "/api/v1/settings/asr", {}),
    ("PUT", "/api/v1/settings/asr", "/api/v1/settings/asr", {"json": {"providers": []}}),
    ("POST", "/api/v1/settings/asr/models", "/api/v1/settings/asr/models", {"json": {"name": "test"}}),
    ("POST", "/api/v1/settings/asr/test", "/api/v1/settings/asr/test", {"json": {"name": "test"}}),
    # Ticket 39：pipeline 設定 API
    ("GET", "/api/v1/settings/pipeline", "/api/v1/settings/pipeline", {}),
    ("PUT", "/api/v1/settings/pipeline", "/api/v1/settings/pipeline", {"json": {}}),
    # Ticket 43：說話者重新命名
    ("PUT", "/api/v1/jobs/{job_id}/speakers", "/api/v1/jobs/test-job-id/speakers", {"json": {}}),
    # Ticket 44：系統狀態
    ("GET", "/api/v1/system/status", "/api/v1/system/status", {}),
    ("POST", "/api/v1/system/llm/{name}/stop", "/api/v1/system/llm/myprofile/stop", {}),
    ("POST", "/api/v1/system/llm/{name}/warmup", "/api/v1/system/llm/myprofile/warmup", {}),
    # Ticket 62：說話者聲紋管理與確認 API
    ("GET", "/api/v1/voiceprints/profiles", "/api/v1/voiceprints/profiles", {}),
    ("GET", "/api/v1/voiceprints/profiles/{profile_id}", "/api/v1/voiceprints/profiles/p1", {}),
    ("POST", "/api/v1/voiceprints/profiles", "/api/v1/voiceprints/profiles", {"json": {"display_name": "測試"}}),
    ("PATCH", "/api/v1/voiceprints/profiles/{profile_id}", "/api/v1/voiceprints/profiles/p1", {"json": {"display_name": "測試"}}),
    ("DELETE", "/api/v1/voiceprints/profiles/{profile_id}", "/api/v1/voiceprints/profiles/p1", {}),
    ("POST", "/api/v1/voiceprints/profiles/{profile_id}/samples", "/api/v1/voiceprints/profiles/p1/samples", {"files": {"audio": ("a.wav", b"", "audio/wav")}}),
    ("POST", "/api/v1/voiceprints/profiles/{profile_id}/samples/from-job", "/api/v1/voiceprints/profiles/p1/samples/from-job", {"json": {"job_id": "j1", "speaker_label": "SPEAKER_00"}}),
    ("GET", "/api/v1/voiceprints/samples/{sample_id}/audio", "/api/v1/voiceprints/samples/s1/audio", {}),
    ("DELETE", "/api/v1/voiceprints/samples/{sample_id}", "/api/v1/voiceprints/samples/s1", {}),
    ("GET", "/api/v1/voiceprints/settings", "/api/v1/voiceprints/settings", {}),
    ("PUT", "/api/v1/voiceprints/settings", "/api/v1/voiceprints/settings", {"json": {}}),
    ("POST", "/api/v1/voiceprints/test-match", "/api/v1/voiceprints/test-match", {"files": {"audio": ("a.wav", b"", "audio/wav")}}),
    ("POST", "/api/v1/voiceprints/recompute", "/api/v1/voiceprints/recompute", {}),
    ("GET", "/api/v1/jobs/{job_id}/speakers/voiceprints", "/api/v1/jobs/test-job-id/speakers/voiceprints", {}),
    ("GET", "/api/v1/jobs/{job_id}/speakers/{speaker_label}/audio", "/api/v1/jobs/test-job-id/speakers/SPEAKER_00/audio", {}),
    ("POST", "/api/v1/jobs/{job_id}/speakers/confirm", "/api/v1/jobs/test-job-id/speakers/confirm", {"json": {"speakers": [{"speaker_label": "SPEAKER_00"}]}}),
]


def test_auth_regression_cases_cover_all_api_v1_endpoints(isolated_app) -> None:
    """認證回歸測試清單必須覆蓋 OpenAPI 中全部 61 個 /api/v1/... 端點。"""
    openapi_v1 = {
        (method.upper(), path)
        for path, methods in isolated_app.openapi()["paths"].items()
        if path.startswith("/api/v1/")
        for method in methods
        if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}
    }
    tested_v1 = {(method, template) for method, template, _, _ in _API_V1_AUTH_CASES}
    assert tested_v1 == openapi_v1
    assert len(tested_v1) == 61


@pytest.mark.parametrize(
    ("method", "template", "url_path", "req_kwargs"),
    _API_V1_AUTH_CASES,
    ids=[f"{m} {t}" for m, t, _, _ in _API_V1_AUTH_CASES],
)
def test_all_api_v1_endpoints_require_valid_bearer_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    template: str,
    url_path: str,
    req_kwargs: dict,
) -> None:
    """設定 SERVICE_API_KEY 後，全部 /api/v1/... 端點無 token 或錯誤 token 均回傳 401。"""
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    monkeypatch.setenv("SERVICE_API_KEY", "v2-contract-secret-key")

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    open_job_repo(j_url).close()
    empty_cfg = tmp_path / "empty_config.toml"
    empty_cfg.write_text("", encoding="utf-8")

    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=empty_cfg,
            jobs_base_dir=tmp_path / "jobs",
            secrets_path=tmp_path / "secrets.toml",
            voiceprints_db_url=f"sqlite:///{tmp_path / 'voiceprints.db'}",
            voiceprints_clips_dir=tmp_path / "voiceprints" / "clips",
        )
    )

    # 未帶 Authorization 標頭 → 401
    resp_missing = client.request(method, url_path, **req_kwargs)
    assert resp_missing.status_code == 401, f"{method} {template} 未帶 token 回傳 {resp_missing.status_code}"
    assert resp_missing.headers.get("www-authenticate") == "Bearer"

    # 錯誤 Bearer token → 401
    resp_wrong = client.request(
        method,
        url_path,
        headers={"Authorization": "Bearer wrong-secret-key"},
        **req_kwargs,
    )
    assert resp_wrong.status_code == 401, f"{method} {template} 錯誤 token 回傳 {resp_wrong.status_code}"
    assert resp_wrong.headers.get("www-authenticate") == "Bearer"


def test_health_remains_public_when_service_api_key_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """設定 SERVICE_API_KEY 時，GET /health 不帶 token 仍回傳 200。"""
    from fastapi.testclient import TestClient
    from pipeline.review_api import create_app

    monkeypatch.setenv("SERVICE_API_KEY", "v2-contract-secret-key")
    empty_cfg = tmp_path / "empty_config.toml"
    empty_cfg.write_text("", encoding="utf-8")

    client = TestClient(
        create_app(
            jobs_db_url=f"sqlite:///{tmp_path / 'jobs.db'}",
            config_path=empty_cfg,
            jobs_base_dir=tmp_path / "jobs",
            secrets_path=tmp_path / "secrets.toml",
        )
    )
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

    ok_resp = client.get(
        "/api/v1/jobs",
        headers={"Authorization": "Bearer v2-contract-secret-key"},
    )
    assert ok_resp.status_code == 200


def test_put_job_final_accepts_segments_dict_with_typed_response(tmp_path: Path) -> None:
    """PUT /api/v1/jobs/{job_id}/final 使用 segments 字典並回傳 PutJobFinalResponse 結構。"""
    import uuid
    from fastapi.testclient import TestClient
    from pipeline.glossary.repo import open_glossary_repo, open_job_repo
    from pipeline.review_api import create_app

    g_url = f"sqlite:///{tmp_path / 'glossary.db'}"
    j_url = f"sqlite:///{tmp_path / 'jobs.db'}"
    open_glossary_repo(g_url).close()
    j_repo = open_job_repo(j_url)
    job_id = str(uuid.uuid4())
    j_repo.create_job(job_id, audio_uri="test://audio.m4a")
    j_repo.update_llm_corrected_text(job_id, {"1": "我們確認搜艾西的流程"})
    j_repo.close()

    empty_cfg = tmp_path / "empty_config.toml"
    empty_cfg.write_text("", encoding="utf-8")

    client = TestClient(
        create_app(
            glossary_url=g_url,
            jobs_db_url=j_url,
            config_path=empty_cfg,
            jobs_base_dir=tmp_path / "jobs",
        )
    )
    resp = client.put(
        f"/api/v1/jobs/{job_id}/final",
        json={"segments": {"1": "我們確認SoIC的流程"}},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["job_id"] == job_id
    assert set(body.keys()) == {
        "job_id",
        "transcript_path",
        "added_aliases",
        "new_terms",
        "skipped",
        "exit_code",
        "re_exported_kinds",
        "warnings",
    }
    assert body["exit_code"] == 0
    assert any(a["canonical_term"] == "SoIC" for a in body["added_aliases"])



