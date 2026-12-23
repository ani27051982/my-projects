<!-- Author: Animesh Kumar Dubey -->

# My Projects

[![commerce-disruption-platform](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml/badge.svg?branch=main)](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml)
[![corridor-router](https://github.com/ani27051982/my-projects/actions/workflows/corridor-router.yml/badge.svg?branch=main)](https://github.com/ani27051982/my-projects/actions/workflows/corridor-router.yml)
[![online-proctored-exam](https://github.com/ani27051982/my-projects/actions/workflows/online-proctored-exam.yml/badge.svg?branch=main)](https://github.com/ani27051982/my-projects/actions/workflows/online-proctored-exam.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Production-style projects grouped by industry domain. Each project lives in its own folder with its own README, tests, CI workflow, coverage gate (90 to 99%) and live coverage badges.

## Domains

| Domain | Projects |
|---|---|
| [E-commerce](e-commerce/README.md) | [Commerce Disruption Intelligence & Recovery Platform](e-commerce/commerce-disruption-platform/README.md) |
| [Payments](payments/README.md) | [Corridor Router: learned routing for cross-border payouts](payments/corridor-router/README.md) |
| [Education](education/README.md) | [Online Proctored Examination Platform](education/online-proctored-exam/README.md) |

More domains, such as cards, healthcare and aviation, will be added here as their projects land.

## Repository layout

```text
my-projects/
├── e-commerce/                          # domain folder with its own README
│   └── commerce-disruption-platform/    # one project: code, tests, docs, Docker setup
├── payments/
│   └── corridor-router/                 # API gateway, crash-safe payout saga and learned routing: Java, PyTorch, Kafka
├── education/
│   └── online-proctored-exam/           # exams and on-device proctoring: Java, Python, React, PyTorch
└── .github/
    ├── workflows/                       # one CI workflow per project, filtered to its folder
    └── scripts/                         # shared coverage-gate and badge tooling
```

## License

[MIT](LICENSE) © Animesh Kumar Dubey

## Author

**Animesh Kumar Dubey** · [GitHub](https://github.com/ani27051982)
