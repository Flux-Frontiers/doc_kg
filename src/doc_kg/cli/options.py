"""
options.py

Shared Click options for DocKG CLI commands.
"""

from __future__ import annotations

from pathlib import Path

import click
from kg_utils.store import graph_is_built

from doc_kg.dockg import DEFAULT_MODEL

sqlite_option = click.option(
    "--sqlite",
    default=None,
    show_default=False,
    type=click.Path(),
    help="Path to SQLite database (default: <repo>/.dockg/graph.sqlite).",
)

vectors_path_option = click.option(
    "--vectors-path",
    default=None,
    show_default=False,
    type=click.Path(),
    help="Path to the sqlite-vec vector store (default: <repo>/.dockg/vectors.sqlite).",
)

model_option = click.option(
    "--model",
    default=DEFAULT_MODEL,
    show_default=True,
    help="Sentence-transformer model name.",
)

corpus_root_option = click.option(
    "--corpus-root",
    default=".",
    type=click.Path(exists=True, file_okay=False),
    show_default=True,
    help="Root directory of the document corpus.",
)

repo_option = click.option(
    "--repo",
    default=".",
    type=click.Path(exists=True, file_okay=False),
    show_default=True,
    help="Root directory of the document corpus.",
)


def require_graph(db_path: str | Path) -> None:
    """Stop a command that reads the graph when none was built, before it creates one.

    :param db_path: Path to the SQLite graph.
    :raises click.ClickException: If the file is missing or holds no nodes.
    """
    if not graph_is_built(db_path):
        raise click.ClickException(f"No graph at {db_path}. Build it first with 'dockg build'.")
