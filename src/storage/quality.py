"""Contrôles bloquants de qualité du corpus (« check-quality », audit 1).

Usage : python -m src.storage.quality [--max-delta-ratio 0.5] [--json]

Code de sortie 1 si au moins un contrôle de sévérité « blocking » échoue,
0 sinon. Les contrôles « warning » signalent (troncatures, contenus sans
texte, dates hors fenêtre de posts) sans faire échouer la commande.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .db import pg_cursor

SEEDS_PATH = Path(__file__).resolve().parents[2] / "seeds.json"
FUTURE_TOLERANCE = timedelta(minutes=5)
DEFAULT_MAX_DELTA_RATIO = 0.5
RUN_STATUSES = ("completed", "partial")


def delta_ratio(current, previous):
    if not previous:
        return 0.0
    return abs(current - previous) / previous


def _excluded_handles():
    return {handle.strip() for handle in os.getenv("EXCLUDED_HANDLES", "").split(",") if handle.strip()}


def _excluded_dids():
    return {item.strip() for item in os.getenv("EXCLUDED_DIDS", "").split(",") if item.strip()}


def _all_seed_handles():
    seeds = json.loads(SEEDS_PATH.read_text(encoding="utf-8"))
    return {seed["handle"] for seed in seeds} - _excluded_handles()


def run_checks(max_delta_ratio=DEFAULT_MAX_DELTA_RATIO, cur=None):
    """Exécute les contrôles et retourne [{control, severity, ok, detail}]."""
    if cur is None:
        with pg_cursor() as owned:
            return _run_checks(owned, max_delta_ratio)
    return _run_checks(cur, max_delta_ratio)


def _run_checks(cur, max_delta_ratio):
    results = []

    def add(control, severity, ok, detail):
        results.append({"control": control, "severity": severity, "ok": ok, "detail": detail})

    def one(sql, params=()):
        cur.execute(sql, params)
        return cur.fetchone()

    def all_rows(sql, params=()):
        cur.execute(sql, params)
        return cur.fetchall()

    now = datetime.now(timezone.utc)
    run = one(
        """
        SELECT id, status, days, started_at, seeds, nodes, edges, contents,
               failed_seeds, truncations
        FROM collection_runs ORDER BY id DESC LIMIT 1
        """
    )
    window_start = now - timedelta(days=run[2] if run and run[2] else 14)
    if run and run[3]:
        window_start = run[3] - timedelta(days=run[2] or 14)

    orphan_edges = one(
        """
        SELECT count(*) FROM edges e
        LEFT JOIN nodes s ON s.did = e.source_did
        LEFT JOIN nodes t ON t.did = e.target_did
        WHERE s.did IS NULL OR t.did IS NULL
        """
    )[0]
    add("orphan_edges", "blocking", orphan_edges == 0, f"{orphan_edges} arête(s) orpheline(s)")

    orphan_posts = one(
        """
        SELECT count(*) FROM posts p
        LEFT JOIN nodes n ON n.did = p.did
        WHERE n.did IS NULL
        """
    )[0]
    add("orphan_posts", "blocking", orphan_posts == 0, f"{orphan_posts} post(s) orphelin(s)")

    future = one(
        """
        SELECT (SELECT count(*) FROM posts WHERE created_at > %s)
             + (SELECT count(*) FROM edges WHERE occurred_at > %s)
        """,
        (now + FUTURE_TOLERANCE, now + FUTURE_TOLERANCE),
    )[0]
    add("future_dates", "blocking", future == 0, f"{future} date(s) dans le futur")

    old_edges = one("SELECT count(*) FROM edges WHERE occurred_at < %s", (window_start,))[0]
    add(
        "out_of_window_edges",
        "blocking",
        old_edges == 0,
        f"{old_edges} arête(s) avant la fenêtre du run (depuis {window_start.date()})",
    )

    old_posts = one("SELECT count(*) FROM posts WHERE created_at < %s", (window_start,))[0]
    add(
        "out_of_window_posts",
        "warning",
        True,
        f"{old_posts} post(s) antérieurs à la fenêtre (reposts de contenus anciens, cf. Q4)",
    )

    excluded_handles = sorted(_excluded_handles())
    excluded_dids = sorted(_excluded_dids())
    rgpd_offenders = 0
    if excluded_handles:
        rgpd_offenders += one("SELECT count(*) FROM nodes WHERE handle = ANY(%s)", (excluded_handles,))[0]
        rgpd_offenders += one("SELECT count(*) FROM posts WHERE handle = ANY(%s)", (excluded_handles,))[0]
        rgpd_offenders += one(
            """
            SELECT count(*) FROM edges e
            LEFT JOIN nodes s ON s.did = e.source_did
            LEFT JOIN nodes t ON t.did = e.target_did
            WHERE s.handle = ANY(%s) OR t.handle = ANY(%s)
            """,
            (excluded_handles, excluded_handles),
        )[0]
    if excluded_dids:
        rgpd_offenders += one("SELECT count(*) FROM nodes WHERE did = ANY(%s)", (excluded_dids,))[0]
        rgpd_offenders += one("SELECT count(*) FROM posts WHERE did = ANY(%s)", (excluded_dids,))[0]
        rgpd_offenders += one(
            """
            SELECT count(*) FROM edges
            WHERE source_did = ANY(%s) OR target_did = ANY(%s) OR split_part(ref_uri, '/', 3) = ANY(%s)
            """,
            (excluded_dids, excluded_dids, excluded_dids),
        )[0]
    add(
        "rgpd_exclusions",
        "blocking",
        rgpd_offenders == 0,
        f"{rgpd_offenders} ligne(s) pour des comptes exclus" if rgpd_offenders else "aucun compte exclu présent",
    )

    if run is None:
        add("collection_run", "blocking", False, "aucun run de collecte en base")
    else:
        run_id, status, _days, _started, seeds_ok, run_nodes, run_edges, run_contents, failed_seeds, truncations = run
        if status not in RUN_STATUSES:
            add("collection_run_status", "blocking", False, f"dernier run {run_id} : statut {status}")
        else:
            add("collection_run_status", "blocking", True, f"dernier run {run_id} : statut {status}")
            resolved = {row[0] for row in all_rows("SELECT handle FROM nodes WHERE is_seed AND handle IS NOT NULL")}
            failed = set(failed_seeds or [])
            missing = _all_seed_handles() - resolved - failed
            add(
                "seeds_resolution",
                "blocking",
                not missing,
                f"{len(resolved)} seeds résolus, {len(failed)} échecs listés"
                + (f", NON LISTÉS : {sorted(missing)}" if missing else ""),
            )
            failed_handles = sorted(failed)
            if failed_handles:
                lost = [
                    row[0]
                    for row in all_rows(
                        "SELECT handle FROM nodes WHERE handle = ANY(%s) AND is_seed = FALSE",
                        (failed_handles,),
                    )
                ]
                add(
                    "failed_seeds_preserved",
                    "blocking",
                    not lost,
                    (
                        f"{len(failed_handles)} seed(s) en échec ; perte is_seed : {lost}"
                        if lost
                        else f"{len(failed_handles)} seed(s) en échec préservé(s)"
                    ),
                )
            else:
                add("failed_seeds_preserved", "blocking", True, "aucun seed en échec")

        if status in RUN_STATUSES:
            previous = one(
                """
                SELECT id, nodes, edges, contents FROM collection_runs
                WHERE status IN ('completed', 'partial') AND id < %s
                ORDER BY id DESC LIMIT 1
                """,
                (run_id,),
            )
            if previous:
                deltas = {
                    "nodes": delta_ratio(run_nodes or 0, previous[1] or 0),
                    "edges": delta_ratio(run_edges or 0, previous[2] or 0),
                    "contents": delta_ratio(run_contents or 0, previous[3] or 0),
                }
                worst = max(deltas, key=deltas.get)
                add(
                    "volume_delta",
                    "blocking",
                    deltas[worst] <= max_delta_ratio,
                    f"écart vs run {previous[0]} : nodes {deltas['nodes']:.0%}, "
                    f"edges {deltas['edges']:.0%}, contents {deltas['contents']:.0%} "
                    f"(seuil {max_delta_ratio:.0%})",
                )
            else:
                add("volume_delta", "blocking", True, "pas de run précédent pour comparer")

            actual_nodes, actual_edges, actual_posts = one(
                "SELECT (SELECT count(*) FROM nodes), (SELECT count(*) FROM edges), (SELECT count(*) FROM posts)"
            )
            coherence = []
            blocking = False
            for label, expected, actual in (
                ("nodes", run_nodes or 0, actual_nodes),
                ("edges", run_edges or 0, actual_edges),
                ("contents", run_contents or 0, actual_posts),
            ):
                if actual < expected:
                    blocking = True
                    coherence.append(f"{label} : {actual} < {expected} (DONNÉES MANQUANTES)")
                elif actual > expected:
                    coherence.append(f"{label} : {actual} > {expected} (ajouts post-publication, ex. Jetstream)")
                else:
                    coherence.append(f"{label} : {actual} = {expected}")
            add(
                "run_table_coherence",
                "blocking",
                not blocking,
                "; ".join(coherence),
            )

        truncations = truncations or {}
        signaled = {key: value for key, value in truncations.items() if value}
        if signaled:
            for key, value in sorted(signaled.items()):
                add(f"truncation_{key}", "warning", True, f"{value} troncature(s) signalée(s) ({key})")
        else:
            add("truncations", "info", True, "aucune troncature (max_pages/max_threads/max_replies/follows)")

    without_score = one("SELECT count(*) FROM posts WHERE sentiment_score IS NULL")[0]
    add("contents_without_score", "blocking", without_score == 0, f"{without_score} contenu(s) sans score de sentiment")

    without_text = one("SELECT count(*) FROM posts WHERE text IS NULL OR btrim(text) = ''")[0]
    total_posts = one("SELECT count(*) FROM posts")[0] or 1
    add(
        "contents_without_text",
        "warning",
        True,
        f"{without_text} contenu(s) sans texte ({without_text / total_posts:.0%})",
    )

    split = all_rows("SELECT sentiment_source, count(*) FROM posts GROUP BY sentiment_source")
    split_detail = ", ".join(f"{source or 'inconnu'} : {count}" for source, count in split) or "aucun contenu"
    add("sentiment_split", "info", True, f"répartition llm/lexicon — {split_detail}")

    return results


def main():
    parser = argparse.ArgumentParser(description="Contrôles bloquants de qualité du corpus")
    parser.add_argument("--max-delta-ratio", type=float, default=DEFAULT_MAX_DELTA_RATIO)
    parser.add_argument("--json", action="store_true", help="sortie JSON")
    args = parser.parse_args()
    results = run_checks(max_delta_ratio=args.max_delta_ratio)
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2, default=str))
    else:
        for result in results:
            if result["ok"]:
                status = "OK"
            elif result["severity"] == "blocking":
                status = "ÉCHEC"
            else:
                status = "ALERTE"
            print(f"[{status}] {result['control']} ({result['severity']}) : {result['detail']}")
    failures = [r for r in results if r["severity"] == "blocking" and not r["ok"]]
    if failures:
        print(f"check-quality : {len(failures)} contrôle(s) bloquant(s) en échec", file=sys.stderr)
        sys.exit(1)
    print("check-quality : tous les contrôles bloquants passent")


if __name__ == "__main__":
    main()
