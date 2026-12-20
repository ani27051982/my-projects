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
cp .env.example .env
npm run dev
```

Open `http://localhost:3000`. The dev server is fixed to port 3000 because that is the redirect URI registered in the local Keycloak realm. The local Keycloak realm is imported by Docker Compose and provides demo analyst and approver accounts. Change all sample passwords and service credentials before using any shared environment.

## Configuration

Set `VITE_API_URL` and `VITE_OIDC_URL` in `.env`. `VITE_OIDC_REALM` and `VITE_OIDC_CLIENT_ID` have local defaults documented in `.env.example`. The browser uses OIDC Authorization Code flow with PKCE; the API remains responsible for validating tokens and enforcing tenant and role permissions.

## Roles and actions

The console reads realm roles from the signed-in token. `OPS_ANALYST` and `INCIDENT_COMMANDER` can open a new case (each form submission sends one `Idempotency-Key`, so a retry or double click does not create a second case) and run investigations. `APPROVER` gets a Decide panel per case that records an approval or rejection; the API enforces maker/checker separation and policy checks, and the console shows its reasons. Every signed-in user can open a case's event timeline; a user with none of these roles sees a read-only list. Investigation options show the what-if simulation when the agents return one, marked as synthetic data. All API calls go through `src/api.ts`, which refreshes the token before each request.

## Checks

```bash
npm test            # unit tests
npm run coverage    # unit tests with the 90% line-coverage gate
npm run build       # type check and production build
```

<!-- Author: Animesh Kumar Dubey -->
