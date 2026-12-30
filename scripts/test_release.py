"""Check both desktop licence lists and archive completeness with local dependencies."""
import argparse
import os
import tarfile
import tempfile
from pathlib import Path

import build_pcee2 as recipe
import pcee2_sources


def check_source_archive(libraries: Path, folder: Path) -> None:
    """Archive a fresh checkout whose optional submodule the build did not need."""
    source = libraries.resolve() / "freetype"
    fresh = folder / "freetype"
    recipe.checkout(source, recipe.output("git", "-C", source, "rev-parse", "HEAD"), fresh)
    recipe.run("git", "-C", fresh, "config", "submodule.dlg.url", (source / "subprojects/dlg").as_uri())
    archive = folder / "source.tar"
    with tarfile.open(archive, "w") as tar:
        pcee2_sources.add_tree(tar, fresh, "HEAD", Path("freetype"))
    with tarfile.open(archive) as tar:
        name = "subprojects/dlg/LICENSE"
        assert tar.extractfile(f"freetype/{name}").read() == (source / name).read_bytes()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--libraries", type=Path, default=recipe.ROOT / "work/pcee2/libraries")
    libraries = parser.parse_args().libraries
    for target in recipe.CORES:
        text = recipe.notices(recipe.ROOT, libraries, target)
        assert recipe.output("git", "-C", recipe.ROOT, "rev-parse", "HEAD") in text
        assert recipe.output("git", "-C", recipe.ROOT, "rev-parse", f"HEAD:{recipe.GAME_PATCHES}") in text
        for dep, _ in recipe.library_sources(target, libraries):
            assert dep.revision in text
    with tempfile.TemporaryDirectory() as folder:
        # Only the local, pinned FreeType checkout supplies this fixture.
        os.environ["GIT_ALLOW_PROTOCOL"] = "file"
        check_source_archive(libraries, Path(folder))
