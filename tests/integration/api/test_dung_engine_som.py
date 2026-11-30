"""
Brain vừa khởi động phải nói đúng ở `/health` khi model nằm ở máy chủ vLLM: trước đây `engine_ready` là `false` và `text_backend` là `null`
cho tới lời gọi AI đầu tiên, nên giao diện khoá chat theo `engine_ready` (Body#44) thì không ai gửi được câu đầu, và thăm dò model chưa chạy.
Cấu hình nạp model trong tiến trình vẫn phải nạp lười.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api import dependencies as deps
from src.api.main import app
from src.core.engine import ModelEngine


@pytest.fixture
def brain_moi(monkeypatch):
    """Runtime như lúc tiến trình vừa chạy; model không bao giờ được nạp trong test."""
    for ten in ("engine", "manager", "coder", "memory", "kb", "vision", "engine_error", "kb_error", "vision_error"):
        monkeypatch.setattr(deps.runtime, ten, None, raising=False)
    monkeypatch.setattr(ModelEngine, "_instance", None)
    monkeypatch.setattr(deps, "API_AUTH_TOKEN", "mot-token")
    monkeypatch.setenv("LLM_PROBE_INTERVAL_S", "0")
    for ten in ("VLLM_BASE_URL", "VLLM_VISION_BASE_URL", "VLLM_N8N_BASE_URL"):
        monkeypatch.delenv(ten, raising=False)

    def cam_nap(self) -> None:
        raise AssertionError("không được nạp model trong tiến trình lúc khởi động")

    monkeypatch.setattr(ModelEngine, "_nap_text_trong_tien_trinh", cam_nap)
    monkeypatch.setattr(ModelEngine, "_nap_vision_trong_tien_trinh", cam_nap)
    return monkeypatch


def _khoi_dong() -> dict:
    with TestClient(app) as c:                    # vào `with` mới chạy lifespan
        return c.get("/health").json()


@pytest.mark.parametrize("env, vision", [("SERVER", ""), ("SERVER", "http://127.0.0.1:9"), ("GPU", "http://127.0.0.1:9")])
def test_model_o_may_chu_vllm_thi_health_dung_ngay_tu_dau(brain_moi, env, vision):
    brain_moi.setenv("ENV", env)
    brain_moi.setenv("VLLM_BASE_URL", "http://127.0.0.1:9")
    if vision:
        brain_moi.setenv("VLLM_VISION_BASE_URL", vision)
    h = _khoi_dong()
    assert h["engine_ready"] is True and h["text_backend"] == "server"
    assert h["engine_error"] is None
    # Chỉ dựng máy khách: manager, kho tri thức vẫn nạp lười.
    assert deps.runtime.manager is None and deps.runtime.kb is None


@pytest.mark.parametrize("env, url", [
    ("LOCAL", ""),                              # máy dev: giữ nạp lười, chat trả câu giả
    ("GPU", ""),                                # nạp text trong tiến trình: mất hàng phút, không làm lúc khởi động
    ("GPU", "http://127.0.0.1:9"),              # text ở vLLM nhưng vision nạp trong tiến trình
    ("LOKAL", ""),
])
def test_cau_hinh_khac_van_nap_luoi(brain_moi, env, url):
    brain_moi.setenv("ENV", env)
    if url:
        brain_moi.setenv("VLLM_BASE_URL", url)
    h = _khoi_dong()
    assert h["engine_ready"] is False and h["text_backend"] is None and h["engine_error"] is None
    assert deps.runtime.engine is None


def test_cau_hinh_sai_thi_van_khoi_dong_va_health_noi_ro(brain_moi):
    brain_moi.setenv("ENV", "LOKAL")                           # giá trị ENV lạ, có địa chỉ vLLM
    brain_moi.setenv("VLLM_BASE_URL", "http://127.0.0.1:9")
    h = _khoi_dong()
    assert h["engine_ready"] is False and h["degraded"] is True and "LOKAL" in h["engine_error"]


def test_loi_goi_ai_dau_tien_dung_lai_engine_da_dung(brain_moi):
    brain_moi.setenv("ENV", "SERVER")
    brain_moi.setenv("VLLM_BASE_URL", "http://127.0.0.1:9")
    with TestClient(app):
        som = deps.runtime.engine
        brain_moi.setattr(deps.runtime, "kb", object(), raising=False)         # không nạp bộ nhúng thật
        deps.runtime._nap_text_runtime_dong_bo()
        assert deps.runtime.engine is som and deps.runtime.manager is not None
