from pathlib import Path

import pytest
from ingest.markdown_repo.source import RepoDocsSource

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def checkout() -> Path:
    return FIXTURES / "docs_repo"


@pytest.fixture
def source() -> RepoDocsSource:
    return RepoDocsSource(
        name="example",
        pages_table="example_pages",
        chunks_table="example_chunks",
        content_dir="site/content",
        base_url="https://example.com/docs/",
        exclude=("v[0-9]*/*",),
        strip_order_prefix=True,
        drop_route_groups=True,
        variables=lambda _checkout: {
            "{{product}}": "Example DB",
            "{{install-base}}": "https://example.com/install",
        },
        variables_in_code=True,
        import_aliases={"@partials/": "site/partials/"},
    )
