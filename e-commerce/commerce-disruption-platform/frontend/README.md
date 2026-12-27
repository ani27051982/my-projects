<!-- Author: Animesh Kumar Dubey -->

# Commerce Console (React)

## Requirements

- Node.js 22 or later
- npm 10 or later
- The API and Keycloak services, when you want to use authenticated data

## Install and run locally

From the repository root:

```bash
cd frontend
npm ci
npm run dev
```

Open `http://localhost:3000`. The dev server is fixed to port 3000 because that is the redirect URI registered in the local Keycloak realm. The local Keycloak realm is imported by Docker Compose and provides demo analyst and approver accounts. Change all sample passwords and service credentials before using any shared environment.

## Configuration

The console reads `/config.js` when it starts. The container writes that file from `OIDC_URL`, `OIDC_REALM` and `OIDC_CLIENT_ID`, so one image fits every environment. The API has the same address as the console; the gateway tells them apart. While developing, Vite serves [public/config.js](public/config.js) and passes `/api` on to the API on port 8080. Stop the gateway container first, because it uses port 3000 too, and publish the API with a Compose override (`ports: ["127.0.0.1:8080:8080"]`).

## Roles and actions

`OPS_ANALYST` and `INCIDENT_COMMANDER` open cases (each form sends one `Idempotency-Key`, so a double click makes one case), run investigations and record outcomes. `APPROVER` sees the evidence and decides; the API keeps the two persons apart and checks the policy, and the console shows its reasons. `KNOWLEDGE_EDITOR` and `INCIDENT_COMMANDER` upload documents and watch them come into use. Analysts, commanders and approvers can open a case's timeline; other accounts see no cases.

Steps of an investigation arrive live. If the connection is lost, the console connects again and continues where it was. All calls go through `src/api.ts`, which refreshes the token before each request.

## Checks

```bash
npm test            # unit tests
npm run coverage    # unit tests with the 99% gate on lines and branches
npm run build       # type check and production build
```

<!-- Author: Animesh Kumar Dubey -->
