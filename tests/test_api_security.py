"""API 安全边界回归测试。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import fastapi_app

app = fastapi_app.app


class ApiSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def test_only_frontend_directory_is_public(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/frontend/index.html").status_code, 200)
        self.assertEqual(self.client.get("/.env").status_code, 404)
        self.assertEqual(self.client.get("/backend/fastapi_app.py").status_code, 404)
        self.assertEqual(self.client.get("/data/samples/STM32F407.svd.json").status_code, 404)

    def test_unconfigured_cross_origin_request_is_not_allowed(self):
        response = self.client.get(
            "/api/config",
            headers={"Origin": "https://malicious.example"},
        )
        self.assertNotIn("access-control-allow-origin", response.headers)

    def test_sample_data_is_served_through_controlled_api(self):
        response = self.client.get("/api/samples")
        self.assertEqual(response.status_code, 200)
        files = response.json().get("files", [])
        if files:
            path = files[0]["path"]
            self.assertTrue(path.startswith("/api/"))
            self.assertEqual(self.client.get(path).status_code, 200)

    def test_invalid_pdf_signature_is_rejected_as_client_error(self):
        response = self.client.post(
            "/api/upload_pdf",
            files={"file": ("fake.pdf", b"not a pdf", "application/pdf")},
            data={"chip_name": "TEST", "pdf_type": "rm"},
        )
        self.assertEqual(response.status_code, 400)

    def test_parser_rejects_pdf_outside_managed_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            external_pdf = Path(tmp) / "external.pdf"
            external_pdf.write_bytes(b"%PDF-1.4\n")
            response = self.client.post(
                "/api/parse_svd_async",
                json={
                    "pdf_path": str(external_pdf),
                    "mode": "regex",
                    "chip_name": "TEST",
                },
            )
        self.assertEqual(response.status_code, 400)

    def test_knowledge_build_does_not_require_llm_api_key(self):
        engine = SimpleNamespace(
            pdf_index=SimpleNamespace(retriever=SimpleNamespace(documents=[])),
            json_index=SimpleNamespace(retriever=SimpleNamespace(documents=[{"id": "one"}])),
        )
        old_key = fastapi_app.settings.llm.api_key
        old_provider = fastapi_app.settings.llm.provider
        old_model = fastapi_app.settings.llm.model
        try:
            fastapi_app.settings.llm.api_key = ""
            fastapi_app.settings.llm.provider = "deepseek"
            fastapi_app.settings.llm.model = "deepseek-chat"
            with patch("rag.multi_agent_rag.create_multi_agent_engine", return_value=engine):
                response = self.client.post(
                    "/api/agent/build",
                    json={"json_dir": "data/samples", "chip_name": ""},
                )
        finally:
            fastapi_app.settings.llm.api_key = old_key
            fastapi_app.settings.llm.provider = old_provider
            fastapi_app.settings.llm.model = old_model

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["code"], 0)
        self.assertEqual(response.json()["data"]["json_chunks"], 1)


if __name__ == "__main__":
    unittest.main()
