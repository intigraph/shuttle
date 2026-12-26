# Changelog

All notable changes to shuttle. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and shuttle uses
[semantic versioning](https://semver.org/). Each release's notes are its
section here; CI refuses a version with no section (see
[Releasing](https://scbrown.github.io/shuttle/releasing.html)).

## [0.13.7](https://github.com/intigraph/shuttle/compare/v0.13.6...v0.13.7) (2026-12-26)


### Bug Fixes

* **history:** accept the complete exported transition record ([#77](https://github.com/intigraph/shuttle/issues/77)) ([bfd29a9](https://github.com/intigraph/shuttle/commit/bfd29a97c75ca1174f6bbc0af477205c099d4e56))
* **scheduled:** bind the exported record in publish read-back ([#76](https://github.com/intigraph/shuttle/issues/76)) ([cb9f410](https://github.com/intigraph/shuttle/commit/cb9f41044565aa8690e8330f5fb6b6e1d09962eb))

## [0.13.6](https://github.com/intigraph/shuttle/compare/v0.13.5...v0.13.6) (2026-12-25)


### Bug Fixes

* **export:** persist quarantine before the watermark and stop on outages ([#74](https://github.com/intigraph/shuttle/issues/74)) ([c11628c](https://github.com/intigraph/shuttle/commit/c11628cdb80cc5c4e6d11071d5d98b45239e8f5f))

## [0.13.5](https://github.com/intigraph/shuttle/compare/v0.13.4...v0.13.5) (2026-12-23)


### Bug Fixes

* **seeds:** validate workflow reads and test split project access ([#70](https://github.com/intigraph/shuttle/issues/70)) ([7b75580](https://github.com/intigraph/shuttle/commit/7b75580beb3cbe21848465a38934673dc4c21e15))

## [0.13.4](https://github.com/intigraph/shuttle/compare/v0.13.3...v0.13.4) (2026-12-23)


### Bug Fixes

* **shapes:** require signed start records only for pinned workflow runs ([#68](https://github.com/intigraph/shuttle/issues/68)) ([5bff050](https://github.com/intigraph/shuttle/commit/5bff0509b8f1cdf0929ba5867e3e49ba378598d7))

## [0.13.3](https://github.com/intigraph/shuttle/compare/v0.13.2...v0.13.3) (2026-12-23)


### Bug Fixes

* **export:** align pinned workflow runs with observed start vocabulary ([#66](https://github.com/intigraph/shuttle/issues/66)) ([df3bb54](https://github.com/intigraph/shuttle/commit/df3bb5445d47bf8611111d72b1775a3f18770584))

## [0.13.2](https://github.com/intigraph/shuttle/compare/v0.13.1...v0.13.2) (2026-12-19)


### Bug Fixes

* **export:** quarantine legacy unsigned starts and schedule the drain ([#64](https://github.com/intigraph/shuttle/issues/64)) ([8d5431c](https://github.com/intigraph/shuttle/commit/8d5431cff957c6e4667bdb348e07c6e45f57eff8))

## [0.13.1](https://github.com/intigraph/shuttle/compare/v0.13.0...v0.13.1) (2026-12-16)


### Bug Fixes

* **pendant:** publish no owl:sameAs former-name aliases ([#62](https://github.com/intigraph/shuttle/issues/62)) ([7dde7af](https://github.com/intigraph/shuttle/commit/7dde7af0ba46b5f407bd9c3a41418e8038b7448e))

## [0.13.0](https://github.com/intigraph/shuttle/compare/v0.12.0...v0.13.0) (2026-12-14)


### Features

* **driver:** code steps, gates and a tick executor ([#60](https://github.com/intigraph/shuttle/issues/60)) ([415ddfe](https://github.com/intigraph/shuttle/commit/415ddfecd51d160b4efd8891422533a556eb5ab4))

## [0.12.0](https://github.com/intigraph/shuttle/compare/v0.11.0...v0.12.0) (2026-12-02)


### Features

* **definitions:** declare transition AgentType performers ([#54](https://github.com/intigraph/shuttle/issues/54)) ([7e3c697](https://github.com/intigraph/shuttle/commit/7e3c69711d58ed12996e5c6f713e396f4d3f3f82))


### Bug Fixes

* **definitions:** validate performers before AgentType queries ([#56](https://github.com/intigraph/shuttle/issues/56)) ([d7b2d57](https://github.com/intigraph/shuttle/commit/d7b2d577d5fc186182e7eb3a4c44f507d255a79c))

## [Unreleased]

### Added

- Optional AgentType performers on workflow transitions, with registry validation
  and a focus-bound version 2 review definition.

### Fixed

- Validate performer IRIs at the AgentType query boundary before SPARQL
  interpolation, including when checking stored definition data.
- Include example workflow definitions in the Debian build's test directory so
  performer tests can load the versioned review fixtures.

## [0.11.0](https://github.com/intigraph/shuttle/compare/v0.10.0...v0.11.0) (2026-11-29)


### Features

* publish digest-pinned workflow definitions in Quipu ([#52](https://github.com/intigraph/shuttle/issues/52)) ([f701ce9](https://github.com/intigraph/shuttle/commit/f701ce9662ffdd06a3d986a5fd3c93f62377bd93))

## [0.10.0](https://github.com/intigraph/shuttle/compare/v0.9.1...v0.10.0) (2026-11-28)


### Features

* **broker:** shuttle-signer per-run capability signing broker (aegis-za4f.19.2) ([#45](https://github.com/intigraph/shuttle/issues/45)) ([8ba6777](https://github.com/intigraph/shuttle/commit/8ba6777d5ed936d5d1ee5d23a4e0cc4341fca608))


### Bug Fixes

* complete exported workflow records and sign run starts ([#50](https://github.com/intigraph/shuttle/issues/50)) ([cc2c51e](https://github.com/intigraph/shuttle/commit/cc2c51e2727cc6588ef58b3d60fc0d5e3cc02932))
* **share:** surface the failing tool's stderr when a publish command fails ([6164779](https://github.com/intigraph/shuttle/commit/61647797ae87472c75626955d4e0e99c9775da27))
* **share:** surface the failing tool's stderr when a publish command fails ([5f185fd](https://github.com/intigraph/shuttle/commit/5f185fdb6c0c592305acc1dc078d5ef8dfe6843c))

## [0.9.1](https://github.com/intigraph/shuttle/compare/v0.9.0...v0.9.1) (2026-11-14)


### Bug Fixes

* **vocabulary:** write published terms and read historical workflow facts ([#37](https://github.com/intigraph/shuttle/issues/37)) ([03032ea](https://github.com/intigraph/shuttle/commit/03032ea86c32219e5781db8ec4fce9b7ed4be5c8))

## [0.9.0](https://github.com/intigraph/shuttle/compare/v0.8.1...v0.9.0) (2026-11-13)


### Features

* **schedules:** admit only one pinned UTC occurrence ([#38](https://github.com/intigraph/shuttle/issues/38)) ([c215fc2](https://github.com/intigraph/shuttle/commit/c215fc2f75fe2fac96365c6dac040166f4b9f7c9))


### Bug Fixes

* **debian:** apply appointed maintainer and copyright holder ([#35](https://github.com/intigraph/shuttle/issues/35)) ([0b6b849](https://github.com/intigraph/shuttle/commit/0b6b8492497c6f9e83027efb624f7e3a6dc13188))

## [0.8.1](https://github.com/intigraph/shuttle/compare/v0.8.0...v0.8.1) (2026-11-05)


### Bug Fixes

* require pinned embedding providers in repository shares ([#32](https://github.com/intigraph/shuttle/issues/32)) ([742c3ae](https://github.com/intigraph/shuttle/commit/742c3aee8bb8cc57f0d32ad3d7bf6b92aea12ee3))

## [0.8.0](https://github.com/intigraph/shuttle/compare/v0.7.0...v0.8.0) (2026-11-04)


### Features

* **share:** publish pendant entities under w3id.org/intigraph names ([#29](https://github.com/intigraph/shuttle/issues/29)) ([5cf9dec](https://github.com/intigraph/shuttle/commit/5cf9decab06f7f0c81d81b1a97ec9f1960e450bd))

## [0.7.0](https://github.com/intigraph/shuttle/compare/v0.6.1...v0.7.0) (2026-11-03)


### Features

* **cli:** shuttle prime per the stack prime contract ([#22](https://github.com/intigraph/shuttle/issues/22)) ([0d44e49](https://github.com/intigraph/shuttle/commit/0d44e49dfcc1e676be88834fc62d3b608258f28e))


### Bug Fixes

* **share:** admit tracked agent-file aliases and export the policy catalogue ([#27](https://github.com/intigraph/shuttle/issues/27)) ([b769d21](https://github.com/intigraph/shuttle/commit/b769d21ea9c1a68b9dd8a8e6033ef9f79bcf8733))

## [0.6.1](https://github.com/scbrown/shuttle/compare/v0.6.0...v0.6.1) (2026-10-22)


### Bug Fixes

* refresh README witnesses after stack table sync ([#18](https://github.com/scbrown/shuttle/issues/18)) ([24e52a4](https://github.com/scbrown/shuttle/commit/24e52a4dcbeafbe002472f365d6e1465b4ecd850))

## [0.6.0](https://github.com/scbrown/shuttle/compare/v0.5.0...v0.6.0) (2026-10-22)


### Features

* ship source-bound Shuttle repository pendants ([#11](https://github.com/scbrown/shuttle/issues/11)) ([f1525de](https://github.com/scbrown/shuttle/commit/f1525def9a35d1ad2411d757b6c64e9dc59d93cb))

## [0.5.0](https://github.com/scbrown/shuttle/compare/v0.4.0...v0.5.0) (2026-10-21)


### Features

* **history:** verify explicit weekly calendar occurrences ([#14](https://github.com/scbrown/shuttle/issues/14)) ([220ced2](https://github.com/scbrown/shuttle/commit/220ced2f8c6efd653e58bf60253e51a741a884e1))
* **scheduled:** admit pinned weekly wall-clock slots ([#12](https://github.com/scbrown/shuttle/issues/12)) ([b1baeca](https://github.com/scbrown/shuttle/commit/b1baecaf5d8be2c78824735e4265d3ccd7044a1c))

## [0.4.0](https://github.com/scbrown/shuttle/compare/v0.3.0...v0.4.0) (2026-10-11)


### Features

* **release:** stage release PRs with the existing credential split ([#5](https://github.com/scbrown/shuttle/issues/5)) ([e077dc3](https://github.com/scbrown/shuttle/commit/e077dc35c78f4cb87f8582cb38db4891947a63e1))

## [Unreleased]

### Added

- `CHANGELOG.md`, and a CI check that the version in `shuttle/__init__.py` has
  a section here. The release lane publishes that section as the release notes.
- An mdBook (`book.toml`, `docs/`) published to GitHub Pages.

## [0.3.0] - 2026-10-01

### Added

- Seed steps: a transition may declare `seed = {title, labels}` and
  `on_abandon`, so a [seeds](https://github.com/scbrown/seeds) work item
  performs the step.
- `shuttle reconcile`: creates each legal seed step's seed with a keyed,
  idempotent `sd create --workflow-run --step --visit`, and advances the run
  when the seed closes. Outcome `done` advances, signed, with the seed id,
  outcome and close time as evidence. Other outcomes take `on_abandon`. With no
  `on_abandon` the run is flagged (exit 1), never advanced silently. Reconcile
  holds an exclusive lock on the state dir.

## [0.2.0] - 2026-09-05

The first version that can be deployed unattended.

### Added

- `shuttle version` and `--version`, printing one parseable line
  (`shuttle <version>`). Deploy tooling reads it.
- A tag-triggered release lane: it refuses a tag that disagrees with the
  package, runs the suite, installs the built wheel clean and checks its
  version, and publishes the wheel, sdist and `checksums.txt`.

### Changed

- The version is single-sourced from `shuttle/__init__.py`.

### Fixed

- Export declares each window's workflows in that window, so runs in a month
  after their workflow was defined are no longer refused by SHACL, and one bad
  record is quarantined instead of stopping the whole drain.

## [0.1.0] - 2026-08-24

Never published as a release. The hand-installed first build: signed runs,
windowed export into quipu, and freezable history.

[Unreleased]: https://github.com/scbrown/shuttle/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/scbrown/shuttle/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/scbrown/shuttle/releases/tag/v0.2.0
