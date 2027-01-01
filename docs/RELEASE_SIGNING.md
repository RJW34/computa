# Release Signing (Ed25519)

The auto-updater verifies an Ed25519 signature (`SHA256SUMS.txt.sig`) over the
raw bytes of `SHA256SUMS.txt` against a public key compiled into
`abso/core/updater.py` (`UPDATE_SIGNING_PUBLIC_KEY_HEX`) before parsing any
hash or downloading `computa-setup.exe`.

A compromised GitHub account or tampered release asset cannot push a silent
upgrade without the offline private key.

## One-time maintainer setup (generate the real keypair)

Generate the signing key **outside** the repository (and back it up in your
password manager or offline storage):

```powershell
.\.venv\Scripts\python.exe scripts\sign_release.py keygen `
    --out "$env:USERPROFILE\.computa-signing\release-ed25519.key"
```

1. `scripts/sign_release.py keygen` refuses any path inside a git repository,
   restricts the private key file ACL to your account and SYSTEM, and never
   prints the private key.
2. Copy the 64-character public key hex printed to stdout and paste it into
   `UPDATE_SIGNING_PUBLIC_KEY_HEX` in `abso/core/updater.py`.
3. Commit that public-key update before building the first signed release.
   Never commit the `.key` file.

## Signing each release

After `.\.venv\Scripts\python.exe build.py installer` creates
`dist\computa-setup.exe` and `dist\SHA256SUMS.txt`:

```powershell
.\.venv\Scripts\python.exe scripts\sign_release.py sign `
    --key "$env:USERPROFILE\.computa-signing\release-ed25519.key" `
    --in dist\SHA256SUMS.txt
```

`build.py installer` puts `# computa <version>` on the first line of
`SHA256SUMS.txt`. The updater refuses a release whose tag differs from that
signed version, so an old signed release cannot be passed off as a new one.

This writes `dist\SHA256SUMS.txt.sig` and immediately self-verifies it. Upload
`dist\SHA256SUMS.txt.sig` alongside `dist\computa-setup.exe` and
`dist\SHA256SUMS.txt` in `gh release create`:

```powershell
gh release create v<version> dist\computa-setup.exe dist\computa-portable.exe `
    dist\SHA256SUMS.txt dist\SHA256SUMS.txt.sig scripts\install.ps1 `
    --title "computa v<version>" --notes "Highlights..."
```

Optional offline check before publishing:

```powershell
.\.venv\Scripts\python.exe scripts\sign_release.py verify `
    --pubkey <64-char-public-key-hex> `
    --in dist\SHA256SUMS.txt `
    --sig dist\SHA256SUMS.txt.sig
```

## What happens to users on older versions

- **Users on v1.3.x (pre-Ed25519 auto-updater):** Their existing updater only
  checks `computa-setup.exe` and `SHA256SUMS.txt` and ignores the extra
  `SHA256SUMS.txt.sig` asset. They auto-update cleanly onto the first signed
  release via SHA-256; from that release onward, their installed copy enforces
  the Ed25519 signature on every future update.
- **Users on v1.2.0 and older:** Those releases had no auto-updater, so users
  run the new `computa-setup.exe` manually once (unchanged).
- **Users on a signed release (or an unconfigured dev build):** If a future
  release omits `SHA256SUMS.txt.sig`, has an invalid signature, or runs from a
  build where `UPDATE_SIGNING_PUBLIC_KEY_HEX` is empty, the updater fails
  closed (`manual_update_required` or `download_failed`) and never downloads or
  runs `computa-setup.exe`.
