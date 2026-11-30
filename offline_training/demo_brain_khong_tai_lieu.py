"""
Brain cho phiên demo KHÔNG mô hình mở qua đường hầm: đúng `src.api.main:app`, gỡ ba trang tự sinh.

Brain chỉ giữ `/openapi.json`, `/docs`, `/redoc` khi `ENV=LOCAL`, vì coi máy đó không ra Internet; ba trang này không đi qua kiểm token.
Phiên demo không mô hình phải chạy `ENV=LOCAL` (để chat trả câu giả) mà lại mở đường hầm, nên gỡ ở đây. Chỉ làm chặt hơn, không đổi mã Brain.

    uvicorn --factory offline_training.demo_brain_khong_tai_lieu:tao_app
"""

from __future__ import annotations

from typing import Any

TRANG_TAI_LIEU = ("/openapi.json", "/docs", "/redoc")


def tao_app() -> Any:
    from src.api.main import app

    bo = {*TRANG_TAI_LIEU, "/docs/oauth2-redirect"}
    app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", None) not in bo]
    return app
