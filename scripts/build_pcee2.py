"""Build this checkout and package the core with its notices.

    uv run python scripts/build_pcee2.py --target macos-arm64
    uv run python scripts/build_pcee2.py --target windows-x86_64

See scripts/README.md for prerequisites and source verification.
"""

from __future__ import annotations

import argparse
import hashlib
from html.parser import HTMLParser
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from dependencies import LIBRARIES, SHADER_LIBS, SHADERC, ZLIB, Dependency

RECIPE = Path(__file__).parent.resolve()
ROOT = RECIPE.parent
REPOSITORY = "https://github.com/Jorl17/pcee2-libretro"
GAME_PATCHES = "3rdparty/pcsx2_patches"
CORES = {"macos-arm64": "pcee2_libretro.dylib", "windows-x86_64": "pcee2_libretro.dll"}


def output(*args: str | Path) -> str:
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE).strip()


def run(*args: str | Path, env: dict[str, str] | None = None) -> None:
    subprocess.run(args, check=True, env=env)


def checkout(source: str | Path, revision: str, folder: Path) -> None:
    """Fetch once. Refuse changes to tracked source files on a subsequent build."""
    if not (folder / ".git").exists():
        run("git", "init", "-q", folder)
    git = ("git", "-C", folder)
    if subprocess.run((*git, "rev-parse", "--verify", "--quiet", "HEAD"), stdout=subprocess.DEVNULL).returncode:
        run(*git, "fetch", "--no-tags", "--depth=1", source, revision)
        run(*git, "checkout", "-q", "--detach", revision)
    if output(*git, "rev-parse", "HEAD") != revision:
        raise ValueError(f"{folder} has the wrong revision. Choose a new --work directory.")
    run(*git, "diff", "--quiet", "--ignore-submodules")
    if output(*git, "write-tree") != output(*git, "rev-parse", "HEAD^{tree}"):
        raise ValueError(f"Unexpected staged changes in {folder}. Choose a new --work directory.")


def prepare_source() -> None:
    """Check that the code being compiled matches the release source tree."""
    git = ("git", "-C", ROOT)
    run(*git, "submodule", "update", "--init", "--depth=1", "--", GAME_PATCHES)
    run(*git, "diff", "--quiet", "HEAD", "--ignore-submodules=none")


def library_sources(target: str, root: Path):
    """Yield the full set of dependency checkouts, including shaderc's nested sources."""
    for dep in LIBRARIES[target]:
        yield dep, root / dep.name
        if dep == SHADERC:
            for child in SHADER_LIBS:
                yield child, root / dep.name / "third_party" / child.name


def fetch_libraries(target: str, root: Path) -> None:
    for dep, path in library_sources(target, root):
        checkout(f"https://github.com/{dep.repository}.git", dep.revision, path)
        if dep.name == "rapidyaml":
            run("git", "-C", path, "submodule", "update", "--init", "--recursive", "--depth=1")


def build_settings(target: str, prefix: Path) -> tuple[dict[str, str], list[str], list[str]]:
    """Return the common CMake arguments and the core-only options for this toolchain."""
    env = dict(os.environ, PKG_CONFIG_LIBDIR=str(prefix / "lib/pkgconfig"), PKG_CONFIG_PATH="")
    common = [
        "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_POLICY_VERSION_MINIMUM=3.5",
        f"-DCMAKE_PREFIX_PATH={prefix}", f"-DCMAKE_INSTALL_PREFIX={prefix}",
        f"-DPython3_EXECUTABLE={sys.executable}", f"-DPYTHON_EXECUTABLE={sys.executable}",
    ]
    core = ["-DENABLE_LIBRETRO=ON", "-DCMAKE_DISABLE_FIND_PACKAGE_FFMPEG=ON"]
    if target == "macos-arm64":
        env["MACOSX_DEPLOYMENT_TARGET"] = "11.0"
        common.extend(["-DCMAKE_OSX_ARCHITECTURES=arm64", "-DCMAKE_OSX_DEPLOYMENT_TARGET=11.0"])
        # PCSX2 chooses its recompiler from the host CPU unless CMake is cross-compiling.
        if os.uname().machine != "arm64":
            common.extend(["-DCMAKE_SYSTEM_NAME=Darwin", "-DCMAKE_SYSTEM_PROCESSOR=arm64"])
        core.extend(["-DUSE_VULKAN=OFF", "-DENABLE_PARALLEL_GS=OFF", "-DUSE_BACKTRACE=OFF"])
        optimize = "-O1"
    elif target == "windows-x86_64":
        env["PCEE2_DEPS"] = str(prefix)
        # Debian installs the target headers in /usr/x86_64-w64-mingw32.
        env["PCEE2_SYSROOT"] = "/usr" if sys.platform == "linux" else output("x86_64-w64-mingw32-gcc", "-print-sysroot")
        common.append(f"-DCMAKE_TOOLCHAIN_FILE={RECIPE / 'mingw.cmake'}")
        core.extend([
            "-DDISABLE_ADVANCE_SIMD=ON", "-DSHADERC_STATIC=ON",
            f"-DSHADERC_LIBRARY={prefix / 'lib/libshaderc_combined.a'}",
        ])
        optimize = "-O2"
    else:
        raise ValueError(f"Unsupported PCEE2 target {target}")
    core.extend(f"-DCMAKE_{language}_FLAGS_RELEASE={optimize} -DNDEBUG" for language in ("C", "CXX"))
    return env, common, core


def library_options(dep: Dependency, target: str) -> list[str]:
    options = ["-DBUILD_SHARED_LIBS=OFF", "-DCMAKE_POSITION_INDEPENDENT_CODE=ON"]
    if dep.name == "freetype":
        if target == "windows-x86_64":
            options.extend(["-DFT_DISABLE_PNG=ON", "-DFT_DISABLE_ZLIB=ON"])
        elif target == "macos-arm64":
            options.extend(["-DFT_REQUIRE_PNG=ON", "-DFT_REQUIRE_ZLIB=ON"])
    return options + [f"-D{flag}" for flag in dep.options]


def build(target: str, work: Path, jobs: int) -> Path:
    """Build static dependencies and the single libretro library in separate target directories."""
    platform = work / target
    prefix = platform / "deps"
    env, common, core = build_settings(target, prefix)

    def compile_target(source: Path, binary: Path, flags: list[str], goal: str) -> None:
        run("cmake", "-S", source, "-B", binary, *common, *flags, env=env)
        run("cmake", "--build", binary, "--target", goal, "--parallel", str(jobs), env=env)

    for dep in LIBRARIES[target]:
        source = work / "libraries" / dep.name
        binary = platform / dep.name
        print(f"Building {dep.name} for {target}", flush=True)
        compile_target(source / dep.project, binary, library_options(dep, target),
                       "shaderc_combined" if dep == SHADERC else "install")
        if dep == ZLIB:
            # FindZLIB searches for libz.a. MinGW zlib 1.3.2 installs libzs.a.
            shutil.copyfile(prefix / "lib/libzs.a", prefix / "lib/libz.a")
        elif dep == SHADERC:
            shutil.copyfile(binary / "libshaderc/libshaderc_combined.a", prefix / "lib/libshaderc_combined.a")
            shutil.copytree(source / "libshaderc/include/shaderc", prefix / "include/shaderc", dirs_exist_ok=True)

    compile_target(ROOT, platform / "core", core, "pcee2_libretro")
    program = platform / "core/bin" / CORES[target]
    if target == "windows-x86_64":
        stripped = platform / program.name
        run("x86_64-w64-mingw32-strip", "-o", stripped, program)
        return stripped
    return program


def verify_core(program: Path, target: str) -> None:
    """Check the target architecture, exports and system imports without loading the core."""
    if target == "windows-x86_64":
        if sys.platform == "darwin":
            headers = output("xcrun", "llvm-objdump", "-p", program)
            file_format = "coff-x86-64"
        else:
            headers = output("x86_64-w64-mingw32-objdump", "-p", program)
            file_format = "pei-x86-64"
        if f"file format {file_format}" not in headers:
            raise ValueError(f"{program} is not a Windows x64 DLL.")
        allowed = set((RECIPE / "windows-system-libraries.txt").read_text().splitlines())
        imports, _, symbols = headers.partition("Export Table")
        names = re.findall(r"DLL Name:\s*(\S+)", imports.lower(), re.IGNORECASE)
        if not names or not symbols:
            raise ValueError(f"Missing PE import or export table in {program}.")
        extra = [name for name in names if name not in allowed and not name.startswith("api-ms-win-")]
    elif target == "macos-arm64":
        if output("lipo", "-archs", program) != "arm64":
            raise ValueError(f"{program} is not a macOS arm64 library.")
        if "__pcsx2_mtllib" not in output("otool", "-l", program):
            raise ValueError("The Metal shader library is missing.")
        symbols = output("nm", "-gU", program)
        extra = [
            line.strip().split(" (compatibility", 1)[0]
            for line in output("otool", "-L", program).splitlines()[2:]
            if not line.strip().startswith(("/System/Library/", "/usr/lib/"))
        ]
    else:
        raise ValueError(f"Unsupported PCEE2 target {target}")
    for entry in ("retro_init", "retro_load_game", "retro_run", "retro_serialize", "retro_unserialize"):
        if not re.search(rf"\s_?{entry}$", symbols, re.MULTILINE):
            raise ValueError(f"Missing libretro export {entry} in {program}.")
    if extra:
        raise ValueError(f"Unexpected dependencies in {program.name}: {', '.join(extra)}")


class PlainText(HTMLParser):
    """Keep the upstream licence text readable in the plain text index."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")


def notices(source: Path, libraries: Path, target: str) -> str:
    """Collect PCEE2, PCSX2 and static library notices for the game's licence index."""
    revision = output("git", "-C", source, "rev-parse", "HEAD")
    tree = output("git", "-C", source, "rev-parse", "HEAD^{tree}")
    patches = output("git", "-C", source, "config", "-f", ".gitmodules", f"submodule.{GAME_PATCHES}.url")
    patch_rev = output("git", "-C", source / GAME_PATCHES, "rev-parse", "HEAD")
    upstream = PlainText()
    upstream.feed((source / "THIRD_PARTY_LICENSES.html").read_text(encoding="utf-8"))
    upstream.close()
    parts = [
        f"PCEE2 for {target}\n{REPOSITORY} at {revision}\n"
        f"Source tree {tree}\nGame patches from {patches} at {patch_rev}\n"
        "This software is based in part on the work of the Independent JPEG Group.",
        (source / "COPYING.GPLv3").read_text(encoding="utf-8"),
        "This software is based in part on the work of the FreeType Team (https://freetype.org/).",
        "".join(upstream.parts),
    ]
    for dep, root in library_sources(target, libraries):
        parts.append(f"https://github.com/{dep.repository} at {dep.revision}")
        for notice in dep.notices:
            parts.append((root / notice).read_text(encoding="utf-8"))
    return "\n\n".join(parts) + "\n"


def install(program: Path, target: str, cache: Path, licence: str) -> None:
    """Install the complete core after checking its imports and copying its notices."""
    verify_core(program, target)
    cores = cache / "cores"
    licences = cache / "licenses"
    cores.mkdir(parents=True, exist_ok=True)
    licences.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache, prefix="pcee2-") as directory:
        temporary = Path(directory)
        staged = temporary / CORES[target]
        shutil.copy(program, staged)
        text = temporary / "pcee2.txt"
        text.write_text(licence, encoding="utf-8")
        text.replace(licences / text.name)
        destination = cores / staged.name
        staged.replace(destination)
        with destination.open("rb") as core:
            print(hashlib.file_digest(core, "sha256").hexdigest(), destination)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=CORES, required=True)
    parser.add_argument("--work", type=Path, default=ROOT / "work/pcee2", help="source and build cache")
    parser.add_argument("--cache", type=Path, help="directory containing cores/ and licenses/ for this target")
    parser.add_argument("--jobs", type=int, default=3, help="maximum parallel build tasks (default 3)")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if sys.platform != "darwin" and not (sys.platform == "linux" and args.target == "windows-x86_64"):
        parser.error("Build on macOS, or use Linux with MinGW for Windows x64.")
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    work = args.work.resolve()
    target = args.target
    source = ROOT
    libraries = work / "libraries"
    if target == "macos-arm64":
        for tool in ("metal", "metallib"):
            run("xcrun", "--find", tool)
    prepare_source()
    fetch_libraries(target, libraries)
    licence = notices(source, libraries, target)
    program = build(target, work, args.jobs)
    install(program, target, args.cache or ROOT / "work/core-cache" / target, licence)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"Could not build PCEE2. {error.stderr or error}")
    except (OSError, ValueError) as error:
        sys.exit(f"Could not build PCEE2. {error}")
