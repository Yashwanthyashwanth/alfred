# Alfred docs

Every code change updates the docs it affects, in the same commit. This table says which.

| Doc | Covers | Update when |
| --- | --- | --- |
| [`../README.md`](../README.md) | What Alfred is, install, everyday commands | Install steps or everyday usage change |
| [`architecture.md`](architecture.md) | Components, data flow, threads, launcher | A module is added, removed or rewired |
| [`features/`](features/) | One page per feature: what, how (voice + app), settings, limits, privacy | That feature's behaviour, settings or limits change |
| [`configuration.md`](configuration.md) | Every `config.toml` key | A key is added, renamed, or its default changes |
| [`data.md`](data.md) | Tables, folders, backups, deletion | Schema or storage changes |
| [`models-and-costs.md`](models-and-costs.md) | Each model, its job, limits, price, fallback | A model, quota or price changes |
| [`privacy.md`](privacy.md) | What leaves the laptop, to whom, how to turn it off | Anything new is sent to a cloud service |
| [`testing.md`](testing.md) | Test layers, test data, quota rules | Test setup changes |
| [`decisions/`](decisions/) | Why a choice was made and what was weighed | A choice someone might later question |
| [`../CHANGELOG.md`](../CHANGELOG.md) | What changed, newest first | Every user-visible change |

Style: start with one sentence on what it is; give the voice phrase and the app control for each
action; numbers for limits and costs; under about two screens per page.
