import json
from collections import Counter
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Line3DCollection

from ..storage.db import pg_cursor

ROOT_DIR = Path(__file__).resolve().parents[2]
OUTPUT = str(ROOT_DIR / "docs" / "graph-test.png")
SEED_NAMES = {
    seed["handle"]: seed["name"]
    for seed in json.loads((ROOT_DIR / "seeds.json").read_text(encoding="utf-8"))
}


def main():
    with pg_cursor() as cur:
        cur.execute(
            "SELECT did, handle, display_name, is_seed, community, x, y, z FROM nodes"
        )
        nodes = [
            {
                "did": row[0],
                "handle": row[1],
                "name": row[2],
                "is_seed": row[3],
                "community": row[4] if row[4] is not None else -1,
                "x": row[5] or 0.0,
                "y": row[6] or 0.0,
                "z": row[7] or 0.0,
            }
            for row in cur.fetchall()
        ]
        cur.execute("SELECT source_did, target_did, kind FROM edges")
        edges = [{"source": row[0], "target": row[1], "kind": row[2]} for row in cur.fetchall()]
        cur.execute("SELECT count(*) FROM posts")
        contents = cur.fetchone()[0]

    by_did = {node["did"]: node for node in nodes}
    seeds = [node for node in nodes if node["is_seed"]]
    seed_numbers = {node["did"]: index for index, node in enumerate(seeds, start=1)}
    community_counts = Counter(node["community"] for node in nodes)
    communities = [community for community, _ in community_counts.most_common(10)]
    palette = plt.get_cmap("tab20")
    colors = {community: palette(index % 20) for index, community in enumerate(communities)}

    fig = plt.figure(figsize=(18, 11))
    ax = fig.add_subplot(121, projection="3d")
    ax_info = fig.add_subplot(122)
    ax_info.axis("off")

    edge_styles = {
        "follow": ("#9ca3af", 0.08, 0.20),
        "repost": ("#f59e0b", 0.50, 0.70),
        "reply": ("#38bdf8", 0.55, 0.80),
    }
    for kind, (color, alpha, width) in edge_styles.items():
        segments = []
        for edge in edges:
            if edge["kind"] != kind:
                continue
            source = by_did.get(edge["source"])
            target = by_did.get(edge["target"])
            if not source or not target:
                continue
            segments.append(
                [(source["x"], source["y"], source["z"]), (target["x"], target["y"], target["z"])]
            )
        if segments:
            ax.add_collection3d(
                Line3DCollection(segments, colors=color, linewidths=width, alpha=alpha)
            )

    for community in communities:
        group = [node for node in nodes if node["community"] == community]
        ax.scatter(
            [node["x"] for node in group],
            [node["y"] for node in group],
            [node["z"] for node in group],
            s=18,
            color=colors[community],
            alpha=0.85,
            depthshade=False,
            label=f"Communauté {community} ({len(group)})",
        )

    other_communities = [node for node in nodes if node["community"] not in communities]
    if other_communities:
        ax.scatter(
            [node["x"] for node in other_communities],
            [node["y"] for node in other_communities],
            [node["z"] for node in other_communities],
            s=12,
            color="#6b7280",
            alpha=0.5,
            depthshade=False,
            label=f"Autres communautés ({len(other_communities)})",
        )

    ax.scatter(
        [node["x"] for node in seeds],
        [node["y"] for node in seeds],
        [node["z"] for node in seeds],
        s=140,
        facecolors="none",
        edgecolors="black",
        linewidths=1.6,
        depthshade=False,
        label=f"Seeds ({len(seeds)})",
    )
    for node in seeds:
        ax.text(
            node["x"], node["y"], node["z"], str(seed_numbers[node["did"]]),
            fontsize=8, color="black", ha="center", va="center",
            bbox={"facecolor": "white", "alpha": 0.85, "edgecolor": "black", "pad": 1.0},
        )

    ax.set_axis_off()
    ax.set_box_aspect((1, 1, 1))
    ax.view_init(elev=30, azim=55)
    ax.legend(loc="upper left", fontsize=8, frameon=False)

    fig.suptitle(
        "Bsky FR — Présidentielle 2027\n"
        f"Collecte réelle de test sur 14 jours : {len(seeds)} seeds · {len(nodes)} nœuds · "
        f"{len(edges)} interactions · {contents} contenus",
        fontsize=15,
    )
    ax_info.text(0.0, 1.0, f"Seeds ({len(seeds)})", fontsize=14, weight="bold", va="top")
    for index, node in enumerate(seeds, start=1):
        name = SEED_NAMES.get(node["handle"], node["name"] or node["handle"])
        ax_info.text(
            0.0, 0.94 - (index - 1) * 0.047,
            f"{index}. {name}  · communauté {node['community']}",
            fontsize=10, va="top",
        )
    ax_info.text(
        0.0, 0.06,
        "Arêtes : follow gris, repost orange, reply bleu.\n"
        "Couleurs : communautés Louvain.\n"
        "Numéros : correspondance avec la liste des seeds.",
        fontsize=9, color="#4b5563", va="top",
    )
    fig.text(
        0.01, 0.01,
        "Données publiques Bluesky · prototype de visualisation statique du graphe 3D",
        fontsize=9, color="#4b5563",
    )
    plt.tight_layout(rect=(0, 0.03, 1, 0.93))
    plt.savefig(OUTPUT, dpi=150, bbox_inches="tight", facecolor="white")
    print(f"saved {OUTPUT}: {len(seeds)} seeds, {len(nodes)} nodes, {len(edges)} edges, {contents} contents")


if __name__ == "__main__":
    main()
