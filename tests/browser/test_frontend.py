"""Tests navigateur (Chromium via Playwright) du frontend, contre l'API mockée.

À lancer avec : BROWSER_TESTS=1 python -m pytest tests/browser -q
Ignorés par la CI classique (Playwright non installé, variable absente).
"""

import os
import threading

import pytest

pytest.importorskip("playwright")

if os.getenv("BROWSER_TESTS") != "1":
    pytest.skip("tests navigateur désactivés (BROWSER_TESTS=1 requis)", allow_module_level=True)

from playwright.sync_api import sync_playwright

from tests.browser.mock_server import NODES, create_server, sankey_row
from tests.browser.vision import marker_centers


@pytest.fixture(scope="module")
def base_url():
    server = create_server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch(args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        yield instance
        instance.close()


@pytest.fixture()
def page(browser, base_url):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.goto(base_url)
    page.wait_for_function(
        "window.Plotly && document.getElementById('graph').data && document.getElementById('graph').data.length > 0"
    )
    page.wait_for_selector("#graph canvas", timeout=15000)
    page.wait_for_timeout(1000)
    yield page
    page.close()


def graph_box(page):
    return page.locator("#graph").bounding_box()


def camera_eye(page):
    return page.evaluate("document.getElementById('graph').layout.scene.camera.eye")


def camera_changed(page, before):
    page.wait_for_function(
        """(before) => {
            const eye = document.getElementById('graph').layout.scene.camera.eye;
            return eye.x !== before.x || eye.y !== before.y || eye.z !== before.z;
        }""",
        arg=before,
        timeout=8000,
    )


def test_graph_rotation(page):
    eye_before = camera_eye(page)
    box = graph_box(page)
    center_x = box["x"] + box["width"] / 2
    center_y = box["y"] + box["height"] / 2
    page.mouse.move(center_x, center_y)
    page.wait_for_timeout(300)
    page.mouse.down()
    page.wait_for_timeout(150)
    page.mouse.move(center_x + 140, center_y + 70, steps=15)
    page.wait_for_timeout(150)
    page.mouse.up()
    camera_changed(page, eye_before)


def test_graph_zoom(page):
    eye_before = camera_eye(page)
    box = graph_box(page)
    center_x = box["x"] + box["width"] / 2
    center_y = box["y"] + box["height"] / 2
    page.mouse.move(center_x, center_y)
    page.wait_for_timeout(400)
    page.mouse.wheel(0, -600)
    camera_changed(page, eye_before)


def test_camera_fixed_at_load(page):
    """F2 : la caméra reste fixe au chargement et au changement de vue
    (plus de distance adaptative calculée sur les coordonnées brutes)."""
    eye = camera_eye(page)
    assert eye == {"x": 1.5, "y": 1.5, "z": 1.2}
    page.click("#view-full")
    page.wait_for_timeout(800)
    assert camera_eye(page) == eye


def test_hover_node_with_real_mouse(page):
    """Le picking 3D doit répondre à un vrai survol souris (interactivité du graphe)."""
    page.evaluate("window._hover = 0; document.getElementById('graph').on('plotly_hover', () => window._hover++)")
    box = graph_box(page)
    centers = marker_centers(page.screenshot(clip=box))
    assert centers, "aucun marqueur détecté sur le graphe"
    for center_x, center_y in centers:
        page.mouse.move(box["x"] + center_x, box["y"] + center_y)
        page.wait_for_timeout(250)
        if page.evaluate("window._hover") > 0:
            return
    assert page.evaluate("window._hover") > 0, "le survol d'un nœud doit déclencher plotly_hover"


def test_click_node_opens_panel(page):
    """Câblage clic → panneau. L'émission plotly_click ne se déclenche pas avec les
    événements CDP automatisés (même en headful sous SwiftShader) : on émet l'événement
    comme le fait Plotly pour valider que le panneau s'ouvre avec le bon nœud."""
    page.evaluate(
        "document.getElementById('graph').emit('plotly_click', {points: [{customdata: 'did:plc:alice'}]})"
    )
    page.wait_for_selector("#panel h2")
    panel_text = page.locator("#panel").inner_text()
    assert "Alice Candidate" in panel_text
    assert "Sentiment" in panel_text
    assert "lexique FR" in panel_text
    assert "Influence" in panel_text
    assert "LinkedIn" in panel_text
    assert "Rang PageRank" in panel_text


def test_follows_hidden_by_default_and_toggle(page):
    """F3 : les follows sont masqués par défaut ; la case « Interactions uniquement » les réaffiche."""
    follow_points = "document.getElementById('graph').data.find(t => t.name === 'follow').x.length"
    assert page.evaluate(follow_points) == 0
    page.uncheck("#filter-interactions")
    page.wait_for_timeout(600)
    assert page.evaluate(follow_points) > 0


def test_search_filters_accounts_and_reset(page):
    """F3 : la recherche filtre les comptes affichés ; Réinitialiser restaure la vue."""
    page.fill("#graph-search", "alice")
    page.wait_for_timeout(600)
    assert visible_dids(page) == ["did:plc:alice"]
    page.click("#graph-reset")
    page.wait_for_timeout(600)
    trusted = page.evaluate(
        "graphData.nodes.filter(n => n.role !== 'impersonator' && n.role !== 'non_official').map(n => n.did)"
    )
    assert set(visible_dids(page)) == set(trusted)


def test_seed_labels_and_community_legend(page):
    """F3 : les seeds sont étiquetés et les communautés nommées par leur seed principal."""
    labels = page.evaluate("document.getElementById('graph').data.find(t => t.name === 'comptes').text")
    assert "alice.bsky.social" in labels
    legend = page.locator("#community-legend").inner_text()
    assert "alice.bsky.social" in legend
    assert "bob.bsky.social" in legend


def test_click_shows_neighborhood(page):
    """F3 : cliquer un nœud restreint le graphe à son voisinage d'interactions."""
    page.evaluate(
        "document.getElementById('graph').emit('plotly_click', {points: [{customdata: 'did:plc:alice'}]})"
    )
    page.wait_for_timeout(800)
    assert set(visible_dids(page)) == {"did:plc:alice", "did:plc:carol", "did:plc:dave"}
    assert "alice" in page.locator("#graph-selection").inner_text()


def visible_dids(page):
    return page.evaluate(
        "document.getElementById('graph').data.filter(t => t.customdata).flatMap(t => t.customdata)"
    )


def test_graph_complet_shows_only_trusted_profiles(page):
    trusted = page.evaluate(
        "graphData.nodes.filter(n => n.role !== 'impersonator' && n.role !== 'non_official').map(n => n.did)"
    )
    assert set(visible_dids(page)) == set(trusted)


def test_untrusted_view_shows_full_graph_with_flagged_highlighted(page):
    page.click("#view-untrusted")
    page.wait_for_timeout(600)
    all_dids = page.evaluate("graphData.nodes.map(n => n.did)")
    assert set(visible_dids(page)) == set(all_dids)
    symbols = page.evaluate(
        "document.getElementById('graph').data"
        ".filter(t => t.name === 'impersonators' || t.name === 'non officiel')"
        ".map(t => t.marker.symbol)"
    )
    assert set(symbols) == {"x", "diamond"}


def open_sankey(page):
    page.click("#view-timeline")
    page.wait_for_function(
        "document.getElementById('sankey-chart').data && "
        "document.getElementById('sankey-chart').data[0].type === 'sankey'"
    )


def test_sankey_view(page):
    open_sankey(page)
    expected = sankey_row()
    labels = page.evaluate("document.getElementById('sankey-chart').data[0].node.label")
    assert labels == expected["labels"]
    values = page.evaluate("document.getElementById('sankey-chart').data[0].link.value")
    assert sorted(values) == sorted(link["value"] for link in expected["links"])


def test_sankey_hover_tooltip(page):
    open_sankey(page)
    page.wait_for_selector("#sankey-chart .sankey-link")
    page.locator("#sankey-chart .sankey-link").first.hover()
    page.wait_for_timeout(600)
    tooltip = page.locator("#sankey-tooltip")
    assert tooltip.is_visible()
    text = tooltip.inner_text()
    assert "Posts" in text
    assert "Commentaires" in text
    assert "Reposts" in text


def test_sankey_date_cursor(page):
    open_sankey(page)
    expected_range = sankey_row()["range"]
    assert page.locator("#sankey-from").input_value() == expected_range["min"]
    assert page.locator("#sankey-to").input_value() == expected_range["max"]
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    new_from = "2026-12-25"
    page.evaluate("value => { document.getElementById('sankey-from').value = value; }", new_from)
    page.locator("#sankey-from").dispatch_event("change")
    page.wait_for_timeout(800)
    assert any(f"/api/sankey?from={new_from}" in url for url in requests)
    page.wait_for_function(
        "document.getElementById('sankey-chart').data && document.getElementById('sankey-chart').data[0].type === 'sankey'"
    )
    expected = sankey_row(from_date=new_from, to_date=expected_range["max"])
    values = page.evaluate("document.getElementById('sankey-chart').data[0].link.value")
    assert sorted(values) == sorted(link["value"] for link in expected["links"])
    assert len(values) < len(sankey_row()["links"])


def test_timeline_time_series(page):
    """F4 : l'onglet Timeline expose une vraie série temporelle des contenus par communauté."""
    open_sankey(page)
    page.wait_for_function(
        "document.getElementById('timeline-chart').data && document.getElementById('timeline-chart').data.length > 0"
    )
    names = page.evaluate("document.getElementById('timeline-chart').data.map(t => t.name)")
    assert "alice.bsky.social" in names
    dates = page.evaluate("document.getElementById('timeline-chart').data[0].x")
    assert len(dates) > 1
    totals = page.evaluate("document.getElementById('timeline-chart').data.map(t => t.y.reduce((a, b) => a + b, 0))")
    assert sum(totals) > 0


def test_community_matrix(page):
    """F4 : la matrice communauté × communauté est rendue avec les noms de communautés."""
    open_sankey(page)
    page.wait_for_selector("#community-matrix table")
    text = page.locator("#community-matrix").inner_text()
    assert "alice.bsky.social" in text
    assert "Origine" in text


def test_indicators_view(page):
    page.click("#view-indicators")
    page.wait_for_selector("#indicators .indicator-card")
    cards = page.locator("#indicators .indicator-card").all_text_contents()
    assert any("Nœuds" in card and str(len(NODES)) in card for card in cards)
    assert any("Imposteurs" in card and "2" in card for card in cards)


def test_indicators_detail_F5(page):
    """F5 : indicateurs ventilés, seeds fiables, modularité, sentiment par communauté, dernière collecte."""
    page.click("#view-indicators")
    page.wait_for_selector("#indicators .indicator-card")
    cards = page.locator("#indicators .indicator-card").all_text_contents()
    assert any("Seeds fiables" in card for card in cards)
    assert any("Candidats déclarés couverts" in card for card in cards)
    assert any("Modularité" in card for card in cards)
    assert any("Follows" in card for card in cards)
    assert any("Réponses (réplies)" in card for card in cards)
    text = page.locator("#indicators").inner_text()
    assert "Sentiment par communauté" in text
    assert "Méthode" in text
    assert "Dernière collecte" in text


def test_mobile_column_layout(page):
    """F6 : sous 800 px, la page passe en colonne unique sans débordement horizontal."""
    page.set_viewport_size({"width": 390, "height": 800})
    page.wait_for_timeout(800)
    scroll_width = page.evaluate("document.documentElement.scrollWidth")
    assert scroll_width <= 390, f"débordement horizontal : {scroll_width}px"
    columns = page.evaluate("getComputedStyle(document.querySelector('main')).gridTemplateColumns")
    assert " " not in columns.strip(), f"pas en colonne unique : {columns}"
    graph_box = page.locator("#graph").bounding_box()
    panel_box = page.locator("#panel").bounding_box()
    assert panel_box["y"] >= graph_box["y"] + graph_box["height"] - 5


def test_aria_attributes(page):
    """F6 : rôles d'onglets, aria-selected, aria-live et aria-label présents."""
    assert page.evaluate("document.querySelectorAll('#view-tabs [role=\"tab\"]').length") == 4
    assert page.evaluate("document.querySelectorAll('#view-tabs [role=\"tab\"][aria-selected=\"true\"]').length") == 1
    assert page.locator("#graph-search").get_attribute("aria-label")
    assert page.locator("#graph-selection").get_attribute("aria-live") == "polite"
    assert page.locator("#health").get_attribute("aria-live") == "polite"


def test_accounts_list_sort_search_and_keyboard(page):
    """F6 : liste des comptes triable/cherchable, alternative clavier au graphe."""
    page.click("#accounts-details summary")
    page.wait_for_selector("#accounts-list table tr")
    assert page.locator("#accounts-list table tr").count() > 1
    page.click("#accounts-list th button")
    assert page.locator("#accounts-list th").first.get_attribute("aria-sort") in {"ascending", "descending"}
    page.fill("#graph-search", "alice")
    page.wait_for_timeout(600)
    assert page.locator("#accounts-list table tr").count() == 2
    page.click("#accounts-list .account-link")
    page.wait_for_selector("#panel h2")
    assert "Alice Candidate" in page.locator("#panel").inner_text()


def test_dates_readable_in_panel(page):
    """F6 : les dates des fiches sont lisibles (pas d'ISO brut)."""
    page.evaluate(
        "document.getElementById('graph').emit('plotly_click', {points: [{customdata: 'did:plc:alice'}]})"
    )
    page.wait_for_selector("#panel h2")
    page.evaluate("document.querySelectorAll('#panel details').forEach(detail => { detail.open = true; })")
    panel_text = page.locator("#panel").inner_text()
    assert "2026" in panel_text
    assert "T10:00:00" not in panel_text


def test_nodes_spacing_no_overlap(page):
    positions = page.evaluate("graphData.nodes.map(n => [n.x, n.y, n.z])")
    assert len({tuple(position) for position in positions}) == len(positions), "des nœuds se superposent"
