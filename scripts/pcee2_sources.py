"""Archive the exact PCEE2 source trees, including static dependencies.

Run after building both targets. Only Git objects named by the recipe
are included, never build results or untracked files.
"""
from __future__ import annotations

import argparse
import subprocess
import tarfile
from pathlib import Path

import build_pcee2 as recipe


def add_tree(archive: tarfile.TarFile, root: Path, tree: str, prefix: Path) -> None:
    """Include nested repositories at their recorded revisions."""
    git = ("git", "-C", root)
    with subprocess.Popen((*git, "archive", "--format=tar", tree), stdout=subprocess.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as files:
            for entry in files:
                data = files.extractfile(entry) if entry.isfile() else None
                entry.name = (prefix / entry.name).as_posix()
                archive.addfile(entry, data)
        # git pads the last block of the tar stream.
        proc.stdout.read()
        if proc.wait():
            raise ValueError(f"Could not archive {prefix}")
    for item in recipe.output(*git, "ls-tree", "-r", tree).splitlines():
        if item.startswith("160000 "):
            info, path = item.split("\t", 1)
            # Optional dependencies can be absent after a successful build.
            # Populate only the gitlink being archived, at its pinned revision.
            if not (root / path / ".git").exists():
                recipe.run(*git, "submodule", "update", "--init", "--depth=1", "--", path)
            add_tree(archive, root / path, info.split()[2], prefix / path)


def sources(work: Path, destination: Path) -> None:
    """Place the core and its dependencies under one common directory."""
    prefix = Path("pcee2")
    libraries = work / "libraries"
    trees = {path: dep.revision for target in recipe.CORES for dep, path in recipe.library_sources(target, libraries)}
    with tarfile.open(destination, "w:gz", compresslevel=3) as archive:
        add_tree(archive, recipe.ROOT, "HEAD", prefix / "source")
        for path, revision in trees.items():
            add_tree(archive, path, revision, prefix / path.relative_to(work))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="prepare pinned sources on a clean runner")
    args = parser.parse_args()
    work = recipe.ROOT / "work/pcee2"
    if args.fetch:
        recipe.prepare_source()
        for target in recipe.CORES:
            recipe.fetch_libraries(target, work / "libraries")
    output = recipe.ROOT / "work/core-releases"
    output.mkdir(parents=True, exist_ok=True)
    sources(work, output / "pcee2-source.tar.gz")
