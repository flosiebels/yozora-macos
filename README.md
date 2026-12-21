# Yozora for macOS

This repository pins the [browser source](https://github.com/flosiebels/yozora) in
`yozora/`. It owns the Apple toolchain, macOS build fixes, app bundle, signing
and packaging. The browser repository owns the interface, Chromium patches,
branding and the ungoogled-chromium pin.

## Get started

Use macOS on Apple Silicon with Xcode and Metal tools. Install a supported
macOS SDK, Python 3.11–3.13, Ninja, Node 24 with npm, Go, and GNU
coreutils. Run `git submodule update --init --recursive` after cloning or
changing branches. The working directory for these commands is this repository.

```sh
./build.sh setup fetch deps patch icon toolchain
./build.sh -m dev configure
./build.sh -m dev check
./build.sh -m dev compile
./build.sh -m dev run
```

With a newer Xcode, use `-s /Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk`
before `configure` if that SDK is installed. Each configuration remembers its SDK.
Use `-m release` for an optimized build. Repeat only `compile` to resume. The
`fetch` stage replaces the source and refuses to overwrite an existing build.
The two modes share sources and have separate output and profile directories.
You can set `YOZORA_BUILD_JOBS` to a positive integer to override the
memory-based Ninja limit. Signing and publishing are separate manual operations.
See [packaging](scripts/package.sh) and [draft releases](scripts/release.sh).

The browser UI is compiled by GN. The platform lockfile installs the host
TypeScript compiler and esbuild versions used by Chromium and DevTools under
`build/web-tools/`. The `check` stage builds the production window controls,
native test suite, WebUI resources, and integration objects. It also checks
the GN header dependencies. To smoke-test a complete release build, run
`node yozora/yozora/check.mjs build/src/out/Release/Yozora.app`.

For visual regression tests, run `./build.sh -m release check compare` with
Chrome installed and a full browser submodule history. Reference UI modules
come from Git and their locked npm dependencies are installed in a temporary
directory. The test reports mismatched frames and timing data under
`build/visual-diffs`. Set `CHROME_BIN` to select a different Chrome executable.

## Source changes

Edit new files directly in `yozora/chromium/` and sync with `./build.sh mount`.
An existing Chromium file belongs in a core patch. In a separate fresh checkout,
use `./build.sh setup fetch deps upstream`, then `./build.sh quilt push -a`.
Install quilt first. `./build.sh quilt` forwards remaining arguments in the
Chromium tree. For example, run `./build.sh quilt new yozora/my-change.patch`,
`./build.sh quilt add chrome/browser/example.cc`, edit the file in `build/src`
and run `./build.sh quilt refresh`. Validate with `./yozora/dev validate`.
Finish with `./build.sh finish icon toolchain configure` once the patches are
ready. Domain rewrites and branding happen after quilt to keep the patches clean.

To work against a separate core checkout, set `YOZORA_CORE` to its absolute
path. For a reproducible build leave it unset and use the pinned submodule.

## License

Yozora's code is GPL-3.0-only. The original ungoogled-chromium-macos
code retains its [BSD license](LICENSE.ungoogled_chromium).
