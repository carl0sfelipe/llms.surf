# Spec library, private relay and the review gate

A spec is a dispatch blueprint (`core/schemas/spec-blueprint.schema.json`,
`bin/lib_spec_schema.py`). Milestone 2 makes specs shareable without GitHub and
makes sure that **nothing received from someone else can be dispatched until a
human has reviewed its diff and its oracle on the local machine**.

Three libraries, three levels of trust:

| Library | Path | Who writes | Dispatchable |
|---|---|---|---|
| Community | `library/community/<id>.yaml` | pull request (shipped in the repo) | yes |
| Local live | `.dispatch/library/local/<id>.*` | you (`add`), or `approve` | yes |
| Quarantine | `.dispatch/library/quarantine/<id>/` | only `receive` | **never** |

`.dispatch/` is gitignored. Approval records live in
`.dispatch/library/approvals/<id>.json` and bind the approved sha256.

Every spec that the library loads goes through `validate_blueprint`; a file that
fails is reported, never silently skipped. Lookup precedence is **local before
community** (`resolve(id)`), so a local spec with the id of a community spec
overrides it while both stay visible in `list`.

## The encrypted relay (`bin/lib_spec_relay.py`)

The relay is transport-agnostic: it never sends anything. `seal` turns a spec
file into one authenticated bundle; you move that bundle by any channel you
already trust for the *passphrase channel's opposite* (chat, mail, USB, a paste
bin). `receive` turns it back into a spec, but only into quarantine.

Bundle = four lines:

1. `llms-spec-relay-v1` (magic + version)
2. header, canonical JSON: `version`, `kdf` (name, hash, iterations), `salt`, `iv`, `cipher`, `mac`, `sender`, `spec_name`, `spec_sha256`
3. base64 ciphertext of AES-256-CTR over the spec bytes
4. base64 tag: HMAC-SHA256 over lines 1–3 (including the newlines)

Keys: PBKDF2-HMAC-SHA256(passphrase, random 16-byte salt, iterations) gives 64
bytes; the first 32 encrypt, the last 32 authenticate. Encrypt-then-MAC: nothing
is decrypted before the tag verifies. Encryption goes through
`openssl enc -aes-256-ctr` with the derived key and IV as hex argv; the
passphrase never reaches openssl, argv, or the environment. It comes from a
file (`--passphrase-file`) or from an interactive prompt; with neither, the
tool refuses (incident E5: inherited environment credentials silently became a
default once already).

Constants: 210,000 iterations by default, 200,000 is the floor on both sides
(sealing below it is refused; a header below it is refused before derivation).
Salt and IV are fresh on every `seal`.

Failure taxonomy (`RelayError` subclasses; nothing is written when any of them
fires): `BundleFormatError`, `UnsupportedVersionError`, `WeakKdfError`,
`RelayAuthError`.

### Threat model

**What it protects against**

- Someone reading the bundle in transit or at rest (the transport, a mailbox, a
  paste bin) learning the spec content, as long as the passphrase is good.
- Any altered byte: in the header (including a downgrade of the version or the
  KDF parameters), in the ciphertext, or in the tag. The tag covers all three
  lines; a modified bundle fails before any decryption.
- A bundle from a version or algorithm this tool does not implement: refused by
  name, not guessed at.
- The passphrase leaking through the process environment or `ps`: it is read
  from a file or the terminal and lives only in Python memory.

**What it does not protect against**

- A weak passphrase. The tag lets anyone holding the bundle verify passphrase
  guesses offline; PBKDF2 only makes each guess slower. Use a long one.
- A tampered bundle vs. a wrong passphrase: both fail the tag and are
  **indistinguishable by design**. The tool says so; it never guesses which.
- Sender identity. `sender` is a self-declared label, not a signature. Anyone
  who knows the passphrase can author a bundle under any label; a shared
  passphrase is a shared identity. There is no non-repudiation and no forward
  secrecy.
- Header metadata in clear text: `sender`, `spec_name`, sizes, and `spec_sha256`.
  An observer who already knows the exact spec text can confirm it from the
  hash without the passphrase. Specs are not secrets from their authors; this is
  accepted.
- Replay. An old bundle can be sent again; if the id is not pending it lands in
  quarantine as a fresh entry, and it goes through the review gate again. There
  is no freshness token.
- The local machine. The derived key and IV are on openssl's argv for the
  duration of one call (`ps` on that machine can show them). Received specs sit
  decrypted in quarantine; anyone who can read `.dispatch/` can read them.
- The oracle command. `review` **executes the received oracle locally** (see
  below). That is the point of the gate, and it is a risk: run `review` on a
  throwaway checkout when you do not trust the sender, exactly as you would run
  any script from them.

Not measured yet: cost of a derivation on hardware other than the development
machine (about 0.08 s at 200,000 iterations on a 2026 Mac mini, Python 3.9);
no third-party audit of the format has been done.

## The review gate (`bin/lib_spec_library.py`)

```
receive  ──► quarantine/<id>/spec.<ext> + metadata.json   (status: quarantined)
review   ──► diff against local/community spec  +  bin/check-oracle.py on the oracle
approve  ──► local/<id>.<ext>  + approvals/<id>.json      (only after a passing review of the same sha256)
reject   ──► deleted
```

- **`receive`** validates the decrypted text against the schema before writing
  anything; an invalid spec is refused and nothing is written. Metadata records
  `received_at`, `sender`, `sha256` (of the bytes on disk), `status: quarantined`.
  The same id cannot be received twice while it is pending: `reject` it first.
- **`review ID`** refuses when the quarantined bytes no longer hash to the
  recorded sha256 (the check runs before the spec is even parsed). It prints a
  unified diff against the spec with the same id from local, then community
  (or `new spec: no local or community spec has id …` with the whole file as
  additions), runs `bin/check-oracle.py` on the spec's oracle command against
  `--workdir` (default `.`) with `--oracle-timeout` (default 120 s), and records
  the result under `review` in `metadata.json`. The check passes only when
  check-oracle exits 0 (the oracle fails on the untouched workdir for the right
  reason). Exit 1 (oracle already passes, measures nothing), exit 2 (broken
  pattern or command error) and a spec with no oracle command all count as
  **not passed**.
- **`approve ID`** is refused (exit 3) unless the last review was of the same
  sha256 **and** its oracle check passed. It copies the bytes exactly as
  reviewed into the local library, writes the approval record, and deletes the
  quarantine entry.
- **`reject ID`** deletes the entry; it works even when the bytes no longer
  match the metadata.

### The dispatch gate

`bin/classify-dispatch.sh --auto --spec FILE` and `bin/classify_auto.py` refuse
(exit 3, JSON `classify_auto_refused` / `classify_dispatch_refused`) when:

- the spec path resolves under `.dispatch/library/quarantine/` (symlinks
  followed; `reason: quarantined_spec`);
- the spec declares `library_source: relay` and has no approval record
  (`reason: unapproved_relay_spec`);
- the approval record exists but the file's sha256 changed after approval
  (`reason: approved_spec_changed`).

A spec that declares `library_source: local` is not asked for a record: the
field is the author's declaration. The relay path always produces a record
because `approve` writes one.

## CLI (`bin/spec-library.sh`)

```
bin/spec-library.sh list [--source community|local|quarantine]
bin/spec-library.sh show ID
bin/spec-library.sh add FILE
bin/spec-library.sh seal FILE --out BUNDLE --passphrase-file FILE [--sender LABEL] [--iterations N]
bin/spec-library.sh receive BUNDLE --passphrase-file FILE
bin/spec-library.sh review ID [--workdir DIR] [--oracle-timeout SECONDS]
bin/spec-library.sh approve ID
bin/spec-library.sh reject ID
```

Every command accepts `--library-dir DIR` (default `<repo>/.dispatch/library`).
One JSON log per command on stdout; `review` prints the diff on stderr so a
human can read it; errors are JSON on stderr. Exit: 0 ok, 1 failure, 2 usage,
3 refused by the review gate.

Sending:

```
printf '%s\n' 'a long passphrase' > /tmp/pass && chmod 600 /tmp/pass
bin/spec-library.sh seal my-spec.yaml --out my-spec.bundle --passphrase-file /tmp/pass --sender ana
# move my-spec.bundle and the passphrase by different channels
```

Receiving (the workdir is the project the spec targets; use a throwaway
checkout when the sender is not trusted):

```
bin/spec-library.sh receive my-spec.bundle --passphrase-file /tmp/pass   # -> quarantine
bin/spec-library.sh review my-spec --workdir ../that-project             # diff on stderr, oracle checked
bin/spec-library.sh approve my-spec                                      # -> local library
bin/classify-dispatch.sh --auto --spec .dispatch/library/local/my-spec.yaml
```

## Limits, declared

- The relay never transmits; moving the bundle is a human step.
- `check-oracle.py` reads the first `command:` line of an oracle; a multi-line
  oracle command is checked only on its first line (inherited limit).
- The passphrase file is read as-is with the trailing newline stripped; the
  file mode is not checked (recommended 600, not enforced yet).
- The review runs on the local machine against a workdir you choose; it says
  nothing about other checkouts.

## Game ports

Game blueprints store the test digest, historical attempts and consumers under game. Null cost means unmeasured. Stage the frozen test as test.gd and its runner as oracle.sh. Keep the prior inventory independent of the port. Run python3 bin/check-game-port.py baseline.json migration.json evidence.json BUILD after target tests. The baseline lists capability IDs. Each migration entry needs a kept or replaced status and a proof ID. Evidence keyed by proof ID records target build, covers, ran and exit. Only the trusted target runner supplies evidence. Retired entries require owner_decision and reference. Missing capabilities block release.
