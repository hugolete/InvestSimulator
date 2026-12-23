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

## Android APK

The APK runs without the dev server (the backend must still be running).

1. `npx eas-cli@latest login` (free Expo account).
2. The build server does not receive the git-ignored `.env` file. Create both variables once in
   the `preview` environment: `npx eas-cli@latest env:create` for `EXPO_PUBLIC_API_URL` and
   `EXPO_PUBLIC_API_KEY`.
3. `npx eas-cli@latest build -p android --profile preview`, then install the APK on the phone.

The app ID `com.investsimulator.app` (in `app.json`) can't be changed after the first install
without reinstalling.

The APK allows plain HTTP (`usesCleartextTraffic`), acceptable only on a private network.

## Checks

```
npm run lint
npm run typecheck
npm test
```
