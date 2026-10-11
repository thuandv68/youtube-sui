"""Client gọi Codex CLI (`codex exec`) làm AI engine thay thế cho OpenAI API."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path

from PySide6.QtCore import QProcess

from features.footage.ai.types import AIEngineError, AIEngineResult
from app.paths import ai_codex_tmp_dir


class CodexCliError(AIEngineError):
    """Lỗi khi gọi Codex CLI."""


AI_SELECTION_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {"id": {"type": "string"}},
    "required": ["id"],
    "additionalProperties": False,
}

DEFAULT_CODEX_EXEC_TIMEOUT_MS = 120_000


def resolve_codex_cli_path() -> str | None:
    """Tìm `codex` trong PATH hoặc bản đi kèm extension OpenAI trên macOS.

    App mở từ Finder thường không nhận PATH của terminal, trong khi VS Code/Codex
    vẫn đã được cài. Cho phép override rõ ràng bằng CODEX_CLI trước khi fallback.
    """
    override = str(os.environ.get("CODEX_CLI") or "").strip()
    if override and Path(override).is_file():
        return override

    on_path = shutil.which("codex")
    if on_path:
        return on_path

    if sys.platform == "darwin":
        architecture_names = ("macos-aarch64", "macos-x86_64")
        extension_root = Path.home() / ".vscode" / "extensions"
        candidates: list[Path] = []
        for architecture in architecture_names:
            candidates.extend(extension_root.glob(f"openai.chatgpt-*/bin/{architecture}/codex"))
        for candidate in sorted(candidates, reverse=True):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


def codex_home_dir() -> Path:
    """Thư mục cấu hình/cache của Codex CLI (mặc định `~/.codex`)."""
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def build_codex_process(args: list[str], parent=None) -> QProcess | None:
    """Tạo sẵn QProcess gọi `codex <args>`, trả None nếu không tìm thấy CLI."""
    codex_path = resolve_codex_cli_path()
    if not codex_path:
        return None
    process = QProcess(parent)
    process.setProgram(codex_path)
    process.setArguments(args)
    process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
    # os.devnull ("nul") không tương thích với QFile-based redirection của Qt trên Windows;
    # QProcess.nullDevice() trả đúng device path (\\.\NUL) dùng được cho setStandardInputFile.
    process.setStandardInputFile(QProcess.nullDevice())
    return process


def check_codex_login_status(timeout_ms: int = 8000) -> str:
    """Kiểm tra trạng thái đăng nhập Codex CLI: 'logged_in' | 'logged_out' | 'unknown'."""
    process = build_codex_process(["login", "status"])
    if process is None:
        return "unknown"

    process.start()
    if not process.waitForStarted(5000):
        return "unknown"
    if not process.waitForFinished(timeout_ms):
        process.kill()
        process.waitForFinished(2000)
        return "unknown"

    stdout = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace")
    stderr = bytes(process.readAllStandardError()).decode("utf-8", errors="replace")
    combined = f"{stdout}\n{stderr}".lower()
    if "not logged in" in combined:
        return "logged_out"
    if "logged in" in combined:
        return "logged_in"
    return "logged_out" if process.exitCode() == 0 else "unknown"


class CodexCliClient:
    """Client nhỏ gọi `codex exec` để chọn candidate, dùng phiên đăng nhập ChatGPT có sẵn."""

    def __init__(self, timeout_ms: int = DEFAULT_CODEX_EXEC_TIMEOUT_MS) -> None:
        self.timeout_ms = timeout_ms

    def create_text_response(
        self,
        prompt: str,
        model: str,
        reasoning_effort: str,
        session_id: str = "",
    ) -> AIEngineResult:
        """Chạy `codex exec` (hoặc `codex exec resume <session_id>`) với output schema ép JSON.

        Nếu `session_id` rỗng, tạo phiên mới và giữ lại (không dùng `--ephemeral`) để có thể
        resume ở các lần gọi sau cho cùng 1 CSV. Nếu resume thất bại (session cũ không còn),
        tự động fallback tạo phiên mới thay vì làm hỏng cả row.
        """
        if not resolve_codex_cli_path():
            raise CodexCliError("Không tìm thấy Codex CLI (`codex`) trong PATH. Hãy cài đặt và đăng nhập trước.")

        schema_path = _ensure_schema_file()
        output_path = ai_codex_tmp_dir() / f"selection_{uuid.uuid4().hex}.json"
        args = self._build_exec_args(prompt, model, reasoning_effort, session_id, schema_path, output_path)

        process = build_codex_process(args)
        if process is None:
            raise CodexCliError("Không tìm thấy Codex CLI (`codex`) trong PATH. Hãy cài đặt và đăng nhập trước.")

        process.start()
        if not process.waitForStarted(5000):
            raise CodexCliError("Không khởi động được Codex CLI.")

        finished = process.waitForFinished(self.timeout_ms)
        stdout = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace")
        stderr = bytes(process.readAllStandardError()).decode("utf-8", errors="replace")
        if not finished:
            process.kill()
            process.waitForFinished(3000)
            raise CodexCliError(f"Codex CLI timeout sau {self.timeout_ms // 1000} giây.")

        exit_code = process.exitCode()
        if exit_code != 0:
            if session_id:
                # Resume có thể lỗi nếu session cũ không còn (bị dọn/hỏng) -> thử lại với phiên mới.
                return self.create_text_response(prompt, model, reasoning_effort, session_id="")
            raise CodexCliError(f"Codex CLI lỗi (exit={exit_code}): {_tail(stderr) or _tail(stdout)}")

        if not output_path.is_file():
            raise CodexCliError(f"Codex CLI không tạo file kết quả. {_tail(stdout)} {_tail(stderr)}".strip())

        try:
            raw_text = output_path.read_text(encoding="utf-8").strip()
        finally:
            try:
                output_path.unlink(missing_ok=True)
            except OSError:
                pass

        if not raw_text:
            raise CodexCliError("Codex CLI trả về file kết quả rỗng.")
        try:
            json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise CodexCliError(f"Codex CLI trả về JSON không hợp lệ: {raw_text[:180]}") from exc

        resolved_session_id = _extract_thread_id(stdout) or session_id
        return AIEngineResult(
            text=raw_text,
            usage=_extract_usage(stdout),
            raw={"stdout": stdout},
            session_id=resolved_session_id,
        )

    @staticmethod
    def _build_exec_args(
        prompt: str,
        model: str,
        reasoning_effort: str,
        session_id: str,
        schema_path: Path,
        output_path: Path,
    ) -> list[str]:
        prefix = ["exec", "resume", session_id] if session_id else ["exec"]
        # `codex exec resume` không hỗ trợ --sandbox: policy đã cố định từ lúc tạo session.
        sandbox_args = [] if session_id else ["--sandbox", "read-only"]
        return [
            *prefix,
            "-m",
            model,
            "-c",
            f"model_reasoning_effort={reasoning_effort}",
            *sandbox_args,
            "--skip-git-repo-check",
            "--json",
            "--output-schema",
            str(schema_path),
            "-o",
            str(output_path),
            prompt,
        ]


def _ensure_schema_file() -> Path:
    path = ai_codex_tmp_dir() / "selection_schema.json"
    path.write_text(json.dumps(AI_SELECTION_OUTPUT_SCHEMA, ensure_ascii=False), encoding="utf-8")
    return path


def _tail(text: str, lines: int = 8) -> str:
    parts = [line for line in text.strip().splitlines() if line.strip()]
    return "\n".join(parts[-lines:])


def _extract_thread_id(stdout: str) -> str:
    """Lấy thread_id từ event `thread.started` trong stream --json (JSONL)."""
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "thread.started":
            return str(event.get("thread_id") or "").strip()
    return ""


def _extract_usage(stdout: str) -> dict:
    match = re.search(r"tokens used\s*\n\s*([\d,]+)", stdout, re.IGNORECASE)
    if not match:
        return {}
    try:
        return {"total_tokens": int(match.group(1).replace(",", ""))}
    except ValueError:
        return {}
