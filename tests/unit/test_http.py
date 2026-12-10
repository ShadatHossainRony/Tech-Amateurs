"""HTTP surface besides /decide: the landing page and /health."""


async def test_root_shows_the_welcome_page(client):
    r = await client.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    for text in ("Night Watch", "Tech-Amateurs", "RUET CSE FEST 2K27", "Pubali Bank PLC", "Poridhi.io"):
        assert text in r.text


async def test_health_is_unchanged(client):
    r = await client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
