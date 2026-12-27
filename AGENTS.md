# Panther X2 firmware development

## Scope

- Maintain one ImmortalWrt image for the Panther X2 (Rockchip RK3566,
  `rockchip/armv8`, `aarch64_generic`, profile `panther_x2`).
  It runs as a single-port wired bypass router with OpenClash. Preinstall the
  pinned ARM64 mihomo core and leave subsequent updates to OpenClash.
- Preserve the default LAN address `192.168.1.250`, gateway `192.168.1.1`,
  and initial `root` / `password` login unless the task changes them.
  Preserve an existing password and skip UCI defaults on sysupgrade restore.
  Keep private credentials, subscription URLs, and device-specific backups
  out of the repository.

## Where to make changes

- `config/panther-x2.config` selects packages. `config/versions.env` pins the
  Panther X2 ImageBuilder release, OpenClash APK, and ARM64 mihomo binary with
  SHA256 checksums. Use the pinned Panther X2 ImageBuilder for every firmware build.
- `files/` mirrors the firmware root. Use UCI defaults for first boot,
  sysctl files for kernel parameters, and the platform hook for packet steering.
- Board DTS, U-Boot, kernel patches, and image layout live in the separate
  `haoqianwei/panther-x2-imagebuilder` repository. Keep `schedutil` as the
  default governor and wired-only scope unless Wi-Fi packages are requested.
  Do not fall back to a source build or third-party donor image in this repository.
- Edit the source tree. Treat `openwrt/`, `out/` and `work/` as local build
  or scratch directories.
- Keep user documentation in Chinese and workflow labels and commits in English.

## Verification and release

- See [CONTRIBUTING.md](CONTRIBUTING.md) for checks and
  [docs/building.md](docs/building.md) for the full build.
- Exercise disk operations with mocks or disposable images. Keep expansion manual.
- Record hardware observations separately from build results in
  [docs/compatibility.md](docs/compatibility.md).
- Pushes and pull requests run CI. Dispatching the firmware workflow on `main`
  publishes a public release after checks pass. Keep concurrent builds
  independent and dispatch only when a firmware build is requested.
