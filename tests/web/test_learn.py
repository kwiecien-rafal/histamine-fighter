"""Page tests for the static Learn articles."""

import re

from httpx import AsyncClient


async def test_learn_links_every_article_it_carries(client: AsyncClient) -> None:
    response = await client.get("/learn")

    assert response.status_code == 200
    articles = re.findall(r'<article id="([^"]+)"', response.text)
    assert len(articles) == 4
    for slug in articles:
        assert f'href="#{slug}"' in response.text


async def test_learn_cites_a_source_for_every_article(client: AsyncClient) -> None:
    response = await client.get("/learn")

    assert response.text.count("Sources: ") == response.text.count("<article ")
