# aTrain documentation

aTrain is a tool for automatically transcribing speech recordings using
state-of-the-art machine learning models, fully offline and without uploading
any data. This directory holds the user and reference documentation. For the
project overview, badges, and benchmarks, see the [main README](../README.md).

## Installation

- [Installation (end users)](installation.md) — packaged apps (Microsoft Store,
  Flathub) and installing from source with pip.
- [Linux installation](installation-linux.md) — manual command-line setup on
  Ubuntu / Debian.
- [Windows deployment](deployment-windows.md) — MSIX rollout on managed
  machines, for IT departments.
- [Installing models without Hugging Face access](offline-model-install.md) —
  placing models by hand, and proxies that inspect TLS.
- [Linux service](linux/service.md) — running aTrain as a systemd service,
  experimental.
- [Uninstalling aTrain](uninstall.md) — removing the app and its data for
  the MSIX and Flatpak packages.

## Usage

- [Tutorials](tutorials.md) — importing aTrain output into QDA software (MAXQDA,
  NVivo on Windows and macOS).

## Reference

- [Operations](operations.md) — the event log: location, format and
  retention.
- [Security](security/) — security assessments, e.g. the
  [OWASP Top 10 for LLM Applications assessment](security/owasp-llm-top10-assessment.md).
- [Deployment modes](security/deployment-modes.md) — who can reach the local
  server in each run mode and why encryption at rest is left to the
  operating system.
- [Code signing policy](code-signing-policy.md) — how release builds are
  signed, who approves signing requests, and what the app transmits.
- [Verifying a release](verifying-releases.md) — checksums, Authenticode
  signature, source tag and SBOM, for packagers and IT departments.

## For contributors

Development setup, the uv workflow, the Docker dev container, building a
standalone executable, and the branching/release model live in
[CONTRIBUTING.md](../CONTRIBUTING.md).

- [Adding a model](adding-a-model.md) — mirroring a model under aTrain-core,
  its entry in `models.json`, pinned hashes and licence.
