<!-- Author: Animesh Kumar Dubey -->

# My Projects

[![commerce-disruption-platform](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml/badge.svg?branch=main)](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Production-style projects grouped by industry domain. Each project lives in its own folder with its own README, tests, CI workflow, 90% line-coverage gate and live coverage badges.

## Domains

| Domain | Projects |
|---|---|
| [E-commerce](e-commerce/README.md) | [Commerce Disruption Intelligence & Recovery Platform](e-commerce/commerce-disruption-platform/README.md) |

More domains, such as payments, healthcare, aviation and cards, will be added here as their projects land.

## Repository layout

```text
my-projects/
├── e-commerce/                          # domain folder with its own README
│   └── commerce-disruption-platform/    # one project: code, tests, docs, Docker setup
└── .github/
    ├── workflows/                       # one CI workflow per project, filtered to its folder
    └── scripts/                         # shared coverage-gate and badge tooling
```

## License

[MIT](LICENSE) © Animesh Kumar Dubey

## Author

**Animesh Kumar Dubey** · [GitHub](https://github.com/ani27051982)
