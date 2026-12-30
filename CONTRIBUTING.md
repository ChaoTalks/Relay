# Contributing to Relay

**English** · [简体中文](CONTRIBUTING.zh-CN.md) · [Relay home](README.md)

Use a checkout of Relay on macOS or Linux with Python 3.11 or newer. Run the commands below from the directory containing `pyproject.toml`. The runtime uses the Python standard library. Development tools need a separate installation.

## Run the checks

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
python -B -m pytest -q -rs -p no:cacheprovider
ruff check --no-cache install.py local_mcp scripts tests examples
relay-space --help
```

With pytest and Ruff already available, you can skip installation and use `python3 -IB local_mcp/pair.py --help`. The tests use temporary workspaces. Some checks need a local loopback socket. Report skips and run those tests on a machine that permits loopback before release.

## Prepare a change

1. Describe the user-visible problem and the smallest example that demonstrates it. For security reports, follow [SECURITY.md](SECURITY.md).
2. Keep new transports opt-in. Preserve task scoping, revocation, version checks and separate review records. Use synthetic inputs and fake external services in tests. Never rely on real model accounts or personal cloud folders.
3. Add tests for the normal path and failure cases. Changes to a handoff should cover stale data, duplicate replies and unauthorized writes.
4. Update both languages of the guide and [changelog](CHANGELOG.md). Use `.md` for English and `.zh-CN.md` for Simplified Chinese. Link to the same language except at the language switch. Register new files in `scripts/package_relay.py` and installed files in `install.py`. Keep existing installations verifiable.
5. Include test commands, results and limitations in your pull request. Use only material you have the right to contribute under the [MIT license](LICENSE).

## Before making a private repository public

- Scan the full history of every branch and tag, plus the contents of each release package, for secrets and personal data. Redact matches in reports and logs. Check that authors and committers agree to publish the email addresses recorded in past commits.
- Review who can approve changes and which CI checks must pass before merge. Check the permissions and secrets available to workflows that run on outside contributions.

## Inspect the distributions

```sh
out=$(mktemp -d)
python3 -IB scripts/package_relay.py --installer --output "$out/Relay.pyz"
python3 -IB scripts/package_relay.py --output "$out/Relay.zip"
python3 -IB scripts/package_relay.py --source --output "$out/Relay-source.zip"
python3 -m zipfile -l "$out/Relay-source.zip"
python3 -m zipfile -e "$out/Relay-source.zip" "$out"
(cd "$out/Relay" && python -B -m pytest -q -rs -p no:cacheprovider)
```

Before tagging a release, test the extracted source on Linux and macOS. Open the desktop from the runtime ZIP and try installing and removing the offline installer in a fresh project. Check the MIT license, filenames and contents in all three packages. The packager checks common credential patterns, but cannot certify that all text is safe to publish. Publish checksums with the exact files you tested.
