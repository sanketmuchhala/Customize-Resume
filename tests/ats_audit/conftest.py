import pytest


@pytest.fixture
def pdf_stack():
    """Do not substitute another parser when the specified runtime is absent."""
    pytest.importorskip("pdfminer", reason="Install pdfminer.six to run PDF integration tests")
    pytest.importorskip("pdfplumber", reason="Install pdfplumber to run PDF integration tests")
