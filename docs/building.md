# Building Yozora on macOS

Use an Apple silicon Mac with Xcode, the Metal toolchain, a compatible macOS
SDK, Python 3.11–3.13, Ninja, Node.js 24 with npm, Go and GNU coreutils.

From a checkout of this repository, initialize the browser and its dependencies.
Use a full Git checkout if you plan to run visual comparisons.

```sh
git submodule update --init --recursive
./build.sh setup fetch deps patch icon toolchain
./build.sh -m dev configure check compile
./build.sh -m dev run
```

The development app uses a separate browser profile. To resume an interrupted
compilation, run `./build.sh -m dev compile`. Run `./build.sh -h` for available
stages and options.

## Editing the browser

Yozora’s source files live in `yozora/chromium/`. After editing them, run
`./build.sh mount` to sync them into the Chromium checkout. The script stops
if it finds conflicting local edits.

For changes to upstream files, use the patch series in `yozora/patches/`.
In a fresh checkout with quilt installed, run `./build.sh setup fetch deps upstream`
and `./build.sh quilt push -a`. Edit and refresh patches before branding, then
run `./build.sh finish icon toolchain`.

## Testing

- `./yozora/dev validate` checks the source overlay and patch series.
- `./build.sh -m dev check` compiles the browser integration and runs native checks.
- `./build.sh -m dev compare` compares the window with the original interface.
  This step needs Chrome and npm.
- `node yozora/yozora/check.mjs build/src/out/Dev/Yozora.app` tests the built
  browser using local pages and a temporary profile.
