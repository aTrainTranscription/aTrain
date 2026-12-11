# MSIX packaging

Files that drive the Windows MSIX build in `.github/workflows/release.yml`.

## `AppxManifest.xml.template`

Template for the package manifest. The release workflow substitutes
`{{VERSION}}` (from the tag, e.g. `1.5.0`) and `{{PUBLISHER}}` (from the
`SIGNPATH_PUBLISHER` repository variable) and writes the concrete
`AppxManifest.xml` into the PyInstaller output directory before packing
with `makeappx.exe`.

- `Publisher` has to match the signing certificate's subject exactly, or
  signing fails (#211). Builds that skip signing get the placeholder
  `CN=aTrain unsigned build`; an unsigned MSIX does not install by
  double-click on Windows.
- Builds that are not signed (every run except tags with SignPath) add
  Microsoft's
  [unsigned-package marker](https://learn.microsoft.com/en-us/windows/msix/package/unsigned-package)
  `OID.2.25.311729368913984317654407730594956997722=1` to `Publisher`.
  Install them on Windows 11 from an administrator PowerShell with
  `Add-AppxPackage -Path aTrain-<version>.msix -AllowUnsigned`.
- MSIX is packed with `makeappx.exe pack /d dist/aTrain /p aTrain-<version>.msix`.
- If distributing via MS Store, the identity (`Name`, `Publisher`) must
  match what's registered in Microsoft Partner Center.

## Assets

`makeappx.exe` requires the PNG assets referenced by the manifest
(`StoreLogo.png`, `Square150x150Logo.png`, `Square44x44Logo.png`,
`Wide310x150Logo.png`). `packaging/msix/Assets/` holds the aTrain brand
assets, including the scale and targetsize variants that makeappx picks
up by name. The folder is copied into the PyInstaller output during
packaging.
