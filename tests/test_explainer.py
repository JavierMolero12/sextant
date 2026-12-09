"""The «Cómo funciona» page: the six steps of the demo, readable without the 3D scene."""

import re

from test_web import make_app, served

STEPS = ["Romper", "Detectar", "Investigar", "Proponer", "Fusionar", "Las cuatro identidades"]
IDENTITIES = ["sextant-readonly", "sextant-ci-plan", "sextant-ci-apply", "sextant-admin"]


async def test_the_page_tells_the_six_steps_in_its_html():
    async with served(make_app()) as client:
        page = await client.get("/como-funciona")

    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    titles = re.findall(r'<h2 class="step-title">(.*?)</h2>', page.text)
    assert [re.sub(r"^\d+\.\s*", "", re.sub(r"<.*?>", "", t)) for t in titles] == STEPS
    for role in IDENTITIES:
        assert role in page.text
    assert "nunca escribe ni fusiona" in page.text


async def test_only_the_explainer_loads_the_3d_library():
    async with served(make_app()) as client:
        report = (await client.get("/")).text
        explainer = (await client.get("/como-funciona")).text
        library = await client.get("/static/vendor/three-0.187.0/three.module.js")
        licence = await client.get("/static/vendor/three-0.187.0/LICENSE")

    assert "vendor/three" not in report
    assert "como-funciona.js" not in report
    assert 'href="/como-funciona"' in report  # linked from the header
    assert "como-funciona.js" in explainer
    assert library.status_code == 200
    assert "MIT License" in licence.text
