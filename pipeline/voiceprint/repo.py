"""本機說話者聲紋資料庫與乾淨音訊片段儲存 Repository（僅 SQLite）。

預設路徑（執行期依當前 HOME 動態解析）：
  - 資料庫：``~/.local/share/meeting-stt/voiceprints.db``
  - 音訊片段：``~/.local/share/meeting-stt/voiceprints/clips/{profile_id}/{sample_id}.wav``
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import struct
import unicodedata
import uuid
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pipeline.voiceprint.extractor import l2_normalize

# ── 常數與預設路徑 ─────────────────────────────────────────────────────────────

VALID_SOURCE_TYPES = frozenset({"enrollment_upload", "job_confirmed"})
VALID_SAMPLE_LANGUAGES = frozenset({"zh", "en", "ja", "unknown"})

_MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def default_voiceprints_db_path() -> Path:
    """回傳本機聲紋 SQLite 資料庫預設路徑（依當前 HOME 動態解析）。"""
    return Path.home() / ".local" / "share" / "meeting-stt" / "voiceprints.db"


def default_voiceprints_clips_dir() -> Path:
    """回傳本機聲紋乾淨音訊片段預設根目錄（依當前 HOME 動態解析）。"""
    return Path.home() / ".local" / "share" / "meeting-stt" / "voiceprints" / "clips"


# ── 資料結構 ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class VoiceprintProfile:
    """人物聲紋名冊主檔。"""

    profile_id: str
    display_name: str
    notes: str
    created_at: str
    updated_at: str
    sample_count: int = 0
    prototype_models: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class VoiceprintSample:
    """單筆乾淨語音樣本。"""

    sample_id: str
    profile_id: str
    source_type: str
    source_job_id: str | None
    source_speaker_label: str | None
    language: str
    duration_sec: float
    clip_path: str
    created_at: str
    embedding_models: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class VoiceprintPrototype:
    """依模型聚合正規化之人物比對原型。"""

    id: int
    profile_id: str
    display_name: str
    embedding_model: str
    embedding_dim: int
    vector: tuple[float, ...]
    sample_count: int
    updated_at: str


@dataclass(frozen=True, slots=True)
class JobSpeakerVoiceprint:
    """單場錄音某個 Speaker Label 的聲紋比對／確認狀態。"""

    job_id: str
    speaker_label: str
    status: str
    matched_profile_id: str | None
    score: float | None
    margin: float | None
    embedding_model: str | None
    candidates: list[dict[str, Any]]
    preview_clip_path: str | None
    confirmed_to_voiceprint: bool
    updated_at: str
    native_model: str | None = None
    native_vector: tuple[float, ...] | None = None


# ── 向量序列化與驗證工具 ──────────────────────────────────────────────────────


def _validate_display_name(display_name: str) -> str:
    if not isinstance(display_name, str):
        raise ValueError("顯示名稱須為字串")
    if any(
        ord(ch) < 0x20 or ord(ch) == 0x7F or unicodedata.category(ch).startswith("C")
        for ch in display_name
    ):
        raise ValueError("顯示名稱不可包含控制字元")
    cleaned = display_name.strip()
    if not cleaned:
        raise ValueError("顯示名稱不可為空")
    if len(cleaned) > 100:
        raise ValueError("顯示名稱長度不可超過 100 個字元")
    return cleaned


def validate_safe_identifier(value: str, label: str) -> str:
    """驗證識別碼為非空字串且不含路徑穿越或分隔字元。"""
    if not isinstance(value, str):
        raise ValueError(f"非法的 {label}：{value!r}")
    cleaned = value.strip()
    if (
        not cleaned
        or cleaned == "."
        or "/" in value
        or "\\" in value
        or ".." in value
        or "\x00" in value
    ):
        raise ValueError(f"非法的 {label}：{value!r}")
    return cleaned


def _pack_vector(vector: Sequence[float]) -> tuple[int, bytes]:
    normed = l2_normalize(vector)
    return len(normed), struct.pack(f"<{len(normed)}f", *normed)


def _unpack_vector(blob: bytes, dim: int) -> tuple[float, ...]:
    expected_bytes = dim * 4
    if len(blob) != expected_bytes:
        raise ValueError(
            f"向量二進位長度不符：預期 {expected_bytes} bytes，實際 {len(blob)} bytes"
        )
    return struct.unpack(f"<{dim}f", blob)


# ── Migration 執行器 ──────────────────────────────────────────────────────────


def _split_sql(sql: str) -> list[str]:
    return [s.strip() for s in sql.split(";") if s.strip()]


def _run_migrations_sqlite(conn: sqlite3.Connection, migration_dir: Path) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )
    conn.commit()
    applied: set[str] = {
        row[0] for row in conn.execute("SELECT version FROM schema_migrations")
    }
    for sql_file in sorted(migration_dir.glob("*.sql")):
        version = sql_file.name
        if version in applied:
            continue
        sql_text = sql_file.read_text(encoding="utf-8")
        for stmt in _split_sql(sql_text):
            conn.execute(stmt)
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version) VALUES (?)",
            (version,),
        )
    conn.commit()


# ── VoiceprintRepo 抽象介面 ───────────────────────────────────────────────────


class VoiceprintRepo(ABC):
    """本機說話者聲紋資料庫存取介面。"""

    @property
    @abstractmethod
    def clips_dir(self) -> Path:
        """乾淨語音片段儲存根目錄。"""

    @abstractmethod
    def sample_clip_path(self, profile_id: str, sample_id: str) -> Path:
        """回傳指定樣本於受管理目錄內的預期 `.wav` 絕對路徑。"""

    @abstractmethod
    def resolve_sample_clip_path(self, sample: VoiceprintSample) -> Path:
        """解析樣本音訊絕對路徑並驗證位於受管理 `clips_dir` 之內。"""

    @abstractmethod
    def create_profile(
        self,
        display_name: str,
        notes: str = "",
        *,
        profile_id: str | None = None,
    ) -> VoiceprintProfile:
        """建立人物 Profile。"""

    @abstractmethod
    def get_profile(self, profile_id: str) -> VoiceprintProfile | None:
        """依 ID 查詢單一人物 Profile。"""

    @abstractmethod
    def list_profiles(self) -> list[VoiceprintProfile]:
        """列出全部人物 Profile（含樣本數與可用模型清單）。"""

    @abstractmethod
    def update_profile(
        self,
        profile_id: str,
        *,
        display_name: str | None = None,
        notes: str | None = None,
    ) -> VoiceprintProfile | None:
        """更新人物顯示名稱與備註；找不到時回傳 None。"""

    @abstractmethod
    def delete_profile(self, profile_id: str) -> bool:
        """永久刪除人物 Profile：清除資料庫紀錄、任務映射參照與磁碟 `clips/{profile_id}/`。"""

    @abstractmethod
    def add_sample(
        self,
        *,
        profile_id: str,
        source_type: str,
        duration_sec: float,
        clip_path: str | Path,
        embeddings: Mapping[str, Sequence[float]] | None = None,
        language: str = "unknown",
        source_job_id: str | None = None,
        source_speaker_label: str | None = None,
        sample_id: str | None = None,
    ) -> VoiceprintSample:
        """新增乾淨語音樣本與對應向量，並依模型重算人物原型。"""

    @abstractmethod
    def get_sample(self, sample_id: str) -> VoiceprintSample | None:
        """依 ID 查詢單筆語音樣本。"""

    @abstractmethod
    def list_samples(self, profile_id: str) -> list[VoiceprintSample]:
        """列出指定人物的全部語音樣本。"""

    @abstractmethod
    def list_all_samples(self) -> list[VoiceprintSample]:
        """列出聲紋庫內全部語音樣本。"""

    @abstractmethod
    def delete_sample(self, sample_id: str) -> bool:
        """刪除單筆語音樣本：刪除資料庫紀錄、磁碟 `.wav` 檔並重算所屬原型。"""

    @abstractmethod
    def upsert_sample_embedding(
        self,
        sample_id: str,
        embedding_model: str,
        vector: Sequence[float],
        *,
        recompute: bool = True,
    ) -> None:
        """寫入或更新單筆樣本於指定模型下的向量。"""

    @abstractmethod
    def recompute_prototype(
        self, profile_id: str, embedding_model: str
    ) -> VoiceprintPrototype | None:
        """重新計算指定人物與模型的 L2 正規化平均原型；無剩餘樣本時刪除原型。"""

    @abstractmethod
    def recompute_all_prototypes(self) -> int:
        """重算庫內所有人物與模型組合之原型，回傳最新有效原型總數。"""

    @abstractmethod
    def get_prototype(
        self, profile_id: str, embedding_model: str
    ) -> VoiceprintPrototype | None:
        """查詢指定人物與模型的原型向量。"""

    @abstractmethod
    def list_prototypes(
        self,
        *,
        embedding_model: str | None = None,
        profile_id: str | None = None,
    ) -> list[VoiceprintPrototype]:
        """列出比對原型（可依模型或人物篩選）。"""

    @abstractmethod
    def upsert_job_speaker_voiceprint(
        self,
        *,
        job_id: str,
        speaker_label: str,
        status: str,
        matched_profile_id: str | None = None,
        score: float | None = None,
        margin: float | None = None,
        embedding_model: str | None = None,
        candidates: Sequence[Mapping[str, Any]] | None = None,
        preview_clip_path: str | None = None,
        confirmed_to_voiceprint: bool = False,
        native_model: str | None = None,
        native_vector: Sequence[float] | None = None,
    ) -> JobSpeakerVoiceprint:
        """寫入或更新單場錄音指定說話者標籤之聲紋比對／確認狀態。"""

    @abstractmethod
    def get_job_speaker_voiceprint(
        self, job_id: str, speaker_label: str
    ) -> JobSpeakerVoiceprint | None:
        """查詢任務內單一說話者標籤之聲紋狀態。"""

    @abstractmethod
    def list_job_speaker_voiceprints(self, job_id: str) -> list[JobSpeakerVoiceprint]:
        """列出指定任務的全部說話者聲紋狀態。"""

    @abstractmethod
    def delete_job_speaker_voiceprints(self, job_id: str) -> int:
        """移除指定任務在 ``job_speaker_voiceprints`` 的狀態紀錄，回傳刪除筆數。"""

    @abstractmethod
    def close(self) -> None:
        """關閉資料庫連線。"""


# ── SQLite 實作 ───────────────────────────────────────────────────────────────


class _SqliteVoiceprintRepo(VoiceprintRepo):
    """SQLite 後端之本機聲紋 Repository。"""

    def __init__(self, db_path: str, clips_dir: Path) -> None:
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._clips_dir = clips_dir.resolve()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        _run_migrations_sqlite(self._conn, _MIGRATIONS_DIR)

    @property
    def clips_dir(self) -> Path:
        return self._clips_dir

    def sample_clip_path(self, profile_id: str, sample_id: str) -> Path:
        pid = validate_safe_identifier(profile_id, "profile_id")
        sid = validate_safe_identifier(sample_id, "sample_id")
        return self._clips_dir / pid / f"{sid}.wav"

    def resolve_sample_clip_path(self, sample: VoiceprintSample) -> Path:
        raw = Path(sample.clip_path)
        candidate = raw if raw.is_absolute() else (self._clips_dir / raw)
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self._clips_dir):
            raise ValueError(f"不允許存取受管理目錄以外的音訊路徑：{sample.clip_path}")
        return resolved

    def _normalize_stored_clip_path(self, clip_path: str | Path) -> str:
        raw = Path(clip_path)
        candidate = raw if raw.is_absolute() else (self._clips_dir / raw)
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self._clips_dir):
            raise ValueError(f"樣本音訊必須位於受管理目錄內：{clip_path}")
        return resolved.relative_to(self._clips_dir).as_posix()

    def create_profile(
        self,
        display_name: str,
        notes: str = "",
        *,
        profile_id: str | None = None,
    ) -> VoiceprintProfile:
        cleaned_name = _validate_display_name(display_name)
        pid = validate_safe_identifier(profile_id or str(uuid.uuid4()), "profile_id")
        cleaned_notes = (notes or "").strip()
        self._conn.execute(
            """
            INSERT INTO voiceprint_profiles (profile_id, display_name, notes)
            VALUES (?, ?, ?)
            """,
            (pid, cleaned_name, cleaned_notes),
        )
        self._conn.commit()
        created = self.get_profile(pid)
        assert created is not None
        return created

    def get_profile(self, profile_id: str) -> VoiceprintProfile | None:
        row = self._conn.execute(
            "SELECT * FROM voiceprint_profiles WHERE profile_id=?",
            (profile_id,),
        ).fetchone()
        if row is None:
            return None
        return self._hydrate_profile(row)

    def list_profiles(self) -> list[VoiceprintProfile]:
        rows = self._conn.execute(
            "SELECT * FROM voiceprint_profiles ORDER BY updated_at DESC, rowid DESC"
        ).fetchall()
        return [self._hydrate_profile(r) for r in rows]

    def _hydrate_profile(self, row: sqlite3.Row) -> VoiceprintProfile:
        pid = row["profile_id"]
        sample_count = int(
            self._conn.execute(
                "SELECT COUNT(*) FROM voiceprint_samples WHERE profile_id=?",
                (pid,),
            ).fetchone()[0]
        )
        proto_rows = self._conn.execute(
            "SELECT embedding_model FROM voiceprint_prototypes "
            "WHERE profile_id=? ORDER BY embedding_model ASC",
            (pid,),
        ).fetchall()
        return VoiceprintProfile(
            profile_id=pid,
            display_name=row["display_name"],
            notes=row["notes"] or "",
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            sample_count=sample_count,
            prototype_models=[str(r["embedding_model"]) for r in proto_rows],
        )

    def update_profile(
        self,
        profile_id: str,
        *,
        display_name: str | None = None,
        notes: str | None = None,
    ) -> VoiceprintProfile | None:
        existing = self.get_profile(profile_id)
        if existing is None:
            return None
        next_name = (
            _validate_display_name(display_name)
            if display_name is not None
            else existing.display_name
        )
        next_notes = existing.notes if notes is None else notes.strip()
        self._conn.execute(
            """
            UPDATE voiceprint_profiles
               SET display_name=?,
                   notes=?,
                   updated_at=CURRENT_TIMESTAMP
             WHERE profile_id=?
            """,
            (next_name, next_notes, profile_id),
        )
        self._conn.commit()
        return self.get_profile(profile_id)

    def delete_profile(self, profile_id: str) -> bool:
        existing = self.get_profile(profile_id)
        if existing is None:
            return False

        samples = self.list_samples(profile_id)
        try:
            # 清理任務聲紋映射參照（保留 preview_clip_path 供任務重新指定其他人物）
            self._conn.execute(
                """
                UPDATE job_speaker_voiceprints
                   SET matched_profile_id=NULL,
                       status='unknown_no_profiles',
                       score=NULL,
                       margin=NULL,
                       confirmed_to_voiceprint=0,
                       updated_at=CURRENT_TIMESTAMP
                 WHERE matched_profile_id=?
                """,
                (profile_id,),
            )
            self._strip_profile_from_job_candidates(profile_id)
            self._conn.execute(
                "DELETE FROM voiceprint_profiles WHERE profile_id=?",
                (profile_id,),
            )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

        # 徹底銷毀磁碟上該人物之專屬音訊目錄與所有樣本檔
        for sample in samples:
            try:
                self.resolve_sample_clip_path(sample).unlink(missing_ok=True)
            except ValueError:
                pass
        try:
            pid = validate_safe_identifier(profile_id, "profile_id")
            profile_dir = (self._clips_dir / pid).resolve()
            if profile_dir.is_relative_to(self._clips_dir) and profile_dir.exists():
                shutil.rmtree(profile_dir, ignore_errors=True)
        except ValueError:
            pass
        return True

    def _strip_profile_from_job_candidates(self, profile_id: str) -> None:
        rows = self._conn.execute(
            "SELECT job_id, speaker_label, candidates_json FROM job_speaker_voiceprints"
        ).fetchall()
        for row in rows:
            raw = row["candidates_json"] or "[]"
            try:
                parsed = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(parsed, list):
                continue
            filtered = [
                item
                for item in parsed
                if not (isinstance(item, dict) and item.get("profile_id") == profile_id)
            ]
            if len(filtered) != len(parsed):
                self._conn.execute(
                    """
                    UPDATE job_speaker_voiceprints
                       SET candidates_json=?,
                           updated_at=CURRENT_TIMESTAMP
                     WHERE job_id=? AND speaker_label=?
                    """,
                    (
                        json.dumps(filtered, ensure_ascii=False),
                        row["job_id"],
                        row["speaker_label"],
                    ),
                )

    def add_sample(
        self,
        *,
        profile_id: str,
        source_type: str,
        duration_sec: float,
        clip_path: str | Path,
        embeddings: Mapping[str, Sequence[float]] | None = None,
        language: str = "unknown",
        source_job_id: str | None = None,
        source_speaker_label: str | None = None,
        sample_id: str | None = None,
    ) -> VoiceprintSample:
        if self.get_profile(profile_id) is None:
            raise ValueError(f"找不到聲紋人物：{profile_id}")
        if source_type not in VALID_SOURCE_TYPES:
            raise ValueError(f"不支援的樣本來源類型：{source_type!r}")
        lang = (language or "unknown").strip().lower()
        if lang not in VALID_SAMPLE_LANGUAGES:
            raise ValueError(f"不支援的樣本語言標記：{language!r}")
        if duration_sec <= 0:
            raise ValueError("樣本音訊秒數必須大於 0")

        sid = validate_safe_identifier(sample_id or str(uuid.uuid4()), "sample_id")
        rel_clip_path = self._normalize_stored_clip_path(clip_path)

        models_to_recompute: list[str] = []
        try:
            self._conn.execute(
                """
                INSERT INTO voiceprint_samples
                    (sample_id, profile_id, source_type, source_job_id,
                     source_speaker_label, language, duration_sec, clip_path)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    profile_id,
                    source_type,
                    source_job_id,
                    source_speaker_label,
                    lang,
                    float(duration_sec),
                    rel_clip_path,
                ),
            )
            if embeddings:
                for model_name, vector in embeddings.items():
                    dim, blob = _pack_vector(vector)
                    self._conn.execute(
                        """
                        INSERT INTO voiceprint_embeddings
                            (sample_id, embedding_model, embedding_dim, vector)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(sample_id, embedding_model) DO UPDATE
                            SET embedding_dim=excluded.embedding_dim,
                                vector=excluded.vector,
                                created_at=CURRENT_TIMESTAMP
                        """,
                        (sid, model_name, dim, blob),
                    )
                    models_to_recompute.append(model_name)

            for model_name in models_to_recompute:
                self._recompute_prototype_in_tx(profile_id, model_name)

            self._conn.execute(
                "UPDATE voiceprint_profiles SET updated_at=CURRENT_TIMESTAMP WHERE profile_id=?",
                (profile_id,),
            )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

        created = self.get_sample(sid)
        assert created is not None
        return created

    def get_sample(self, sample_id: str) -> VoiceprintSample | None:
        row = self._conn.execute(
            "SELECT * FROM voiceprint_samples WHERE sample_id=?",
            (sample_id,),
        ).fetchone()
        if row is None:
            return None
        return self._hydrate_sample(row)

    def list_samples(self, profile_id: str) -> list[VoiceprintSample]:
        rows = self._conn.execute(
            "SELECT * FROM voiceprint_samples WHERE profile_id=? "
            "ORDER BY created_at DESC, rowid DESC",
            (profile_id,),
        ).fetchall()
        return [self._hydrate_sample(r) for r in rows]

    def list_all_samples(self) -> list[VoiceprintSample]:
        rows = self._conn.execute(
            "SELECT * FROM voiceprint_samples ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
        return [self._hydrate_sample(r) for r in rows]

    def _hydrate_sample(self, row: sqlite3.Row) -> VoiceprintSample:
        sid = row["sample_id"]
        emb_rows = self._conn.execute(
            "SELECT embedding_model FROM voiceprint_embeddings "
            "WHERE sample_id=? ORDER BY embedding_model ASC",
            (sid,),
        ).fetchall()
        return VoiceprintSample(
            sample_id=sid,
            profile_id=row["profile_id"],
            source_type=row["source_type"],
            source_job_id=row["source_job_id"],
            source_speaker_label=row["source_speaker_label"],
            language=row["language"],
            duration_sec=float(row["duration_sec"]),
            clip_path=row["clip_path"],
            created_at=str(row["created_at"]),
            embedding_models=[str(r["embedding_model"]) for r in emb_rows],
        )

    def delete_sample(self, sample_id: str) -> bool:
        sample = self.get_sample(sample_id)
        if sample is None:
            return False

        affected_models = set(sample.embedding_models)
        proto_rows = self._conn.execute(
            "SELECT embedding_model FROM voiceprint_prototypes WHERE profile_id=?",
            (sample.profile_id,),
        ).fetchall()
        affected_models.update(str(r["embedding_model"]) for r in proto_rows)

        try:
            self._conn.execute(
                "DELETE FROM voiceprint_samples WHERE sample_id=?",
                (sample_id,),
            )
            for model_name in sorted(affected_models):
                self._recompute_prototype_in_tx(sample.profile_id, model_name)
            self._conn.execute(
                "UPDATE voiceprint_profiles SET updated_at=CURRENT_TIMESTAMP WHERE profile_id=?",
                (sample.profile_id,),
            )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

        try:
            self.resolve_sample_clip_path(sample).unlink(missing_ok=True)
        except ValueError:
            pass
        return True

    def upsert_sample_embedding(
        self,
        sample_id: str,
        embedding_model: str,
        vector: Sequence[float],
        *,
        recompute: bool = True,
    ) -> None:
        sample = self.get_sample(sample_id)
        if sample is None:
            raise ValueError(f"找不到語音樣本：{sample_id}")
        dim, blob = _pack_vector(vector)
        try:
            self._conn.execute(
                """
                INSERT INTO voiceprint_embeddings
                    (sample_id, embedding_model, embedding_dim, vector)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(sample_id, embedding_model) DO UPDATE
                    SET embedding_dim=excluded.embedding_dim,
                        vector=excluded.vector,
                        created_at=CURRENT_TIMESTAMP
                """,
                (sample_id, embedding_model, dim, blob),
            )
            if recompute:
                self._recompute_prototype_in_tx(sample.profile_id, embedding_model)
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def recompute_prototype(
        self, profile_id: str, embedding_model: str
    ) -> VoiceprintPrototype | None:
        try:
            self._recompute_prototype_in_tx(profile_id, embedding_model)
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return self.get_prototype(profile_id, embedding_model)

    def recompute_all_prototypes(self) -> int:
        pairs = self._conn.execute(
            """
            SELECT DISTINCT s.profile_id, e.embedding_model
              FROM voiceprint_embeddings e
              JOIN voiceprint_samples s ON s.sample_id = e.sample_id
            UNION
            SELECT profile_id, embedding_model FROM voiceprint_prototypes
            """
        ).fetchall()
        try:
            for row in pairs:
                self._recompute_prototype_in_tx(row[0], row[1])
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        count = self._conn.execute("SELECT COUNT(*) FROM voiceprint_prototypes").fetchone()[0]
        return int(count)

    def _recompute_prototype_in_tx(self, profile_id: str, embedding_model: str) -> None:
        rows = self._conn.execute(
            """
            SELECT e.embedding_dim, e.vector
              FROM voiceprint_embeddings e
              JOIN voiceprint_samples s ON s.sample_id = e.sample_id
             WHERE s.profile_id=? AND e.embedding_model=?
            """,
            (profile_id, embedding_model),
        ).fetchall()
        if not rows:
            self._conn.execute(
                "DELETE FROM voiceprint_prototypes WHERE profile_id=? AND embedding_model=?",
                (profile_id, embedding_model),
            )
            return

        dim = int(rows[0]["embedding_dim"])
        accum = [0.0] * dim
        for row in rows:
            row_dim = int(row["embedding_dim"])
            if row_dim != dim:
                raise ValueError(
                    f"原型重算向量維度不一致（{embedding_model}：{row_dim} != {dim}）"
                )
            vec = _unpack_vector(bytes(row["vector"]), dim)
            for idx, val in enumerate(vec):
                accum[idx] += val

        n = len(rows)
        mean_vec = [v / n for v in accum]
        proto_dim, proto_blob = _pack_vector(mean_vec)
        self._conn.execute(
            """
            INSERT INTO voiceprint_prototypes
                (profile_id, embedding_model, embedding_dim, vector, sample_count)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(profile_id, embedding_model) DO UPDATE
                SET embedding_dim=excluded.embedding_dim,
                    vector=excluded.vector,
                    sample_count=excluded.sample_count,
                    updated_at=CURRENT_TIMESTAMP
            """,
            (profile_id, embedding_model, proto_dim, proto_blob, n),
        )

    def get_prototype(
        self, profile_id: str, embedding_model: str
    ) -> VoiceprintPrototype | None:
        row = self._conn.execute(
            """
            SELECT pt.*, p.display_name
              FROM voiceprint_prototypes pt
              JOIN voiceprint_profiles p ON p.profile_id = pt.profile_id
             WHERE pt.profile_id=? AND pt.embedding_model=?
            """,
            (profile_id, embedding_model),
        ).fetchone()
        return _row_to_prototype(row) if row else None

    def list_prototypes(
        self,
        *,
        embedding_model: str | None = None,
        profile_id: str | None = None,
    ) -> list[VoiceprintPrototype]:
        clauses: list[str] = []
        params: list[Any] = []
        if embedding_model is not None:
            clauses.append("pt.embedding_model=?")
            params.append(embedding_model)
        if profile_id is not None:
            clauses.append("pt.profile_id=?")
            params.append(profile_id)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self._conn.execute(
            f"""
            SELECT pt.*, p.display_name
              FROM voiceprint_prototypes pt
              JOIN voiceprint_profiles p ON p.profile_id = pt.profile_id
              {where}
             ORDER BY pt.profile_id ASC, pt.embedding_model ASC
            """,
            params,
        ).fetchall()
        return [_row_to_prototype(r) for r in rows]

    def upsert_job_speaker_voiceprint(
        self,
        *,
        job_id: str,
        speaker_label: str,
        status: str,
        matched_profile_id: str | None = None,
        score: float | None = None,
        margin: float | None = None,
        embedding_model: str | None = None,
        candidates: Sequence[Mapping[str, Any]] | None = None,
        preview_clip_path: str | None = None,
        confirmed_to_voiceprint: bool = False,
        native_model: str | None = None,
        native_vector: Sequence[float] | None = None,
    ) -> JobSpeakerVoiceprint:
        cand_json = json.dumps(list(candidates or []), ensure_ascii=False)
        stored_native_model: str | None = None
        native_dim: int | None = None
        native_blob: bytes | None = None
        if native_vector is not None:
            cleaned_native_model = (native_model or "").strip()
            if not cleaned_native_model:
                raise ValueError("提供 native_vector 時必須指定 native_model")
            stored_native_model = cleaned_native_model
            native_dim, native_blob = _pack_vector(native_vector)

        self._conn.execute(
            """
            INSERT INTO job_speaker_voiceprints
                (job_id, speaker_label, status, matched_profile_id, score, margin,
                 embedding_model, candidates_json, preview_clip_path, confirmed_to_voiceprint,
                 native_model, native_dim, native_vector)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id, speaker_label) DO UPDATE
                SET status=excluded.status,
                    matched_profile_id=excluded.matched_profile_id,
                    score=excluded.score,
                    margin=excluded.margin,
                    embedding_model=excluded.embedding_model,
                    candidates_json=excluded.candidates_json,
                    preview_clip_path=COALESCE(excluded.preview_clip_path, job_speaker_voiceprints.preview_clip_path),
                    confirmed_to_voiceprint=excluded.confirmed_to_voiceprint,
                    native_model=COALESCE(excluded.native_model, job_speaker_voiceprints.native_model),
                    native_dim=COALESCE(excluded.native_dim, job_speaker_voiceprints.native_dim),
                    native_vector=COALESCE(excluded.native_vector, job_speaker_voiceprints.native_vector),
                    updated_at=CURRENT_TIMESTAMP
            """,
            (
                job_id,
                speaker_label,
                status,
                matched_profile_id,
                float(score) if score is not None else None,
                float(margin) if margin is not None else None,
                embedding_model,
                cand_json,
                preview_clip_path,
                1 if confirmed_to_voiceprint else 0,
                stored_native_model,
                native_dim,
                native_blob,
            ),
        )
        self._conn.commit()
        item = self.get_job_speaker_voiceprint(job_id, speaker_label)
        assert item is not None
        return item

    def get_job_speaker_voiceprint(
        self, job_id: str, speaker_label: str
    ) -> JobSpeakerVoiceprint | None:
        row = self._conn.execute(
            "SELECT * FROM job_speaker_voiceprints WHERE job_id=? AND speaker_label=?",
            (job_id, speaker_label),
        ).fetchone()
        return _row_to_job_speaker(row) if row else None

    def list_job_speaker_voiceprints(self, job_id: str) -> list[JobSpeakerVoiceprint]:
        rows = self._conn.execute(
            "SELECT * FROM job_speaker_voiceprints WHERE job_id=? ORDER BY speaker_label ASC",
            (job_id,),
        ).fetchall()
        return [_row_to_job_speaker(r) for r in rows]

    def delete_job_speaker_voiceprints(self, job_id: str) -> int:
        cur = self._conn.execute(
            "DELETE FROM job_speaker_voiceprints WHERE job_id=?",
            (job_id,),
        )
        self._conn.commit()
        return int(cur.rowcount)

    def close(self) -> None:
        self._conn.close()


# ── 工廠與轉換輔助 ────────────────────────────────────────────────────────────


def open_voiceprint_repo(
    url: str | None = None,
    *,
    clips_dir: Path | str | None = None,
) -> VoiceprintRepo:
    """依連線字串開啟本機聲紋 Repository（僅支援 SQLite）。"""
    resolved_url = url or f"sqlite:///{default_voiceprints_db_path()}"
    if not resolved_url.startswith("sqlite:///"):
        raise ValueError(
            f"聲紋資料庫僅支援本機 SQLite：{resolved_url!r}。請使用 sqlite:///path"
        )
    from pipeline.glossary.repo import sqlite_db_path_from_url  # noqa: PLC0415

    db_path = sqlite_db_path_from_url(resolved_url)
    clips_path = Path(clips_dir) if clips_dir is not None else default_voiceprints_clips_dir()
    return _SqliteVoiceprintRepo(db_path, clips_path)


def _row_to_prototype(row: sqlite3.Row) -> VoiceprintPrototype:
    dim = int(row["embedding_dim"])
    vec = _unpack_vector(bytes(row["vector"]), dim)
    return VoiceprintPrototype(
        id=int(row["id"]),
        profile_id=row["profile_id"],
        display_name=row["display_name"],
        embedding_model=row["embedding_model"],
        embedding_dim=dim,
        vector=vec,
        sample_count=int(row["sample_count"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_job_speaker(row: sqlite3.Row) -> JobSpeakerVoiceprint:
    raw_cand = row["candidates_json"] or "[]"
    try:
        candidates = json.loads(raw_cand)
        if not isinstance(candidates, list):
            candidates = []
    except (json.JSONDecodeError, ValueError):
        candidates = []

    native_model: str | None = None
    native_vector: tuple[float, ...] | None = None
    row_keys = row.keys()
    if (
        "native_model" in row_keys
        and "native_dim" in row_keys
        and "native_vector" in row_keys
        and row["native_model"] is not None
        and row["native_dim"] is not None
        and row["native_vector"] is not None
    ):
        native_model = str(row["native_model"])
        native_vector = _unpack_vector(bytes(row["native_vector"]), int(row["native_dim"]))

    return JobSpeakerVoiceprint(
        job_id=row["job_id"],
        speaker_label=row["speaker_label"],
        status=row["status"],
        matched_profile_id=row["matched_profile_id"],
        score=float(row["score"]) if row["score"] is not None else None,
        margin=float(row["margin"]) if row["margin"] is not None else None,
        embedding_model=row["embedding_model"],
        candidates=candidates,
        preview_clip_path=row["preview_clip_path"],
        confirmed_to_voiceprint=bool(row["confirmed_to_voiceprint"]),
        updated_at=str(row["updated_at"]),
        native_model=native_model,
        native_vector=native_vector,
    )
