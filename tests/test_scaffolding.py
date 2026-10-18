import os
from pathlib import Path
import unittest
import yaml


REPO_ROOT = Path(__file__).parent.parent


class TestScaffolding(unittest.TestCase):
    def test_requirements_file_exists_and_complete(self):
        req_file = REPO_ROOT / "mcp" / "requirements.txt"
        self.assertTrue(req_file.is_file(), f"Requirements file missing at {req_file}")

        content = req_file.read_text()
        required_deps = [
            "fastapi>=0.110.0",
            "uvicorn>=0.28.0",
            "mcp>=1.0.0",
            "PyJWT[crypto]>=2.9.0",
            "psycopg2-binary>=2.9.9",
            "requests>=2.28.2",
            "httpx>=0.27.0",
            "pytest>=8.0.0",
            "pytest-asyncio>=0.23.0",
        ]
        for dep in required_deps:
            self.assertIn(dep, content, f"Missing expected dependency {dep} in requirements.txt")

    def test_dockerfile_structure(self):
        dockerfile = REPO_ROOT / "mcp" / "Dockerfile"
        self.assertTrue(dockerfile.is_file(), f"Dockerfile missing at {dockerfile}")

        content = dockerfile.read_text()
        self.assertIn("FROM python:3.11-slim", content)
        self.assertIn("WORKDIR /app", content)
        self.assertIn("COPY requirements.txt .", content)
        self.assertIn("RUN pip install --no-cache-dir -r requirements.txt", content)
        self.assertIn("COPY . .", content)
        self.assertIn("EXPOSE 8001 8002", content)
        self.assertIn('CMD ["python", "main.py"]', content)

    def test_docker_compose_mcp_service(self):
        compose_path = REPO_ROOT / "docker-compose.yml"
        self.assertTrue(compose_path.is_file(), f"docker-compose.yml missing at {compose_path}")

        with open(compose_path, "r", encoding="utf-8") as f:
            compose_data = yaml.safe_load(f)

        services = compose_data.get("services", {})
        self.assertIn("mcp", services, "mcp service not found in docker-compose.yml")

        mcp = services["mcp"]
        self.assertEqual(mcp.get("build"), "./mcp")

        ports = [str(p) for p in mcp.get("ports", [])]
        self.assertIn("8001:8001", ports)
        self.assertIn("8002:8002", ports)

        env = mcp.get("environment", {})
        self.assertEqual(env.get("DB_HOST"), "db")
        self.assertEqual(str(env.get("DB_PORT")), "5432")
        self.assertEqual(env.get("DB_NAME"), "sewasetu")
        self.assertEqual(env.get("DB_USER"), "sewasetu")
        self.assertEqual(env.get("DB_PASSWORD"), "sewasetu123")
        self.assertEqual(env.get("PORTAL_URL"), "http://app:8000")
        self.assertEqual(env.get("PUBLIC_BASE_URL"), "${PUBLIC_BASE_URL:-http://localhost:8000}")
        self.assertEqual(env.get("UPLOAD_DIR"), "/var/sewasetu/uploads")

        depends_on = mcp.get("depends_on", [])
        self.assertIn("db", depends_on)
        self.assertIn("app", depends_on)

        volumes = mcp.get("volumes", [])
        self.assertIn("uploads:/var/sewasetu/uploads", volumes)

        # Verify existing services are preserved
        self.assertIn("db", services)
        self.assertIn("app", services)
        self.assertIn("scheduler", services)
        self.assertIn("smsgw", services)


if __name__ == "__main__":
    unittest.main()

