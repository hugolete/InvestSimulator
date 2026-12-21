# InvestSimulator mobile

React Native (Expo) client for the InvestSimulator API. The roadmap is in [`../PLAN_mobile_app.md`](../PLAN_mobile_app.md).

## Run it on a phone

1. Copy `.env.example` to `.env` and fill in the PC's LAN IP and the API key.
2. From the repo root, start the backend on the network:
   `python -m uvicorn api.main:app --host 0.0.0.0 --port 8000`
3. In `mobile/`: `npm install`, then `npx expo start`, and scan the QR code with Expo Go.
   On an iPhone, first run `npx expo login` and sign in to Expo Go with the same account.
4. In the app: **Server settings** → **Test connection**.

Phone and PC must be on the same Wi-Fi, set to "Private" in Windows, with TCP 8000 and 8081
allowed in the firewall.

## Checks

```
npm run lint
npm run typecheck
npm test
```
