"""The files that carry CloudVision into the company's closed network cannot drift from the code.

Nothing here builds an image or starts a container: it reads the Dockerfile, the compose file, the
settings template and the guide, and checks the few facts that were each wrong once or that a
release can silently forget:

* one version everywhere (the application, the image, the compose default, the guide's file names),
* every line of the settings template names a real setting, so a renamed setting cannot leave the
  operator writing a line the application ignores,
* the template asks for what the company must write before the first sync,
* the image holds every folder the code reads at run time.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app import __version__
from app.core.config import Settings
from app.core.paths import REPO_ROOT

DOCKERFILE = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
COMPOSE = (REPO_ROOT / "docker-compose.company.yml").read_text(encoding="utf-8")
TEMPLATE = (REPO_ROOT / "docker" / "company.env.example").read_text(encoding="utf-8")
GUIDE = (REPO_ROOT / "docs" / "operations" / "COMPANY_DOCKER.he.md").read_text(encoding="utf-8")
DOCKERIGNORE = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")

#: Read by docker-compose itself (to build the database and the address), or by the TLS library of
#: the runtime (SSL_CERT_FILE: the company's own certificate authority), not by the application.
COMPOSE_LEVEL = {
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "POSTGRES_USER",
    "CLOUDVISION_BIND",
    "CLOUDVISION_PORT",
    "CLOUDVISION_IMAGE",
    "FORWARDED_ALLOW_IPS",
    "API_WORKERS",
    "SSL_CERT_FILE",
}

#: What the code looks for in the repository only on a developer's machine: the process records, the
#: tests, and the `.env` file (in the image the settings arrive as environment variables).
DEVELOPER_ONLY = {".runtime", "tests", ".env"}


class TestOneVersion:
    def test_the_image_the_compose_default_and_the_application_say_the_same(self) -> None:
        dockerfile = re.search(r"^ARG CLOUDVISION_VERSION=(\S+)$", DOCKERFILE, re.MULTILINE)
        compose = re.search(r"cloudvision:([0-9][^}\s]*)\}", COMPOSE)

        assert dockerfile is not None and compose is not None
        assert dockerfile.group(1) == compose.group(1) == __version__ == Settings().app_version

    def test_the_guide_names_the_file_of_that_version(self) -> None:
        assert f"cloudvision-{__version__}.tar.gz" in GUIDE
        assert GUIDE.count(f"cloudvision-{__version__}.tar.gz") == GUIDE.count("cloudvision-0.")

    def test_the_build_comment_in_the_dockerfile_says_that_version_too(self) -> None:
        assert f"docker build -t cloudvision:{__version__} ." in DOCKERFILE


class TestTheSettingsTemplate:
    NAMES = re.findall(r"^#?\s*([A-Z][A-Z0-9_]{2,})=", TEMPLATE, re.MULTILINE)

    def test_every_line_names_a_setting_the_application_reads(self) -> None:
        known = {name.upper() for name in Settings.model_fields}

        unknown = sorted(set(self.NAMES) - known - COMPOSE_LEVEL)

        assert unknown == [], f"not a setting of the application: {unknown}"

    @pytest.mark.parametrize(
        "name",
        [
            "DEPLOYMENT_PROFILE",
            "FRONTEND_ORIGIN",
            "POSTGRES_PASSWORD",
            "SERVICENOW_URL",
            "SERVICENOW_USERNAME",
            "SERVICENOW_PASSWORD",
            "FIRST_RESPONSE_SLA_SYS_IDS",
        ],
    )
    def test_it_asks_for_what_the_company_must_write(self, name: str) -> None:
        assert name in self.NAMES

    def test_it_is_the_company_profile_and_holds_no_secret(self) -> None:
        assert re.search(r"^DEPLOYMENT_PROFILE=company$", TEMPLATE, re.MULTILINE)
        for name in re.findall(
            r"^([A-Z_]*(?:PASSWORD|TOKEN|API_KEY))=(.*)$", TEMPLATE, re.MULTILINE
        ):
            assert name[1].strip() == "", f"{name[0]} is written in the template"

    def test_the_template_as_it_ships_is_a_configuration_the_application_starts_with(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Every empty line in it is what an operator leaves when they have no answer yet. The
        # container read exactly these values the first time it started, and stopped on one of them
        # (EMBEDDING_DIMENSION=) before the migration could run.
        written = dict(re.findall(r"^([A-Z][A-Z0-9_]+)=(.*)$", TEMPLATE, re.MULTILINE))
        for name, value in written.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@db:5432/cloudvision")

        settings = Settings(_env_file=None)  # type: ignore[call-arg]

        assert settings.deployment_profile.value == "company"
        assert settings.embedding_dimension is None
        assert settings.first_response_sla_ids == ()

    def test_the_compose_file_builds_the_database_address_itself(self) -> None:
        assert "DATABASE_URL" not in re.findall(r"^#?\s*([A-Z_]+)=", TEMPLATE, re.MULTILINE)
        assert "DATABASE_URL: postgresql+psycopg://" in COMPOSE


class TestTheCompanysCertificateAuthority:
    """The company's own authority reaches the containers by one folder and one setting.

    The AI gateway answers with a certificate the company issued, and the TLS library of the image
    trusts only the public authorities it carries unless SSL_CERT_FILE names a file. The folder is
    mounted for every service of the image; the setting stays off until the operator writes it.
    """

    MOUNT = re.search(r"^\s*- \./ca:/etc/cloudvision/ca:(\S+)$", COMPOSE, re.MULTILINE)

    def test_one_read_only_folder_is_shared_with_every_service_of_the_image(self) -> None:
        assert self.MOUNT is not None, "the compose file no longer mounts ./ca"
        # Read only, and a shared SELinux label: three containers mount it, and a capital "Z"
        # would hand the folder to the last one that starts and take it from the others.
        assert set(self.MOUNT.group(1).split(",")) == {"ro", "z"}
        # It sits in the block every service inherits, above `services:`, not in one service.
        inherited = re.split(r"^services:", COMPOSE, maxsplit=1, flags=re.MULTILINE)[0]
        assert self.MOUNT.group(0) in inherited

    def test_the_template_names_a_file_inside_that_folder_and_keeps_it_off(self) -> None:
        off = re.search(r"^# SSL_CERT_FILE=(\S+)$", TEMPLATE, re.MULTILINE)

        assert off is not None
        assert off.group(1) == "/etc/cloudvision/ca/company-ca.pem"
        # An empty SSL_CERT_FILE is not "no file": the TLS library would try to load it.
        assert not re.search(r"^SSL_CERT_FILE=", TEMPLATE, re.MULTILINE)

    def test_the_guide_says_the_same_folder_and_file(self) -> None:
        assert "SSL_CERT_FILE=/etc/cloudvision/ca/company-ca.pem" in GUIDE
        assert "ca/company-ca.pem" in GUIDE
        assert "mkdir -p ca" in GUIDE


class TestTheImageHoldsWhatTheCodeReads:
    def test_every_top_level_folder_the_code_reads_is_copied_into_the_image(self) -> None:
        read = set()
        for path in (REPO_ROOT / "backend" / "app").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            read.update(re.findall(r'REPO_ROOT\s*/\s*"([A-Za-z_.-]+)"', text))
            read.update(re.findall(r'parents\[4\]\s*/\s*"([A-Za-z_.-]+)"', text))
        copied = set(re.findall(r"^COPY (?:--\S+ )*([A-Za-z_.-]+)/", DOCKERFILE, re.MULTILINE))

        missing = sorted(read - copied - DEVELOPER_ONLY)

        assert read, "the scan found nothing: the pattern no longer matches the code"
        assert missing == [], (
            f"the code reads these folders and the image does not hold them: {missing}"
        )

    def test_the_discovery_folder_survives_the_dockerignore(self) -> None:
        # `docs/*` is excluded and `!docs/servicenow` takes it back: the order is the meaning.
        lines = [line.strip() for line in DOCKERIGNORE.splitlines()]
        assert lines.index("docs/*") < lines.index("!docs/servicenow")

    def test_the_image_never_receives_a_secret_or_a_chat(self) -> None:
        for pattern in (".env", ".env.*", ".runtime/", "input-export/*"):
            assert pattern in {line.strip() for line in DOCKERIGNORE.splitlines()}

    def test_the_files_the_dockerfile_copies_exist(self) -> None:
        for source in re.findall(r"^COPY (?:--\S+ )*(\S+?)/? \S+", DOCKERFILE, re.MULTILINE):
            if source.startswith("/") or source == "docker/entrypoint.sh":
                continue
            assert (REPO_ROOT / source).exists(), source
        assert Path(REPO_ROOT / "docker" / "entrypoint.sh").exists()
