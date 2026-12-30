# Desktop builds

[Releases](https://github.com/Jorl17/pcee2-libretro/releases) contain a ZIP for Windows x64 and one for Apple silicon. Each includes the libretro core and its licence notices. The source archive includes PCSX2 game patches and static dependencies.

## Build locally

Use a clean checkout of the desktop branch on a Mac with Xcode, its Metal toolchain, Homebrew and uv. Run these commands from the repository root.

```sh
brew install cmake ninja pkgconf mingw-w64
uv run --no-project --python 3.13 python scripts/build_pcee2.py --target macos-arm64
uv run --no-project --python 3.13 python scripts/build_pcee2.py --target windows-x86_64
```

Either command works on its own. Both Intel and Apple silicon build hosts target Apple silicon for macOS and x64 for Windows. The first build fetches the pinned game patches and libraries. Each build checks the architecture, exported functions and dependencies before writing the core and notices to `work/core-cache/<target>`.

The Windows job also runs on Ubuntu 24.04 with CMake, Ninja, pkg-config, `g++-mingw-w64-x86-64-posix` and `binutils-mingw-w64-x86-64`. It uses the same Windows build command. Package the two archives on macOS so Xcode can check the Metal library and both binaries.

## Publish both builds

Changes to the release scripts on the desktop branch build both targets without publishing. To start a build manually, run [Desktop cores](https://github.com/Jorl17/pcee2-libretro/actions/workflows/desktop.yml) on the desktop branch. Windows and macOS build in parallel. The packaging job verifies both builds against the same source revision and creates one artifact. Select **Publish** to attach the files to a release.

To package both local builds without publishing, run

```sh
uv run --no-project --python 3.13 python scripts/pack_pcee2.py --pin
uv run --no-project --python 3.13 python scripts/pcee2_sources.py
uv run --no-project --python 3.13 python scripts/pack_pcee2.py --check
```

The files are in `work/core-releases`. The release tag identifies the exact core and notice bytes for both platforms. A different toolchain can produce different bytes even from the same commit.
