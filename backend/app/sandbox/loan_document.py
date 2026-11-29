"""Recognize only byte-exact, bundled synthetic loan documents."""

from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
from shutil import which
import subprocess


@dataclass(frozen=True)
class Fixture:
    id: str
    label: str
    digest: str
    applicant: str
    monthly_income_paise: int

    @property
    def filename(self) -> str:
        return f"demo-income-{self.id}.png"

    @property
    def path(self) -> Path:
        return Path(__file__).with_name("loan_fixtures") / self.filename

    def metadata(self) -> dict:
        return {"id": self.id, "label": self.label, "filename": self.filename}


FIXTURES = {
    row.id: row for row in (
        Fixture("alpha", "Demo Alpha income statement",
                "6333ca0c47edcd41f1e0b6ec58a542cac6e535d546030461d707db7cafecf513", "DEMO ALPHA", 6_500_000),
        Fixture("beta", "Demo Beta income statement",
                "a1051706b18fb182728f3d28a0d97e3442c7cf0ebf02f14e97ab2799e9532fd4", "DEMO BETA", 1_200_000),
    )
}
RECOGNIZED_DOCUMENTS = {row.digest: row for row in FIXTURES.values()}
OCR_FIELDS = re.compile(r"^APPLICANT (DEMO (?:ALPHA|BETA))\s+MONTHLY INCOME INR ([0-9]{1,7})$", re.MULTILINE)


def tesseract_executable() -> str | None:
    executable = which("tesseract")
    if executable is None and os.name == "nt":
        installed = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe"
        if installed.is_file():
            executable = str(installed)
    return executable


def extract_document(data: bytes) -> dict | None:
    fixture = RECOGNIZED_DOCUMENTS.get(sha256(data).hexdigest())
    if fixture is None:
        return None

    # The OCR input is a verified bundled document. Use pipes so there are no temporary image files.
    source = "verified_fixture"
    applicant, income = fixture.applicant, fixture.monthly_income_paise
    if executable := tesseract_executable():
        try:
            result = subprocess.run(
                [executable, "stdin", "stdout", "-l", "eng", "--psm", "6"],
                input=data, capture_output=True, check=True, timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            pass
        else:
            content = "\n".join(result.stdout.decode("utf-8", errors="replace").splitlines())
            fields = OCR_FIELDS.search(content)
            if fields and (fields[1], int(fields[2]) * 100) == (applicant, income):
                applicant, income = fields[1], int(fields[2]) * 100
                source = "local_ocr"
    return {"fixture_id": fixture.id, "applicant": applicant, "monthly_income_paise": income, "source": source}
